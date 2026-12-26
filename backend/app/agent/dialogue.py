"""Genie's conversation state machine. Deterministic: no LLM is involved in anything here.

The LLM decides *what to say* and *which tool to try*. This module keeps the facts it must not
lose or invent, separately from the chat history:

- the cart, as the server last reported it (refreshed at the start of every turn, so edits made
  in the app's cart panel or during an interrupted turn are never missed);
- what the conversation is about: the selected restaurant, the dishes just shown (for "the first
  one"), and the dish in focus (for "that one", "make it two", "remove it");
- the user's constraints stated so far (budget, delivery time, spice, diet);
- the phase of the order, derived from the above:

      browsing --add--> building_cart --preview--> awaiting_confirmation --yes--> order_placed
         ^                  |  ^  (cart changed: preview is stale)  |
         |                  |  +-----------------------------------+
         |                  +--preview over budget--> awaiting_budget_decision --yes/no--> building_cart
         +---------------------------- (cart emptied / order placed) ----------------------+

Every LLM call gets a short brief built from this state (`brief`), and graph.py uses it to
enforce rules in code: no cart changes when a reference has no referent, no unknown dish ids,
no stale previews, budget-aware search limits.
"""

import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from app.agent.guards import Confirmation, parse_confirmation

# ------------------------------------------------------------------ state


class Phase(str, Enum):
    BROWSING = "browsing"
    BUILDING_CART = "building_cart"
    AWAITING_BUDGET_DECISION = "awaiting_budget_decision"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    ORDER_PLACED = "order_placed"


MAX_SHOWN = 12


@dataclass
class CartItem:
    dish_id: str
    name: str
    quantity: int
    unit_price: int


@dataclass
class CartSnapshot:
    version: int
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartItem]
    subtotal: int
    total: int
    eta_minutes: int | None
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_cart(cls, cart: dict[str, Any]) -> "CartSnapshot":
        r = cart.get("restaurant") or {}
        return cls(
            version=int(cart.get("cart_version", 0)),
            restaurant_id=r.get("id"),
            restaurant_name=r.get("name"),
            items=[
                CartItem(i["dish_id"], i["name"], int(i["quantity"]), int(i["unit_price"])) for i in cart.get("items", [])
            ],
            subtotal=int(cart.get("pricing", {}).get("subtotal", 0)),
            total=int(cart.get("pricing", {}).get("total", 0)),
            eta_minutes=cart.get("eta_minutes"),
            warnings=list(cart.get("warnings") or []),
        )

    def item(self, dish_id: str | None) -> CartItem | None:
        return next((i for i in self.items if i.dish_id == dish_id), None)


@dataclass
class DishRef:
    dish_id: str
    name: str
    price: int
    restaurant_id: str
    restaurant_name: str


@dataclass
class Dialogue:
    cart: CartSnapshot | None = None
    cart_verified: bool = False  # the snapshot came from the server this turn
    restaurant: dict[str, str] | None = None  # {"id", "name"}: the restaurant being discussed
    shown: list[DishRef] = field(default_factory=list)  # dishes seen, newest first (for ids and names)
    last_list: list[str] = field(default_factory=list)  # dish ids of the latest list shown, in order
    focus: str | None = None  # dish id the user is most likely talking about
    placed_order: dict[str, Any] | None = None  # {"id", "total"} of the order placed most recently
    failures: list[dict[str, str]] = field(default_factory=list)  # tool failures of the latest turn
    interrupted: bool = False  # the previous turn did not finish

    # ---- (de)serialisation: persisted with the conversation as plain JSON
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "Dialogue":
        raw = dict(raw or {})
        cart = raw.get("cart")
        return cls(
            cart=CartSnapshot(**{**cart, "items": [CartItem(**i) for i in cart.get("items", [])]}) if cart else None,
            cart_verified=False,  # only true once re-read from the server in the current turn
            restaurant=raw.get("restaurant"),
            shown=[DishRef(**d) for d in raw.get("shown", [])],
            last_list=list(raw.get("last_list", [])),
            focus=raw.get("focus"),
            placed_order=raw.get("placed_order"),
            failures=[],
            interrupted=bool(raw.get("interrupted", False)),
        )

    def dish(self, dish_id: str | None) -> DishRef | None:
        return next((d for d in self.shown if d.dish_id == dish_id), None)

    def cart_items(self) -> list[CartItem]:
        return self.cart.items if self.cart else []


# ------------------------------------------------------------------ updates from tool results


def _remember(d: Dialogue, dishes: list[DishRef], as_list: bool) -> None:
    ids = [x.dish_id for x in dishes]
    d.shown = (dishes + [x for x in d.shown if x.dish_id not in ids])[:MAX_SHOWN]
    if as_list:
        d.last_list = ids


def align_list_to_reply(d: Dialogue, reply: str) -> bool:
    """Re-order the latest list to the order the reply showed it in.

    The search result lists dishes grouped by restaurant; the reply may show a subset, sorted
    differently. "The first one" means the first dish the user saw, so the list follows the reply.
    A line is matched to a dish by name, then by price and restaurant when names repeat.
    Returns True if the list changed. Leaves it alone when the reply names none of the dishes.
    """
    if not d.last_list or not reply:
        return False
    pool = [x for x in (d.dish(i) for i in d.last_list) if x]
    ordered: list[str] = []
    for line in reply.splitlines():
        text = line.casefold()
        found = [x for x in pool if x.dish_id not in ordered and x.name.casefold() in text]
        if len(found) > 1:
            by_price = [x for x in found if f"₹{x.price}" in line or f"rs {x.price}" in text]
            found = by_price or found
        if len(found) > 1:
            by_place = [x for x in found if x.restaurant_name.casefold() in text]
            found = by_place or found
        if found:
            ordered.append(found[0].dish_id)
    if not ordered or ordered == d.last_list:
        return False
    d.last_list = ordered
    return True


def observe(d: Dialogue, name: str, args: dict[str, Any], ok: bool, data: dict[str, Any] | None, code: str | None) -> bool:
    """Update the dialogue with one tool outcome. Returns True if the cart changed."""
    if not ok:
        d.failures.append({"tool": name, "code": code or "tool_error"})
        return False
    data = data or {}
    if name == "search_restaurants":
        found: list[DishRef] = []
        for r in data.get("restaurants", []):
            for dish in r.get("top_dishes", [])[:3]:
                found.append(DishRef(dish["id"], dish["name"], int(dish["price"]), r["id"], r["name"]))
        _remember(d, found, as_list=True)
        if len(data.get("restaurants", [])) == 1:
            r = data["restaurants"][0]
            d.restaurant = {"id": r["id"], "name": r["name"]}
    elif name == "get_menu":
        r = data.get("restaurant") or {}
        if r.get("id"):
            d.restaurant = {"id": r["id"], "name": r.get("name", "")}
        dishes = [DishRef(x["id"], x["name"], int(x["price"]), r.get("id", ""), r.get("name", "")) for x in data.get("dishes", [])]
        _remember(d, dishes[:MAX_SHOWN], as_list=True)
    elif name in ("add_to_cart", "view_cart"):
        before = d.cart.version if d.cart else None
        d.cart = CartSnapshot.from_cart(data)
        d.cart_verified = True
        if d.cart.restaurant_id:
            d.restaurant = {"id": d.cart.restaurant_id, "name": d.cart.restaurant_name or ""}
        if name == "add_to_cart":
            dish_id = args.get("dish_id")
            # The dish just acted on is "it"; once removed, fall back to the last item left.
            if d.cart.item(dish_id):
                d.focus = dish_id
            elif d.focus == dish_id or d.cart.item(d.focus) is None:
                d.focus = d.cart.items[-1].dish_id if d.cart.items else None
            for i in d.cart.items:  # cart lines are dishes the user has seen
                if not d.dish(i.dish_id):
                    d.shown.append(DishRef(i.dish_id, i.name, i.unit_price, d.cart.restaurant_id or "", d.cart.restaurant_name or ""))
            return True
        return before is not None and before != d.cart.version
    elif name == "preview_order":
        d.cart = CartSnapshot.from_cart(data.get("cart", {}))
        d.cart_verified = True
    elif name == "place_order":
        d.placed_order = {"id": str(data.get("id")), "total": int(data.get("pricing", {}).get("total", 0))}
        if d.cart:
            d.cart = CartSnapshot(d.cart.version, None, None, [], 0, 0, None)
        d.focus = None
        return True
    return False


# ------------------------------------------------------------------ the user's message


_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "single": 1, "double": 2, "a couple": 2, "couple": 2}  # fmt: skip
_NUM_RE = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|single|double|a couple|couple|ek|do|teen|char|paanch)"
_ORD = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "last": -1}

# Quantity changes that point at a dish instead of naming one ("make it two", "two of those").
_SET_QTY = re.compile(rf"\b(?:make it|make that|make them|make those|change it to|set it to|change that to)\s+{_NUM_RE}\b(?!\s*(?:min|mins|minutes|km|stars?|rs|rupees|₹))")
_QTY_OF = re.compile(rf"\b{_NUM_RE}\s+of (?:them|those|it|that|these)\b")
_HINGLISH_QTY = re.compile(rf"\b{_NUM_RE}\s+(?:kar do|kardo|karo|chahiye)\b")
_ONE_MORE = re.compile(r"\b(?:one more|another one|add another|ek aur|aur ek)\b")
_DOUBLE = re.compile(r"\bdouble (?:it|that|the order)\b")
# Removal by reference ("remove it"); "remove the paneer tikka" names the dish and is not a reference.
_REMOVE = re.compile(r"(?:\b(?:remove|drop|delete|take out)\s+(?:it|that|this|that one|this one|the last one|them|those)\b|^(?:remove|drop|delete) ?(?:please)?$|\b(?:ise|isko|use|usko) (?:hata do|hatao|nikal do)\b)")
_ORDINAL = re.compile(r"\b(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last)\s+(?:one|option|dish|item)\b")
_DEICTIC = re.compile(
    r"\b(?:that one|this one|that dish|this dish|the previous (?:one|dish)|the same one|same again|"
    r"the one you (?:said|suggested|mentioned|recommended)|"
    r"(?:add|order|take|get|want|have|book|keep|try) (?:it|that|this|them|those)(?! \w+ing)\b)"
)
_SWAP = re.compile(r"\b(?:swap|replace|instead of|change .{1,40} to|switch)\b")
_ORDER_NOW = re.compile(r"\b(?:order it|order this|order that|place (?:it|the order|my order)|checkout|check out|book it|that'?s all|done,? order)\b")
_BUDGET_WORDS = re.compile(r"(?:₹|\brs\.?|\brupees\b|\bbudget\b)")

_ETA = re.compile(r"\b(?:in|within|under|less than|before)\s+(\d{1,3})\s*(?:min|mins|minutes)\b")
_SPICY = re.compile(r"\b(?:spicy|teekha|tikha|hot and spicy|extra hot|fiery)\b")
_MILD = re.compile(r"\b(?:not spicy|no spice|mild|less spicy|non[- ]spicy|kam teekha|bland)\b")
_DIET_WORDS = re.compile(
    r"\b(?:veg|vegetarian|pure veg|non[- ]?veg|nonveg|jain|egg|eggetarian|eggs|vegan|chicken|mutton|fish|prawns?|"
    r"meat|beef|pork|lamb|seafood|i eat everything|anything is fine|no restrictions?|shakahari|maansahari)\b"
)


@dataclass
class Interpretation:
    """What code can tell about the user's latest message, without an LLM."""

    confirmation: Confirmation
    quantity: int | None = None  # "make it two" -> 2
    delta: int | None = None  # "one more" -> +1
    remove: bool = False
    ordinal: int | None = None  # "the second one" -> 1
    deictic: bool = False  # "that one", "it"
    swap: bool = False
    order_now: bool = False

    @property
    def is_reference(self) -> bool:
        """The message points at something earlier instead of naming it."""
        return any([self.quantity is not None, self.delta is not None, self.remove, self.ordinal is not None, self.deictic])

    @property
    def edits_cart(self) -> bool:
        return self.quantity is not None or self.delta is not None or self.remove


def _num(word: str) -> int | None:
    word = word.strip()
    if word.isdigit():
        n = int(word)
        return n if 0 < n <= 50 else None
    return _NUM.get(word)


def interpret(text: str) -> Interpretation:
    low = " ".join(text.lower().split())
    it = Interpretation(confirmation=parse_confirmation(text))
    for pat in (_SET_QTY, _QTY_OF, _HINGLISH_QTY):
        m = pat.search(low)
        if m and not _BUDGET_WORDS.search(low[m.end() : m.end() + 8]):
            it.quantity = _num(m.group(1))
            if it.quantity is not None:
                break
    if _ONE_MORE.search(low):
        it.delta = 1
    elif _DOUBLE.search(low):
        it.delta = 0  # resolved against the current quantity (x2)
    it.remove = bool(_REMOVE.search(low))
    m = _ORDINAL.search(low)
    if m:
        it.ordinal = _ORD[m.group(1)]
    # Pointing words count only in short messages ("add it", "that one please"), not in long requests.
    it.deictic = bool(_DEICTIC.search(low)) and len(low.split()) <= 10
    it.swap = bool(_SWAP.search(low))
    it.order_now = bool(_ORDER_NOW.search(low))
    return it


# ------------------------------------------------------------------ constraints stated in the conversation


@dataclass
class Constraints:
    budget: int | None = None
    max_eta: int | None = None
    spice: str | None = None  # "spicy" | "mild"
    diet_stated: bool = False


def constraints_from(human_messages: list[str], budget: int | None) -> Constraints:
    """The latest delivery-time and spice wishes, whether a diet was stated, plus the budget
    (computed by guards.effective_budget, which also honours accepted over-budget offers)."""
    c = Constraints(budget=budget)
    for text in reversed(human_messages):
        low = text.lower()
        if c.max_eta is None and (m := _ETA.search(low)):
            c.max_eta = int(m.group(1))
        if c.spice is None:
            if _MILD.search(low):
                c.spice = "mild"
            elif _SPICY.search(low):
                c.spice = "spicy"
        if _DIET_WORDS.search(low):
            c.diet_stated = True
    return c


# ------------------------------------------------------------------ resolution and phase


@dataclass
class Resolution:
    target: str | None = None  # dish id the reference most likely means
    note: str = ""  # one line for the brief
    needs_clarification: bool = False  # nothing in the conversation it could refer to


def resolve(d: Dialogue, it: Interpretation) -> Resolution:
    """What a reference in the user's message points to."""
    if not it.is_reference or it.swap:
        return Resolution()
    items = d.cart_items()
    if it.ordinal is not None:
        if d.last_list:
            idx = it.ordinal if it.ordinal >= 0 else len(d.last_list) - 1
            if idx < len(d.last_list):
                dish = d.dish(d.last_list[idx])
                label = f"{dish.name} ({dish.dish_id}, ₹{dish.price}, {dish.restaurant_name})" if dish else d.last_list[idx]
                return Resolution(d.last_list[idx], f"'the {['first','second','third','fourth','fifth'][idx] if idx < 5 else 'last'} one' = {label}")
        return Resolution(note="The user picked an option by position, but no list was shown. Ask which dish they mean.", needs_clarification=True)

    if it.edits_cart or it.deictic:
        # Prefer the dish in focus if it is in the cart, then a single cart line, then the only dish just shown.
        target = d.focus if (d.focus and (not items or any(i.dish_id == d.focus for i in items))) else None
        if target is None and len(items) == 1:
            target = items[0].dish_id
        if target is None and not items and len(d.last_list) == 1:
            target = d.last_list[0]
        if target is None and items and len(items) > 1 and it.edits_cart:
            names = ", ".join(i.name for i in items)
            return Resolution(note=f"The cart has several dishes ({names}): ask which one they mean.")
        if target is None and not items and not d.last_list and not d.focus:
            return Resolution(
                note="The user refers to something ('it', 'make it two', 'that one'), but the cart is empty and no dish "
                "has been discussed. Ask what they would like; don't add anything.",
                needs_clarification=True,
            )
        if target is None:
            return Resolution(note="It is not clear which dish the user means: ask, naming the options.")
        line = next((i for i in items if i.dish_id == target), None)
        dish = d.dish(target)
        name = line.name if line else (dish.name if dish else target)
        if it.remove:
            return Resolution(target, f"'remove it' = {name} ({target}): add_to_cart mode='set', quantity=0.")
        if it.quantity is not None:
            return Resolution(target, f"'make it {it.quantity}' = {name} ({target}): add_to_cart mode='set', quantity={it.quantity}.")
        if it.delta is not None and line:
            qty = line.quantity * 2 if it.delta == 0 else line.quantity + it.delta
            return Resolution(target, f"'{'double it' if it.delta == 0 else 'one more'}' = {name} ({target}): add_to_cart mode='set', quantity={qty}.")
        return Resolution(target, f"'it/that one' most likely = {name} ({target}).")
    return Resolution()


def derive_phase(d: Dialogue, previews: dict[str, Any], budget_offer_pending: bool) -> Phase:
    items = d.cart_items()
    version = d.cart.version if d.cart else None
    if items and any(p.get("cart_version") in (None, version) for p in previews.values()):
        return Phase.AWAITING_CONFIRMATION
    if items and budget_offer_pending:
        return Phase.AWAITING_BUDGET_DECISION
    if items:
        return Phase.BUILDING_CART
    if d.placed_order:
        return Phase.ORDER_PLACED
    return Phase.BROWSING


# ------------------------------------------------------------------ the brief for the LLM


def _cart_line(d: Dialogue) -> str:
    c = d.cart
    if not c or not c.items:
        return "empty"
    items = "; ".join(f"{i.quantity} × {i.name} ({i.dish_id}) ₹{i.unit_price} each" for i in c.items)
    eta = f", about {c.eta_minutes} min" if c.eta_minutes else ""
    return f"{c.restaurant_name} ({c.restaurant_id}): {items}. Total ₹{c.total} (subtotal ₹{c.subtotal}){eta}."


def brief(
    d: Dialogue,
    phase: Phase,
    it: Interpretation,
    res: Resolution,
    cons: Constraints,
    previews: dict[str, Any],
    diet_known: bool,
) -> str:
    """The state block shown to the LLM before each call. Facts first, then the next step."""
    lines = ["## App state (kept by code, refreshed every step; trust it over your memory of the chat)"]
    lines.append(f"- Phase: {phase.value}")
    cart_note = "" if d.cart_verified else " (not re-read from the server yet)"
    lines.append(f"- Cart{cart_note}: {_cart_line(d)}")
    if d.restaurant:
        lines.append(f"- Restaurant in focus: {d.restaurant['name']} ({d.restaurant['id']})")
    if d.last_list:
        shown = [x for x in (d.dish(i) for i in d.last_list[:6]) if x]
        lines.append("- Latest options shown, in order: " + "; ".join(f"{n + 1}. {x.name} ({x.dish_id}, ₹{x.price}, {x.restaurant_name})" for n, x in enumerate(shown)))
    if d.focus:
        f = d.dish(d.focus)
        lines.append(f"- Dish in focus ('it'): {f.name if f else d.focus} ({d.focus})")

    wants = []
    if cons.budget is not None and cons.budget >= 100_000:
        wants.append("no budget limit (the user said so)")
    elif cons.budget is not None:
        spent = d.cart.total if d.cart and d.cart.items else 0
        left = cons.budget - spent
        wants.append(f"whole order ≤ ₹{cons.budget}" + (f" (₹{left} left)" if spent else ""))
    if cons.max_eta:
        wants.append(f"delivery within {cons.max_eta} min")
    if cons.spice:
        wants.append(cons.spice)
    if not diet_known:
        wants.append("diet stated in chat" if cons.diet_stated else "diet NOT known yet")
    if wants:
        lines.append("- User's constraints so far: " + ", ".join(wants))
    if d.cart and d.cart.warnings:
        lines.append("- Cart warnings from the server: " + " ".join(d.cart.warnings))
    if d.interrupted:
        lines.append("- The previous turn was interrupted before it finished. The cart above is the truth; don't assume earlier steps completed.")
    if d.failures:
        lines.append("- Failed this turn: " + ", ".join(f"{f['tool']} ({f['code']})" for f in d.failures[-4:]) + ". Don't repeat a failed call unchanged.")
    if res.note:
        lines.append(f"- Reference: {res.note}")

    lines.append(f"- Next: {_next_step(d, phase, it, res, cons, previews, diet_known)}")
    return "\n".join(lines)


def _next_step(d: Dialogue, phase: Phase, it: Interpretation, res: Resolution, cons: Constraints, previews: dict[str, Any], diet_known: bool) -> str:
    if res.needs_clarification:
        return "Ask one short clarifying question. Do not add, change or order anything."
    if not diet_known and not cons.diet_stated:
        return "Before searching or suggesting dishes, ask only: vegetarian or non-vegetarian?"
    if phase is Phase.AWAITING_CONFIRMATION:
        pid, p = next(iter(previews.items()))
        if it.confirmation is Confirmation.YES:
            return f"The user said yes to the preview (₹{p.get('total')}). Call place_order with confirmation_id={pid}."
        if it.edits_cart or it.swap:
            return "The user asked to change the cart: make the change (the preview no longer counts), then call preview_order again and ask for a yes."
        if it.confirmation is Confirmation.NO:
            return "The user declined or asked for a change: don't place the order. Do what they asked; any order needs a new preview and a new yes."
        return "A preview is waiting for a yes. Answer what the user said, then ask: 'Shall I place this order? (yes/no)'. Don't place it."
    if phase is Phase.AWAITING_BUDGET_DECISION:
        if it.confirmation is Confirmation.YES:
            return "The user accepted the higher total: call preview_order again and show it."
        return "The cart is over the budget. Offer to change it (cheaper dish, fewer items) or ask for a new maximum."
    if phase is Phase.BUILDING_CART:
        if it.order_now or it.confirmation is Confirmation.YES:
            return "There is no valid preview for this cart: call preview_order and show it. Their message is not a confirmation."
        if cons.budget is not None and d.cart and d.cart.total > cons.budget:  # (no-limit is 100_000)
            return f"The cart (₹{d.cart.total}) is over the ₹{cons.budget} budget: say so and suggest a fix before previewing."
        return "Help with what they asked. When they want to order, call preview_order."
    if phase is Phase.ORDER_PLACED:
        return f"Order {d.placed_order['id']} was placed. Use track_order for its status; a new order starts a new cart."
    return "Find what they want (search_restaurants / get_menu), recommend 1-3 options, or ask one question if the request is vague."
