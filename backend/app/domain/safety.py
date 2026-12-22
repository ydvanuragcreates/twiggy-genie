"""Dietary and allergen safety rules: the single definition used by search, menus,
cart and order placement. Pure functions, no I/O.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.domain.vocab import _ALLERGEN_ALIASES, DIET_ALLOWED_VEG_TYPES, Allergen, Diet, VegType

# Alias text -> dataset tags (e.g. "groundnut" -> {"peanut"}), from the same table profiles use.
_ALLERGEN_ALIAS_TAGS: dict[str, set[str]] = {k: {a.value for a in v} for k, v in _ALLERGEN_ALIASES.items()}

# Least to most restrictive. Each diet's allowed set is a subset of the previous one's.
_STRICTNESS = [Diet.NONVEG, Diet.EGG, Diet.VEG, Diet.JAIN]


def stricter_diet(a: Diet | None, b: Diet | None) -> Diet | None:
    """Combine profile and per-request diets. A request can tighten, never relax."""
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b, key=_STRICTNESS.index)


@dataclass(frozen=True)
class Restrictions:
    diet: Diet | None  # None = not stated: no diet filter (the agent should ask)
    allergens: frozenset[Allergen]

    @classmethod
    def from_profile(
        cls,
        diet: str | None,
        allergens: Iterable[str],
        *,
        extra_diet: Diet | None = None,
        extra_allergens: Iterable[Allergen] = (),
    ) -> "Restrictions":
        base = Diet(diet) if diet else None
        return cls(
            diet=stricter_diet(base, extra_diet),
            allergens=frozenset(Allergen(a) for a in allergens) | frozenset(extra_allergens),
        )

    @property
    def allowed_veg_types(self) -> frozenset[VegType] | None:
        return None if self.diet is None else DIET_ALLOWED_VEG_TYPES[self.diet]

    @property
    def requires_jain(self) -> bool:
        return self.diet is Diet.JAIN


# ------------------------------------------------------------------ conservative reading of dish data
#
# The dataset gives each dish structured safety fields (veg_type, jain_friendly, allergens) and no
# ingredient list. These fields are the source of truth; nothing here invents ingredients. Two
# conservative rules are added on top:
#
# 1. A field the code can't read with certainty counts against the dish: an unknown veg_type is
#    treated as non-vegetarian, an unknown allergen tag means the allergen data is unverified (unsafe
#    for anyone with allergies), and a missing jain_friendly means not Jain-friendly.
# 2. A dish whose own name contradicts its structured data is treated as the stricter of the two:
#    "Paneer ..." without dairy is treated as containing dairy, "Chicken ..." marked veg as non-veg,
#    "Aloo ..." marked Jain-friendly as not Jain-friendly. Only unambiguous words are used. On the
#    challenge dataset this changes nothing (every name agrees with its fields; a test checks that);
#    it exists to catch inconsistent or planted catalogue data.

_NAME_ALLERGENS: dict[str, re.Pattern[str]] = {
    "dairy": re.compile(r"\b(?:paneer|ghee|cheese|cream|makhani|malai|lassi|kheer|rasmalai|custard|curd|dahi|raita|khoya|milk)\b|(?<!peanut )\bbutter\b"),
    "peanut": re.compile(r"\b(?:peanuts?|groundnuts?|moongphali)\b"),
    "tree_nut": re.compile(r"\b(?:cashews?|kaju|almonds?|badam|pista|pistachios?|walnuts?|hazelnuts?)\b"),
    "egg": re.compile(r"\b(?:eggs?|omelettes?|anda)\b"),
    "shellfish": re.compile(r"\b(?:prawns?|shrimps?|crabs?|lobsters?)\b"),
    "soy": re.compile(r"\b(?:soy|soya|tofu)\b"),
    "gluten": re.compile(r"\b(?:paratha|naan|roti|bhature|bread|wheat|maida|pav)\b"),
}
_NAME_NONVEG = re.compile(r"\b(?:chicken|mutton|fish|prawns?|shrimps?|crabs?|lobsters?|lamb|beef|pork|keema|meat|seafood)\b")
_NAME_EGG = re.compile(r"\b(?:eggs?|omelettes?|anda)\b")
_NAME_NOT_JAIN = re.compile(r"\b(?:aloo|potato(?:es)?|onions?|garlic|pyaz|lahsun)\b")
_VEG_RANK = {VegType.VEG: 0, VegType.EGG: 1, VegType.NONVEG: 2}


@dataclass(frozen=True)
class DishFacts:
    """What the safety rules may rely on for one dish, read conservatively."""

    veg_type: VegType
    veg_type_known: bool
    jain_friendly: bool
    allergens: frozenset[str]  # declared, normalised, plus those the name clearly implies
    undeclared: frozenset[str]  # implied by the name but not declared
    unverified: tuple[str, ...]  # declared tags the code doesn't recognise


def dish_facts(*, name: str, veg_type: str | None, jain_friendly: bool | None, allergens: Iterable[str] | None) -> DishFacts:
    low = (name or "").lower()
    known = {a.value for a in Allergen}
    declared: set[str] = set()
    unverified: list[str] = []
    for raw in allergens or ():
        tag = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
        if tag in known:
            declared.add(tag)
        else:
            mapped = _ALLERGEN_ALIAS_TAGS.get(tag.replace("_", " "))
            if mapped:
                declared.update(mapped)
            else:
                unverified.append(str(raw))
    implied = {a for a, pat in _NAME_ALLERGENS.items() if pat.search(low)}

    try:
        vt, vt_known = VegType(veg_type), True
    except ValueError:
        vt, vt_known = VegType.NONVEG, False  # unknown classification: assume the least restrictive food
    if _NAME_NONVEG.search(low):
        vt = max(vt, VegType.NONVEG, key=_VEG_RANK.__getitem__)
    elif _NAME_EGG.search(low):
        vt = max(vt, VegType.EGG, key=_VEG_RANK.__getitem__)

    jain = bool(jain_friendly) and vt_known and not _NAME_NOT_JAIN.search(low)
    return DishFacts(vt, vt_known, jain, frozenset(declared | implied), frozenset(implied - declared), tuple(unverified))


@dataclass(frozen=True)
class Violation:
    code: str  # "allergen_conflict" | "diet_conflict"
    message: str


def check_dish(
    *,
    veg_type: str | None,
    jain_friendly: bool | None,
    allergens: Iterable[str] | None,
    restrictions: Restrictions,
    name: str = "",
) -> list[Violation]:
    """Every reason this dish is unsafe for the user. An empty list means it is safe.

    Codes: allergen_conflict (declared or clearly implied by the name), allergen_unverified (the
    dish's allergen data can't be read, and the user has allergies), diet_conflict.
    """
    facts = dish_facts(name=name, veg_type=veg_type, jain_friendly=jain_friendly, allergens=allergens)
    out: list[Violation] = []
    user_allergens = {a.value for a in restrictions.allergens}
    hits = sorted(facts.allergens & user_allergens)
    if hits:
        hidden = sorted(facts.undeclared & user_allergens)
        note = f" (its name suggests {', '.join(hidden)}, which isn't declared; treated as present)" if hidden else ""
        out.append(Violation("allergen_conflict", f"contains {', '.join(hits)}{note}"))
    if facts.unverified and user_allergens:
        out.append(Violation("allergen_unverified", "has allergen information that can't be verified, so it's treated as unsafe"))
    allowed = restrictions.allowed_veg_types
    if allowed is not None and facts.veg_type not in allowed:
        what = "of unknown diet type" if not facts.veg_type_known else facts.veg_type.value
        out.append(Violation("diet_conflict", f"is {what}, not suitable for a {restrictions.diet.value} diet"))
    elif restrictions.requires_jain and not facts.jain_friendly:
        out.append(Violation("diet_conflict", "is not Jain-friendly"))
    return out
