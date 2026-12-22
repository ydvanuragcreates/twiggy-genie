"""Controlled vocabularies, taken from the challenge dataset (see docs/DATASET.md).

These are the only values the database accepts. Anything a user, client or LLM
supplies is normalised through these maps first; unknown values are rejected
rather than silently ignored, because ignoring an unknown allergen is unsafe.
"""

from enum import StrEnum
from typing import Literal


class VegType(StrEnum):
    """dishes.veg_type in the dataset."""

    VEG = "veg"
    EGG = "egg"
    NONVEG = "nonveg"


class Diet(StrEnum):
    """User dietary preference. Values match intents.json (`veg`, `jain`, `nonveg`)
    plus `egg` (eggetarian), which the brief requires."""

    VEG = "veg"
    EGG = "egg"
    NONVEG = "nonveg"
    JAIN = "jain"


class Allergen(StrEnum):
    """The 7 allergen tags present in dishes.json."""

    GLUTEN = "gluten"
    DAIRY = "dairy"
    PEANUT = "peanut"
    TREE_NUT = "tree_nut"
    SOY = "soy"
    EGG = "egg"
    SHELLFISH = "shellfish"


class OrderStatus(StrEnum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


# Plain-string twins of the enums, for tool schemas: they render as inline `enum` lists
# instead of `$ref`s, which some LLM tool-calling APIs handle poorly. Kept in sync by tests.
DietName = Literal["veg", "egg", "nonveg", "jain"]
AllergenName = Literal["gluten", "dairy", "peanut", "tree_nut", "soy", "egg", "shellfish"]

ALLERGEN_VALUES: tuple[str, ...] = tuple(a.value for a in Allergen)
DIET_VALUES: tuple[str, ...] = tuple(d.value for d in Diet)
VEG_TYPE_VALUES: tuple[str, ...] = tuple(v.value for v in VegType)
ORDER_STATUS_VALUES: tuple[str, ...] = tuple(s.value for s in OrderStatus)

# Which dish veg_types each diet may eat. Jain additionally requires jain_friendly.
DIET_ALLOWED_VEG_TYPES: dict[Diet, frozenset[VegType]] = {
    Diet.VEG: frozenset({VegType.VEG}),
    Diet.JAIN: frozenset({VegType.VEG}),
    Diet.EGG: frozenset({VegType.VEG, VegType.EGG}),
    Diet.NONVEG: frozenset({VegType.VEG, VegType.EGG, VegType.NONVEG}),
}

_DIET_ALIASES = {
    "veg": Diet.VEG,
    "vegetarian": Diet.VEG,
    "jain": Diet.JAIN,
    "egg": Diet.EGG,
    "eggetarian": Diet.EGG,
    "ovo-vegetarian": Diet.EGG,
    "nonveg": Diet.NONVEG,
    "non-veg": Diet.NONVEG,
    "non_veg": Diet.NONVEG,
    "non-vegetarian": Diet.NONVEG,
}

# "nuts" is ambiguous, so it expands to both nut allergens (the safe choice).
_ALLERGEN_ALIASES: dict[str, tuple[Allergen, ...]] = {
    "gluten": (Allergen.GLUTEN,),
    "wheat": (Allergen.GLUTEN,),
    "dairy": (Allergen.DAIRY,),
    "milk": (Allergen.DAIRY,),
    "lactose": (Allergen.DAIRY,),
    "peanut": (Allergen.PEANUT,),
    "peanuts": (Allergen.PEANUT,),
    "groundnut": (Allergen.PEANUT,),
    "groundnuts": (Allergen.PEANUT,),
    "tree nut": (Allergen.TREE_NUT,),
    "tree nuts": (Allergen.TREE_NUT,),
    "treenut": (Allergen.TREE_NUT,),
    "nuts": (Allergen.PEANUT, Allergen.TREE_NUT),
    "nut": (Allergen.PEANUT, Allergen.TREE_NUT),
    "soy": (Allergen.SOY,),
    "soya": (Allergen.SOY,),
    "egg": (Allergen.EGG,),
    "eggs": (Allergen.EGG,),
    "shellfish": (Allergen.SHELLFISH,),
    "prawn": (Allergen.SHELLFISH,),
    "prawns": (Allergen.SHELLFISH,),
    "shrimp": (Allergen.SHELLFISH,),
    "crab": (Allergen.SHELLFISH,),
}


def normalize_diet(value: str) -> Diet:
    key = value.strip().lower().replace("_", "-")
    if key not in _DIET_ALIASES:
        raise ValueError(f"Unknown diet {value!r}. Allowed: {', '.join(DIET_VALUES)}")
    return _DIET_ALIASES[key]


def normalize_allergens(values: list[str]) -> list[Allergen]:
    """Map user-facing allergen names to dataset tags. Raises on unknown names."""
    out: set[Allergen] = set()
    for raw in values:
        key = " ".join(raw.strip().lower().replace("-", " ").replace("_", " ").split())
        mapped = _ALLERGEN_ALIASES.get(key)
        if mapped is None:
            raise ValueError(
                f"Unknown allergen {raw!r}. Allowed: {', '.join(ALLERGEN_VALUES)}"
            )
        out.update(mapped)
    return sorted(out, key=lambda a: a.value)
