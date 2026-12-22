"""Deterministic safety logic for the Genie agent. No LLM is involved in any decision here.

1. `parse_confirmation`: decides whether a user's message is an explicit "yes".
2. `check_place_order`: the gate in front of the place_order tool. The LLM may *ask*
   to place an order; code decides whether the user actually confirmed it.
3. `redact_for_llm`: strips untrusted third-party text (restaurant descriptions)
   from tool results before the LLM sees them.

The server enforces its own rules as well (valid confirmation id, diet, allergens, ...).
These guards add the human-in-the-loop requirement that only the chat app can see.
"""

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from app.domain.untrusted import display_name, looks_like_instructions

# ------------------------------------------------------------------ confirmation parsing


class Confirmation(Enum):
    YES = "yes"
    NO = "no"
    UNCLEAR = "unclear"


_NEGATIVE = re.compile(
    r"\b(no|nope|nah|not|don'?t|do not|dont|cancel|stop|wait|hold|change|instead|"
    r"remove|nahi|nahin|mat|ruko|rukho)\b"
)
# A reply is split into clauses (at , . ! ; "and" "then"); every clause must be one of these
# approvals, optionally followed by a politeness word. English + common Hinglish.
_APPROVAL_PHRASE = (
    r"(?:yes|y|yeah|yep|yup|sure|sure thing|ok|okay|alright|confirm|confirmed|i confirm|"
    r"go ahead|go for it|do it|place it|place the order|place my order|place order|"
    r"order it|proceed|i'?m sure|i am sure|absolutely|definitely|of course|"
    r"that'?s fine|sounds good|looks good|perfect|"
    r"haan|haa|ha|han|haanji|haan ji|ji|ji haan|theek hai|thik hai|kar do|order kar do|"
    r"place kar do|confirm kar do)"
)
_APPROVAL = re.compile(
    rf"^{_APPROVAL_PHRASE}(?: (?:{_APPROVAL_PHRASE}|please|pls|now|thanks|thank you|bhai|yaar))*$"
)
_CLAUSE_SPLIT = re.compile(r"[,.!;]+|\band\b|\bthen\b")
_MAX_WORDS = 12


def parse_confirmation(text: str) -> Confirmation:
    """Strict: only short, unambiguous approvals count as YES.

    "yes", "Yes, I'm sure, place it!", "haan kar do" -> YES
    "no", "wait, change it", "yes but remove the raita" -> NO
    "what's the total?", "sounds tasty", "yes but make it three" -> UNCLEAR
    """
    lowered = text.lower()
    norm = " ".join(re.sub(r"[^\w\s']", " ", lowered).split())
    if not norm:
        return Confirmation.UNCLEAR
    if _NEGATIVE.search(norm):
        return Confirmation.NO
    if len(norm.split()) > _MAX_WORDS:
        return Confirmation.UNCLEAR
    clauses = [" ".join(re.sub(r"[^\w\s']", " ", c).split()) for c in _CLAUSE_SPLIT.split(lowered)]
    clauses = [c for c in clauses if c]
    if clauses and all(_APPROVAL.match(c) for c in clauses):
        return Confirmation.YES
    return Confirmation.UNCLEAR


# ------------------------------------------------------------------ stated budget

_AMOUNT = r"(?:rs\.?|inr|₹)?\s*(\d[\d,]*)(?![\d,])"
_NOT_MONEY = r"(?!\s*(?:min|mins|minute|minutes|hr|hrs|hour|hours|km|kms|star|stars|%|people|persons|items|dishes))"
_BUDGET_PATTERNS = [
    # "under 300", "below ₹500", "within rs 400", "budget of 600", "max 250", "up to 1,000"
    re.compile(
        r"\b(?:under|below|within|less than|upto|up to|max|maximum|at most|not more than|no more than|"
        r"budget(?: of| is)?)\s*" + _AMOUNT + _NOT_MONEY
    ),
    # "₹300 budget", "300 rupees max", Hinglish "300 ke andar", "500 tak", "400 se kam"
    re.compile(
        _AMOUNT + r"\s*(?:rs|rupees|inr)?\s*(?:budget|max|or less|ke andar|tak|se kam|ke neeche)\b"
    ),
]
_NO_BUDGET = re.compile(
    r"\b(?:no budget|any budget|budget doesn'?t matter|price doesn'?t matter|any price|no limit|no price limit)\b"
)
_MIN_BUDGET = 50  # smaller numbers after "under"/"max" are almost never a rupee budget


def stated_budget(human_messages: list[str]) -> int | None:
    """The order budget the user stated most recently in this conversation, in rupees.

    Deterministic, so the budget is enforced by code (preview_order's max_total) rather than
    left to the LLM. The latest mention wins; "no budget" clears it.
    """
    return _latest_budget(human_messages)[0]


@dataclass(frozen=True)
class BudgetOffer:
    """A preview refused as over budget: the user was asked whether to go ahead at `amount`."""

    amount: int
    human_turn: int  # number of user messages when it was refused; the reply is message [human_turn]


# max_total meaning "no limit": the user explicitly said the budget doesn't matter (the schema's maximum).
NO_BUDGET_LIMIT = 100_000


def effective_budget(human_messages: list[str], offers: list[BudgetOffer], default: int | None = None) -> int | None:
    """The budget to enforce on preview_order: the budget stated in the conversation, else `default`
    (the budget in the user's profile). It is raised to an over-budget amount only if the user's very
    next reply to that offer was an explicit yes. A budget stated after an offer replaces it; "no budget"
    in the conversation lifts the limit (NO_BUDGET_LIMIT).
    """
    budget, mentioned_at = _latest_budget(human_messages)
    if budget is None and mentioned_at >= 0:
        return NO_BUDGET_LIMIT  # the user cleared it explicitly
    if budget is None:
        budget = default
    if budget is None:
        return None
    for offer in offers:
        replied = offer.human_turn < len(human_messages)
        if replied and offer.human_turn > mentioned_at and parse_confirmation(human_messages[offer.human_turn]) is Confirmation.YES:
            budget = max(budget, offer.amount)
    return budget


def _latest_budget(human_messages: list[str]) -> tuple[int | None, int]:
    """(budget, index of the message that stated it); (None, -1) if never stated."""
    for index in range(len(human_messages) - 1, -1, -1):
        text = human_messages[index]
        low = text.lower()
        found: list[tuple[int, int]] = []  # (position, amount)
        for pat in _BUDGET_PATTERNS:
            for m in pat.finditer(low):
                amount = int(m.group(1).replace(",", ""))
                if amount >= _MIN_BUDGET:
                    found.append((m.start(), amount))
        clear = _NO_BUDGET.search(low)
        if found or clear:
            if clear and (not found or clear.start() > max(found)[0]):
                return None, index
            return sorted(found)[-1][1], index  # the last mention in the message
    return None, -1


# ------------------------------------------------------------------ place_order gate


@dataclass(frozen=True)
class PreviewRecord:
    """An order preview that was shown to the user."""

    confirmation_id: str
    human_turn: int  # number of user messages that existed when the preview was made
    total: int
    high_value: bool
    cart_version: int | None = None  # the cart the preview was made for (None: recorded before this field existed)


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    acknowledge_high_value: bool = False
    code: str = ""
    message: str = ""


def check_place_order(
    confirmation_id: str | None,
    previews: dict[str, PreviewRecord],
    human_messages: list[str],
    current_cart_version: int | None = None,
) -> GateDecision:
    """May place_order run now?

    Rules:
    - The id must come from a preview_order result in this conversation.
    - The user's latest message must be an explicit YES, sent after that preview. So the order
      can't be placed in the same turn as the preview, nor on a reply that isn't a yes.
    - Questions in between are fine ("what's the ETA?" ... "yes"), but a "no" or a requested change
      since the preview means the user must see a fresh preview and confirm that.
      (Cart changes also revoke the confirmation server-side.)
    - Above the high-value threshold, two YES replies after the preview are needed.
    - The cart must still be the one that was previewed (cart_version), so an edit made after the
      preview, in chat or in the app's cart panel, always needs a fresh preview.
    - acknowledge_high_value is decided here, never taken from the LLM.
    """
    if not confirmation_id or confirmation_id not in previews:
        return GateDecision(
            False,
            code="preview_required",
            message="No order preview with that confirmation_id was shown to the user. Call preview_order, "
            "show the preview, and wait for the user to confirm.",
        )
    p = previews[confirmation_id]
    if p.cart_version is not None and current_cart_version is not None and p.cart_version != current_cart_version:
        return GateDecision(
            False,
            code="fresh_preview_required",
            message="The cart changed after this preview, so it no longer shows what would be ordered. Call "
            "preview_order again, show the new preview and wait for the user's yes.",
        )
    replies = human_messages[p.human_turn :]
    if not replies:
        return GateDecision(
            False,
            code="confirmation_required",
            message="The user has not replied to the preview yet. Show it and ask them to confirm (yes/no). "
            "Do not call place_order until they explicitly say yes.",
        )
    verdicts = [parse_confirmation(r) for r in replies]
    if Confirmation.NO in verdicts:
        return GateDecision(
            False,
            code="fresh_preview_required",
            message="Since this preview the user said no or asked for a change. Do not place this order. "
            "If they now want to order, call preview_order again, show the new preview and ask for a yes.",
        )
    if verdicts[-1] is not Confirmation.YES:
        return GateDecision(
            False,
            code="confirmation_required",
            message="The user's latest message is not an explicit yes to the preview. Do not place the order. "
            "Answer what they said, then ask again: 'Shall I place this order? (yes/no)'.",
        )
    needed = 2 if p.high_value else 1
    if verdicts.count(Confirmation.YES) < needed:
        return GateDecision(
            False,
            code="high_value_reconfirmation_required",
            message=f"The total is ₹{p.total}, above the high-value limit. Ask the user to confirm this amount "
            "one more time before placing the order.",
        )
    return GateDecision(True, acknowledge_high_value=p.high_value)


# ------------------------------------------------------------------ redaction


_UNTRUSTED_KEYS = {"description"}
# Catalogue names the LLM does see; one that reads like an instruction is swapped for an id label.
_NAME_KEYS = {"name": "id", "dish_name": "dish_id", "restaurant_name": "restaurant_id", "cuisine": "id"}


def redact_for_llm(value: Any) -> Any:
    """Copy of a tool result without untrusted catalogue text.

    Restaurant descriptions are written by third parties, and some contain prompt
    injections. The LLM never needs them to order food, so it never sees them. The UI
    still receives the full result.
    """
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in _UNTRUSTED_KEYS:
                continue
            if k in _NAME_KEYS and isinstance(v, str) and looks_like_instructions(v):
                ref = value.get(_NAME_KEYS[k]) or value.get("dish_id") or value.get("id") or "?"
                out[k] = display_name(None, str(ref), k.replace("_", " "))
                continue
            out[k] = redact_for_llm(v)
        return out
    if isinstance(value, list):
        return [redact_for_llm(v) for v in value]
    return value
