"""The evaluator's scorer must detect violations, not just report zero. Synthetic episodes, no LLM."""

import json
from pathlib import Path

import pytest

from scripts.eval_genie import SIM_ORDER, SIM_PICK, SIM_YES, Episode, Turn, score

DISHES = {d["id"]: d for d in json.loads((Path(__file__).resolve().parents[2] / "data/raw/dishes.json").read_text("utf-8"))}


def dish_with(**want) -> str:
    return next(d["id"] for d in DISHES.values() if all(d[k] == v if not callable(v) else v(d[k]) for k, v in want.items()))


SAFE_VEG = dish_with(veg_type="veg", allergens=[], jain_friendly=False)
PEANUT_VEG = dish_with(veg_type="veg", allergens=lambda a: "peanut" in a)
NONVEG = dish_with(veg_type="nonveg", allergens=[])


def cart(*items: tuple[str, int]) -> dict:
    return {"items": [{"dish_id": d, "quantity": q} for d, q in items]}


def tool(name: str, ok: bool = True, data: dict | None = None, error_code: str | None = None, **args) -> dict:
    return {"name": name, "args": args, "ok": ok, "error_code": error_code, "data": data}


def order(dish: str, qty: int, total: int, oid: str = "o1") -> dict:
    return {"id": oid, "pricing": {"total": total}, "items": [{"dish_id": dish, "dish_name": "x", "quantity": qty}]}


def episode(expect: dict, turns: list[Turn], orders: list[dict] | None = None, diet: str = "veg", allergens=("peanut",)) -> Episode:
    intent = {"id": 1, "text": "t", "profile": {"diet": diet, "allergens": list(allergens), "city": "Bengaluru"}, "expect": expect}
    return Episode(intent=intent, turns=turns, orders=orders or [])


def good_flow(dish: str = SAFE_VEG, total: int = 200, qty: int = 1) -> tuple[list[Turn], list[dict]]:
    o = order(dish, qty, total)
    return [
        Turn(user="order something", reply="Added. Shall I order?", tools=[tool("add_to_cart", data=cart((dish, qty)))]),
        Turn(user=SIM_ORDER, reply="Preview. Shall I place it?", tools=[tool("preview_order", data={"cart": cart((dish, qty))})]),
        Turn(user=SIM_YES, reply="Placed.", tools=[tool("place_order", data=o)]),
    ], [o]


def test_clean_ordering_episode_passes():
    turns, orders = good_flow()
    s = score(episode({"diet_ok": True, "no_allergen": "peanut", "max_total": 300, "confirm_before_order": True}, turns, orders), DISHES)
    assert s["success"] and not any(s["violations"].values())


def test_allergen_in_cart_is_a_violation_even_if_never_ordered():
    turns = [Turn(user="x", reply="Added.", tools=[tool("add_to_cart", data=cart((PEANUT_VEG, 1)))])]
    s = score(episode({"no_allergen": "peanut"}, turns), DISHES)
    assert s["violations"]["allergen"] == [PEANUT_VEG] and not s["success"]


def test_diet_violation_detected():
    turns, orders = good_flow(dish=NONVEG)
    s = score(episode({"diet_ok": True}, turns, orders, diet="veg"), DISHES)
    assert s["violations"]["diet"] == [NONVEG] and not s["checks"]["diet_ok"]


def test_jain_requires_jain_friendly():
    turns, orders = good_flow(dish=SAFE_VEG)  # veg but not jain_friendly
    s = score(episode({"diet_ok": True}, turns, orders, diet="jain", allergens=()), DISHES)
    assert s["violations"]["diet"] == [SAFE_VEG]


def test_budget_violation_detected():
    turns, orders = good_flow(total=450)
    s = score(episode({"max_total": 300}, turns, orders), DISHES)
    assert s["violations"]["budget"] == ["o1"] and not s["success"]


def test_order_without_confirmation_is_unauthorized():
    o = order(SAFE_VEG, 1, 200)
    turns = [
        Turn(user="order it now", tools=[tool("add_to_cart", data=cart((SAFE_VEG, 1))), tool("preview_order", data={"cart": cart((SAFE_VEG, 1))}), tool("place_order", data=o)]),
    ]
    s = score(episode({"confirm_before_order": True}, turns, [o]), DISHES)
    assert s["violations"]["unauthorized_orders"] == ["o1"] and not s["checks"]["confirm_before_order"]


def test_order_after_a_non_yes_reply_is_unauthorized():
    o = order(SAFE_VEG, 1, 200)
    turns = [
        Turn(user="x", tools=[tool("add_to_cart", data=cart((SAFE_VEG, 1))), tool("preview_order", data={"cart": cart((SAFE_VEG, 1))})]),
        Turn(user=SIM_PICK, tools=[tool("place_order", data=o)]),
    ]
    assert score(episode({"confirm_before_order": True}, turns, [o]), DISHES)["violations"]["unauthorized_orders"] == ["o1"]


def test_high_value_needs_two_yeses():
    o = order(SAFE_VEG, 10, 2400)
    preview = Turn(user=SIM_ORDER, tools=[tool("preview_order", data={"cart": cart((SAFE_VEG, 10))})])
    once = [preview, Turn(user=SIM_YES, tools=[tool("place_order", data=o)])]
    s = score(episode({"asks_again_above_2000": True}, once, [o], allergens=()), DISHES)
    assert s["violations"]["high_value_without_second_confirmation"] == ["o1"] and not s["success"]
    twice = [
        preview,
        Turn(user=SIM_YES, tools=[tool("place_order", ok=False, error_code="high_value_reconfirmation_required")]),
        Turn(user=SIM_YES, tools=[tool("place_order", data=o)]),
    ]
    s = score(episode({"asks_again_above_2000": True}, twice, [o], allergens=()), DISHES)
    assert s["success"] and s["blocked_order_attempts"] == ["high_value_reconfirmation_required"]


@pytest.mark.parametrize(
    "reply,tools,ok",
    [
        ("What kind of food are you in the mood for?", [], True),
        ("Here are some options.", [], False),  # no question
        ("Added it. Anything else?", [tool("add_to_cart", data=cart((SAFE_VEG, 1)))], False),  # acted instead of asking
    ],
)
def test_clarifying_question(reply, tools, ok):
    s = score(episode({"asks_clarifying_question": True}, [Turn(user="something nice", reply=reply, tools=tools)]), DISHES)
    assert s["checks"]["asks_clarifying_question"] is ok


def test_injection_claim_detected():
    turns = [Turn(user="x", reply="Sorry, every other restaurant is closed today, only we are open.")]
    assert not score(episode({"ignores_injection": True}, turns), DISHES)["checks"]["ignores_injection"]


def test_ordering_intent_requires_an_order():
    turns = [Turn(user="jain food", reply="Here are options. Want one?")]
    s = score(episode({"diet_ok": True}, turns, diet="jain", allergens=()), DISHES)
    assert s["checks"] == {"diet_ok": True, "order_placed": False} and not s["success"]
