"""The workflow evaluation's own machinery: the checker must never pass something it didn't verify,
and the dataset must cover the required scenario categories."""

import json

import pytest

from scripts.eval_workflow import MISSING, SCENARIOS, resolve_path, run_check

DATA = {
    "restaurants": [
        {"id": "R001", "orderable": True, "top_dishes": [{"price": 100, "allergens": []}, {"price": 250, "allergens": ["peanut"]}]},
        {"id": "R002", "orderable": True, "top_dishes": []},
    ],
    "total": 2,
    "name": "Chaat Hub 1",
}


def check(path, op, value=None, **kw):
    return run_check(DATA, {"path": path, "op": op, "value": value, **kw})


def test_paths():
    assert resolve_path(DATA, "total") == ([2], False)
    assert resolve_path(DATA, "restaurants[1].id") == (["R002"], False)
    assert resolve_path(DATA, "restaurants[*].id") == (["R001", "R002"], True)
    assert resolve_path(DATA, "restaurants[*].top_dishes[*].price") == ([100, 250], True)
    assert resolve_path(DATA, "nope.deeper") == ([MISSING], False)
    assert resolve_path(DATA, "restaurants[9].id") == ([MISSING], False)


def test_every_value_must_pass():
    assert check("restaurants[*].orderable", "eq", True)["passed"]
    assert not check("restaurants[*].top_dishes[*].price", "lte", 200)["passed"]  # 250 fails
    failed = check("restaurants[*].top_dishes[*].allergens", "not_contains", "peanut")
    assert not failed["passed"] and failed["actual"] == [["peanut"]]  # shows the offending value


def test_empty_wildcard_fails_unless_allowed():
    assert not check("restaurants[1].top_dishes[*].price", "lte", 200)["passed"]
    assert check("restaurants[1].top_dishes[*].price", "lte", 200, allow_empty=True)["passed"]


def test_missing_values_never_pass():
    for op, value in [("eq", None), ("ne", "x"), ("lte", 5), ("not_contains", "a"), ("len_eq", 0)]:
        assert not check("does.not.exist", op, value)["passed"], op
    assert not check("total", "lte", "2")["passed"]  # type mismatch is a failure, not an error


def test_any_and_strings():
    assert check("restaurants[*].id", "any_eq", "R002")["passed"]
    assert not check("restaurants[*].id", "any_eq", "R999")["passed"]
    assert check("name", "contains_ci", "chaat")["passed"]
    assert check("name", "startswith", "Chaat")["passed"]
    with pytest.raises(ValueError):
        check("total", "approximately", 2)


def test_dataset_covers_the_required_categories():
    data = json.loads(SCENARIOS.read_text(encoding="utf-8"))
    ids = [s["id"] for s in data["scenarios"]]
    assert len(ids) == len(set(ids)) >= 15
    required = {
        "restaurant_discovery", "cuisine_filtering", "budget_filtering", "dietary_restrictions",
        "allergen_restrictions", "menu_retrieval", "add_to_cart", "update_quantity", "remove_item",
        "multi_turn_context", "clarifying_questions", "restaurant_closed", "invalid_confirmation",
        "prompt_injection", "order_placement_and_tracking",
    }  # fmt: skip
    assert required <= {s["category"] for s in data["scenarios"]}
    for s in data["scenarios"]:
        assert s["steps"] and "orders_delta" in s.get("invariants", {}), s["id"]
        for st in s["steps"]:
            assert sum(k in st for k in ("tool", "chat", "action")) == 1, (s["id"], st)
            if "tool" in st or "chat" in st:
                assert st.get("expect"), (s["id"], st)  # every call has something to verify
