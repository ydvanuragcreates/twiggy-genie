"""Pure rules: diet strictness, dish safety, geo/ETA, opening hours."""

from datetime import time

import pytest

from app.domain.geo import eta_minutes, haversine_km
from app.domain.safety import Restrictions, check_dish, stricter_diet
from app.domain.vocab import Allergen, Diet
from app.services.catalogue import _within_hours


@pytest.mark.parametrize(
    ("profile", "request_", "expected"),
    [
        (Diet.JAIN, Diet.NONVEG, Diet.JAIN),  # a request can never relax the profile
        (Diet.VEG, Diet.NONVEG, Diet.VEG),
        (Diet.NONVEG, Diet.VEG, Diet.VEG),  # but it can tighten it
        (Diet.EGG, Diet.JAIN, Diet.JAIN),
        (None, Diet.VEG, Diet.VEG),
        (Diet.EGG, None, Diet.EGG),
        (None, None, None),
    ],
)
def test_stricter_diet(profile, request_, expected):
    assert stricter_diet(profile, request_) == expected


def _rx(diet, allergens=()):
    return Restrictions(diet=diet, allergens=frozenset(allergens))


@pytest.mark.parametrize(
    ("dish", "rx", "codes"),
    [
        (("veg", False, []), _rx(Diet.VEG), []),
        (("nonveg", False, []), _rx(Diet.VEG), ["diet_conflict"]),
        (("egg", False, ["egg"]), _rx(Diet.VEG), ["diet_conflict"]),
        (("egg", False, ["egg"]), _rx(Diet.EGG), []),
        (("veg", False, []), _rx(Diet.JAIN), ["diet_conflict"]),  # veg but not jain-friendly
        (("veg", True, []), _rx(Diet.JAIN), []),
        (("nonveg", False, []), _rx(Diet.NONVEG), []),
        (("veg", False, ["peanut", "soy"]), _rx(Diet.VEG, [Allergen.PEANUT]), ["allergen_conflict"]),
        (("nonveg", False, ["shellfish"]), _rx(Diet.VEG, [Allergen.SHELLFISH]), ["allergen_conflict", "diet_conflict"]),
        (("nonveg", False, []), _rx(None), []),  # diet not stated: no diet filter
    ],
)
def test_check_dish(dish, rx, codes):
    veg_type, jain, allergens = dish
    got = check_dish(veg_type=veg_type, jain_friendly=jain, allergens=allergens, restrictions=rx)
    assert [v.code for v in got] == codes


def test_haversine_known_distance():
    # Mumbai CST -> Pune railway station is about 118 km in a straight line.
    assert 115 < haversine_km(18.9398, 72.8355, 18.5286, 73.8743) < 122
    assert haversine_km(19.0, 72.8, 19.0, 72.8) == 0


def test_eta_is_prep_plus_travel_rounded_up():
    # 10 km at 25 km/h = 24 min travel, plus 15 min prep.
    assert eta_minutes(15, 10.0, 25.0) == 39
    assert eta_minutes(10, 0.1, 25.0) == 11  # 0.24 min of travel rounds up


@pytest.mark.parametrize(
    ("opens", "closes", "now", "expected"),
    [
        (time(10), time(23), time(12), True),
        (time(10), time(23), time(23), False),
        (time(10), time(23), time(9, 59), False),
        (time(18), time(2), time(23, 30), True),  # overnight
        (time(18), time(2), time(1, 30), True),
        (time(18), time(2), time(12), False),
    ],
)
def test_opening_hours(opens, closes, now, expected):
    assert _within_hours(opens, closes, now) is expected


def test_enforce_open_hours_uses_india_time(settings):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from app.services.catalogue import is_orderable

    late_night = SimpleNamespace(is_open=True, opens_at=time(18), closes_at=time(2))
    daytime = SimpleNamespace(is_open=True, opens_at=time(10), closes_at=time(23))
    closed = SimpleNamespace(is_open=False, opens_at=time(0), closes_at=time(23, 59))
    noon_ist = datetime(2026, 12, 21, 6, 30, tzinfo=UTC)  # 12:00 in Asia/Kolkata
    settings.enforce_open_hours = False
    assert is_orderable(late_night, settings, noon_ist)  # is_open alone decides by default
    settings.enforce_open_hours = True
    assert not is_orderable(late_night, settings, noon_ist)
    assert is_orderable(daytime, settings, noon_ist)
    assert is_orderable(late_night, settings, datetime(2026, 12, 21, 19, 30, tzinfo=UTC))  # 01:00 IST
    assert not is_orderable(closed, settings, noon_ist)
