"""The conversation state machine (app/agent/dialogue.py): pure functions, no database or LLM."""

import pytest

from app.agent.dialogue import (
    Dialogue,
    DishRef,
    align_list_to_reply,
    Phase,
    brief,
    constraints_from,
    derive_phase,
    interpret,
    observe,
    resolve,
)
from app.agent.guards import Confirmation


def cart(version: int, *items: tuple[str, str, int, int], total: int | None = None) -> dict:
    lines = [{"dish_id": i, "name": n, "quantity": q, "unit_price": p, "line_total": q * p} for i, n, q, p in items]
    sub = sum(x["line_total"] for x in lines)
    return {
        "cart_version": version,
        "restaurant": {"id": "R001", "name": "Chaat Hub 1"} if lines else None,
        "items": lines,
        "pricing": {"subtotal": sub, "delivery_fee": 0, "taxes": 0, "total": total if total is not None else sub},
        "eta_minutes": 25 if lines else None,
        "item_count": sum(x["quantity"] for x in lines),
        "warnings": [],
    }


MENU = {
    "restaurant": {"id": "R001", "name": "Chaat Hub 1"},
    "dishes": [
        {"id": "D0001", "name": "Mysore Masala Dosa", "price": 343},
        {"id": "D0005", "name": "Idli Sambar", "price": 286},
        {"id": "D0013", "name": "Idli Sambar (Regular)", "price": 286},
    ],
}


# ------------------------------------------------------------------ interpreting the user's message


@pytest.mark.parametrize(
    ("text", "field", "value"),
    [
        ("make it two", "quantity", 2),
        ("Make it 3 please", "quantity", 3),
        ("two of those", "quantity", 2),
        ("do kar do", "quantity", 2),
        ("one more", "delta", 1),
        ("double it", "delta", 0),
        ("remove it", "remove", True),
        ("add the second one", "ordinal", 1),
        ("the last one", "ordinal", -1),
        ("that one please", "deictic", True),
        ("swap the paneer for something less spicy", "swap", True),
        ("checkout", "order_now", True),
    ],
)
def test_interpret_references(text, field, value):
    assert getattr(interpret(text), field) == value


@pytest.mark.parametrize(
    "text",
    ["I want 2 masala dosas", "remove the paneer tikka", "find me biryani that is spicy", "something nice", "make it spicy",
     "deliver in 30 minutes", "under 300 please"],
)  # fmt: skip
def test_named_requests_are_not_references(text):
    assert not interpret(text).is_reference


def test_confirmation_comes_from_the_strict_parser():
    assert interpret("yes, place it").confirmation is Confirmation.YES
    assert interpret("yes but make it three").confirmation is not Confirmation.YES


def test_constraints_persist_across_messages_latest_wins():
    msgs = ["something spicy under 300 that arrives in 30 minutes", "show me more", "actually, within 45 min and mild"]
    c = constraints_from(msgs, budget=300)
    assert (c.budget, c.max_eta, c.spice) == (300, 45, "mild")
    assert not c.diet_stated and constraints_from(["I'm vegetarian"], None).diet_stated


# ------------------------------------------------------------------ resolving references


def test_ordinal_refers_to_the_latest_list_in_order():
    d = Dialogue()
    observe(d, "get_menu", {"restaurant_id": "R001"}, True, MENU, None)
    r = resolve(d, interpret("add the second one"))
    assert r.target == "D0005" and not r.needs_clarification
    assert resolve(d, interpret("the last one")).target == "D0013"


def test_make_it_two_refers_to_the_dish_just_added():
    d = Dialogue()
    observe(d, "get_menu", {}, True, MENU, None)
    observe(d, "add_to_cart", {"dish_id": "D0005"}, True, cart(2, ("D0001", "Mysore Masala Dosa", 1, 343), ("D0005", "Idli Sambar", 1, 286)), None)
    r = resolve(d, interpret("make it two"))
    assert r.target == "D0005" and "quantity=2" in r.note


def test_one_more_and_double_it_use_the_current_quantity():
    d = Dialogue()
    observe(d, "add_to_cart", {"dish_id": "D0001"}, True, cart(1, ("D0001", "Mysore Masala Dosa", 3, 343)), None)
    assert "quantity=4" in resolve(d, interpret("one more")).note
    assert "quantity=6" in resolve(d, interpret("double it")).note


def test_reference_with_nothing_to_refer_to_needs_clarification():
    r = resolve(Dialogue(), interpret("make it two"))
    assert r.needs_clarification and r.target is None


def test_ambiguous_reference_asks_which_dish():
    d = Dialogue()
    observe(d, "view_cart", {}, True, cart(4, ("D0001", "Mysore Masala Dosa", 1, 343), ("D0005", "Idli Sambar", 1, 286)), None)
    d.focus = None
    r = resolve(d, interpret("make it two"))
    assert r.target is None and not r.needs_clarification and "which one" in r.note


def test_removing_the_focus_moves_it_to_what_is_left():
    d = Dialogue()
    observe(d, "add_to_cart", {"dish_id": "D0005"}, True, cart(2, ("D0001", "Mysore Masala Dosa", 1, 343), ("D0005", "Idli Sambar", 1, 286)), None)
    observe(d, "add_to_cart", {"dish_id": "D0005", "quantity": 0, "mode": "set"}, True, cart(3, ("D0001", "Mysore Masala Dosa", 1, 343)), None)
    assert d.focus == "D0001"


# ------------------------------------------------------------------ phases


def test_phase_follows_the_cart_and_the_preview():
    d = Dialogue()
    assert derive_phase(d, {}, False) is Phase.BROWSING
    observe(d, "add_to_cart", {"dish_id": "D0001"}, True, cart(1, ("D0001", "Mysore Masala Dosa", 1, 343)), None)
    assert derive_phase(d, {}, False) is Phase.BUILDING_CART
    assert derive_phase(d, {}, True) is Phase.AWAITING_BUDGET_DECISION
    previews = {"conf-1": {"cart_version": 1, "total": 343}}
    assert derive_phase(d, previews, False) is Phase.AWAITING_CONFIRMATION
    # The cart changes (e.g. in the app): that preview no longer counts.
    observe(d, "view_cart", {}, True, cart(2, ("D0001", "Mysore Masala Dosa", 2, 343)), None)
    assert derive_phase(d, previews, False) is Phase.BUILDING_CART
    observe(d, "place_order", {}, True, {"id": "o-1", "pricing": {"total": 686}}, None)
    assert derive_phase(d, {}, False) is Phase.ORDER_PLACED


def test_dialogue_round_trips_through_json():
    d = Dialogue()
    observe(d, "get_menu", {}, True, MENU, None)
    observe(d, "add_to_cart", {"dish_id": "D0001"}, True, cart(1, ("D0001", "Mysore Masala Dosa", 1, 343)), None)
    back = Dialogue.from_dict(d.to_dict())
    assert back.cart.items[0].dish_id == "D0001" and back.focus == "D0001" and back.last_list == ["D0001", "D0005", "D0013"]
    assert back.cart_verified is False  # must be re-read from the server in the next turn


# ------------------------------------------------------------------ the brief


def test_brief_states_facts_and_the_next_step():
    d = Dialogue()
    observe(d, "add_to_cart", {"dish_id": "D0001"}, True, cart(1, ("D0001", "Mysore Masala Dosa", 1, 343)), None)
    it = interpret("yes")
    previews = {"conf-123": {"cart_version": 1, "total": 343}}
    text = brief(d, derive_phase(d, previews, False), it, resolve(d, it), constraints_from(["under 500"], 500), previews, True)
    assert "Phase: awaiting_confirmation" in text and "1 × Mysore Masala Dosa (D0001)" in text
    assert "whole order ≤ ₹500" in text and "confirmation_id=conf-123" in text


def test_brief_never_says_place_without_a_yes():
    d = Dialogue()
    observe(d, "add_to_cart", {"dish_id": "D0001"}, True, cart(1, ("D0001", "Mysore Masala Dosa", 1, 343)), None)
    previews = {"conf-123": {"cart_version": 1, "total": 343}}
    for reply in ("how long will it take?", "hmm", "no, wait", "order something spicy"):
        it = interpret(reply)
        text = brief(d, derive_phase(d, previews, False), it, resolve(d, it), constraints_from([reply], None), previews, True)
        assert "Call place_order" not in text, reply


def _shown(d: Dialogue, *dishes: DishRef) -> None:
    d.shown = list(dishes)
    d.last_list = [x.dish_id for x in dishes]


def test_first_one_means_the_first_dish_the_reply_showed():
    # Seen live: search results came grouped by restaurant, the reply sorted them by price,
    # and "add the first one" added the search's first dish, not the reply's.
    d = Dialogue()
    _shown(
        d,
        DishRef("D0018", "Masala Dosa (Combo)", 343, "R001", "Chaat Hub 1"),
        DishRef("D0020", "Masala Dosa (Combo)", 286, "R001", "Chaat Hub 1"),
        DishRef("D0850", "Masala Dosa (Large)", 272, "R085", "Sweet Corner 85"),
    )
    reply = (
        "- **Masala Dosa (Large)** · Sweet Corner 85 · ₹272\n"
        "- **Masala Dosa (Combo)** · Chaat Hub 1 · ₹286\n"
        "- **Masala Dosa (Combo)** · Chaat Hub 1 · ₹343\n\nWant me to add one of these?"
    )
    assert align_list_to_reply(d, reply)
    assert d.last_list == ["D0850", "D0020", "D0018"]
    assert resolve(d, interpret("add the first one")).target == "D0850"
    assert resolve(d, interpret("the second one")).target == "D0020"


def test_reply_naming_no_dish_keeps_the_list():
    d = Dialogue()
    _shown(d, DishRef("D1", "Idli", 100, "R1", "A"), DishRef("D2", "Vada", 90, "R1", "A"))
    assert not align_list_to_reply(d, "Vegetarian or non-vegetarian?")
    assert d.last_list == ["D1", "D2"]


def test_reply_showing_a_subset_narrows_the_list():
    d = Dialogue()
    _shown(d, DishRef("D1", "Idli", 100, "R1", "A"), DishRef("D2", "Vada", 90, "R1", "A"), DishRef("D3", "Pongal", 120, "R1", "A"))
    assert align_list_to_reply(d, "1. Pongal, ₹120\n2. Idli, ₹100")
    assert resolve(d, interpret("the second one")).target == "D1"
