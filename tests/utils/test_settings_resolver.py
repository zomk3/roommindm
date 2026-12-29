"""Tests for the settings resolver."""

from __future__ import annotations

import pytest

from custom_components.roommind.const import (
    DEFAULT_OVERRIDE_DURATION_MINUTES,
    DEFAULT_PREHEAT_MAX_MINUTES,
    DEFAULT_PREHEAT_MAX_MINUTES_UNDERFLOOR,
    OVERRIDE_DURATION_SCHEDULE,
)
from custom_components.roommind.utils.settings_resolver import (
    RULES,
    effective,
    effective_all,
    preheat_max_minutes_for,
)


@pytest.mark.parametrize("room_value", [None, ""])
def test_mold_intensity_inherits_global_then_default(room_value):
    room = {"mold_prevention_intensity": room_value}
    assert effective(room, {"mold_prevention_intensity": "strong"}, "mold_prevention_intensity") == ("strong", "global")
    assert effective(room, {}, "mold_prevention_intensity") == ("medium", "default")


def test_mold_intensity_room_wins():
    assert effective(
        {"mold_prevention_intensity": "light"}, {"mold_prevention_intensity": "strong"}, "mold_prevention_intensity"
    ) == (
        "light",
        "room",
    )


def test_presence_persons_sources():
    assert effective({"presence_persons": ["person.a"]}, {"presence_persons": ["person.b"]}, "presence_persons") == (
        ["person.a"],
        "room",
    )
    assert effective({"presence_persons": []}, {"presence_persons": ["person.b"]}, "presence_persons") == (
        ["person.b"],
        "global",
    )
    assert effective({}, {}, "presence_persons") == ([], "default")


def test_default_list_is_a_copy():
    first = effective({}, {}, "presence_persons").value
    first.append("x")
    assert effective({}, {}, "presence_persons").value == []


def test_preheat_enabled():
    assert effective({"preheat_enabled": False}, {}, "preheat_enabled") == (False, "room")
    assert effective({}, {}, "preheat_enabled") == (True, "default")


def test_preheat_max_minutes_default_by_heating_system():
    assert effective({"preheat_max_minutes": 30}, {}, "preheat_max_minutes") == (30, "room")
    assert effective({}, {}, "preheat_max_minutes") == (DEFAULT_PREHEAT_MAX_MINUTES, "default")
    assert effective({"heating_system_type": "underfloor"}, {}, "preheat_max_minutes") == (
        DEFAULT_PREHEAT_MAX_MINUTES_UNDERFLOOR,
        "default",
    )


def test_preheat_max_minutes_for_uses_system():
    assert preheat_max_minutes_for({"preheat_max_minutes": 15}, "underfloor") == 15
    assert preheat_max_minutes_for({}, "underfloor") == DEFAULT_PREHEAT_MAX_MINUTES_UNDERFLOOR
    assert preheat_max_minutes_for({}, "radiator") == DEFAULT_PREHEAT_MAX_MINUTES


def test_override_duration_sources():
    assert effective({}, {}, "override_duration_mode") == (OVERRIDE_DURATION_SCHEDULE, "default")
    assert effective({"override_duration_mode": "minutes"}, {}, "override_duration_mode") == ("minutes", "room")
    assert effective({}, {}, "override_duration_minutes") == (DEFAULT_OVERRIDE_DURATION_MINUTES, "default")
    assert effective({"override_duration_minutes": 45}, {}, "override_duration_minutes") == (45, "room")


def test_away_temps_room_or_eco():
    room = {"away_heat": 16.0, "away_cool": None, "eco_heat": 18.0, "eco_cool": 27.0}
    assert effective(room, {}, "away_heat") == (16.0, "room")
    assert effective(room, {}, "away_cool") == (27.0, "eco")


def test_away_zero_is_a_room_value():
    assert effective({"away_heat": 0}, {}, "away_heat") == (0, "room")


def test_effective_all_covers_every_rule():
    result = effective_all({}, {})
    assert set(result) == set(RULES)
    assert all(set(v) == {"value", "source"} for v in result.values())


def test_unknown_key_raises():
    with pytest.raises(KeyError):
        effective({}, {}, "nope")


def test_dehumidifier_upper_is_the_room_humidity_max_or_the_default():
    assert effective({"humidity_max": 65}, {}, "dehumidifier_upper") == (65, "room")
    assert effective({"humidity_max": None}, {}, "dehumidifier_upper") == (60, "default")
    assert effective({}, {}, "dehumidifier_upper") == (60, "default")


@pytest.mark.parametrize(
    ("room", "settings", "value", "source"),
    [
        ({}, {}, 0, "default"),
        ({"window_close_delay": None}, {"window_close_delay": 300}, 300, "global"),
        ({"window_close_delay": 0}, {"window_close_delay": 300}, 0, "room"),
    ],
)
def test_window_close_delay_inherits(room, settings, value, source):
    assert effective(room, settings, "window_close_delay") == (value, source)
