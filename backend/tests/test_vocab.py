from typing import get_args

import pytest

from app.domain.vocab import Allergen, AllergenName, Diet, DietName, normalize_allergens, normalize_diet


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (["peanuts"], [Allergen.PEANUT]),  # brief's eval-token example uses "peanuts"
        (["peanut"], [Allergen.PEANUT]),  # dataset spelling
        (["Tree-Nuts"], [Allergen.TREE_NUT]),
        (["tree_nut"], [Allergen.TREE_NUT]),
        (["nuts"], [Allergen.PEANUT, Allergen.TREE_NUT]),  # ambiguous -> both (safe)
        (["milk", "dairy"], [Allergen.DAIRY]),
        (["prawns"], [Allergen.SHELLFISH]),
        ([], []),
    ],
)
def test_normalize_allergens(raw, expected):
    assert normalize_allergens(raw) == sorted(expected, key=lambda a: a.value)


def test_unknown_allergen_is_rejected_not_ignored():
    with pytest.raises(ValueError, match="Unknown allergen"):
        normalize_allergens(["peanut", "kiwi"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("veg", Diet.VEG),
        ("Vegetarian", Diet.VEG),
        ("jain", Diet.JAIN),
        ("eggetarian", Diet.EGG),
        ("non-veg", Diet.NONVEG),
        ("non_veg", Diet.NONVEG),
        ("nonveg", Diet.NONVEG),
    ],
)
def test_normalize_diet(raw, expected):
    assert normalize_diet(raw) is expected


def test_unknown_diet_is_rejected():
    with pytest.raises(ValueError, match="Unknown diet"):
        normalize_diet("keto")


def test_literal_twins_match_enums():
    assert set(get_args(DietName)) == {d.value for d in Diet}
    assert set(get_args(AllergenName)) == {a.value for a in Allergen}
