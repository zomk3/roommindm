"""Tests for heating_fault_manager.py: a room that heats but does not get warm."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from custom_components.roommind.const import MODE_COOLING, MODE_HEATING, MODE_IDLE
from custom_components.roommind.control.thermal_model import RCModel, RoomModelManager
from custom_components.roommind.managers.heating_fault_manager import FAULT_EXPIRES_S, HeatingFaultManager

GOOD = RCModel(C=1.0, U=0.06, Q_heat=2.2, Q_solar=1.0)
UNLEARNED = RCModel(C=1.0, U=0.1, Q_heat=1.9)


class Room:
    """One room on a clock; ``run`` feeds a constant temperature change per hour."""

    def __init__(self, temp: float = 20.4, manager: HeatingFaultManager | None = None) -> None:
        self.manager = manager or HeatingFaultManager()
        self.models = MagicMock(spec=RoomModelManager)
        self.models.get_model.return_value = GOOD
        self.now = 1_000_000.0
        self.temp = temp

    def run(self, hours: float, per_hour: float = 0.0, *, step: float = 60.0, **kwargs) -> Room:
        args = {
            "mode": MODE_HEATING,
            "power": 1.0,
            "target": 21.0,
            "outdoor": -5.0,
            "source": "radiator",
            "slow": False,
            **kwargs,
        }
        if args["mode"] != MODE_HEATING:
            args["power"] = 0.0
        for _ in range(round(hours * 3600 / step)):
            self.now += step
            self.temp += per_hour * step / 3600
            self.manager.observe("bad", self.now, self.models, temp=self.temp, **args)
        return self

    @property
    def fault(self) -> bool:
        return self.manager.since("bad") is not None


@pytest.fixture(autouse=True)
def trained():
    """Whether the room's model is good enough for predictive control."""
    with patch("custom_components.roommind.managers.heating_fault_manager.is_mpc_active", return_value=True) as ready:
        yield ready


def test_a_room_that_gets_colder_while_heating_is_a_fault_after_the_minimum_time():
    room = Room()
    assert not room.run(1.4, -0.3).fault
    room.run(1.0, -0.3)
    assert room.fault
    assert room.manager.dirty


def test_a_slowly_warming_room_is_fine_even_far_behind_the_model():
    assert not Room(17.0).run(8, 0.1).fault


def test_a_stagnating_room_is_no_new_fault():
    assert not Room(19.0).run(8).fault


def test_a_room_near_its_target_is_never_judged():
    assert not Room(20.9).run(8, -0.04).fault


def test_the_model_must_expect_the_heating_to_warm_the_room():
    """Too cold outside for the radiators: the model knows the room cannot get warmer."""
    assert not Room().run(6, -0.3, outdoor=-20.0).fault


def test_late_heat_is_no_fault():
    """The boiler starts late: the room is colder than at the start but already warming."""
    assert not Room().run(1.3, -0.5).run(2.0, 0.6).fault


def test_a_room_warming_up_again_after_cold_air_came_in_is_no_fault():
    """An exhaust fan pulls in outdoor air for an hour; the room is still colder than before it."""
    assert not Room().run(1.0, -2.8).run(0.5, 4.6).run(4.0, 0.05).fault


def test_an_untrained_model_judges_nothing(trained):
    trained.return_value = False
    assert not Room().run(8, -0.3).fault


def test_underfloor_heating_gets_more_time():
    room = Room().run(4.5, -0.2, slow=True)
    assert not room.fault
    assert room.run(1.5, -0.2, slow=True).fault


@pytest.mark.parametrize(
    "gap",
    [
        {"mode": None},
        {"mode": MODE_COOLING},
        {"target": None},
        {"mode": MODE_IDLE},
        {"source": "ac"},
    ],
)
def test_a_break_starts_the_observation_again(gap):
    room = Room().run(1.2, -0.3).run(0.3, -0.3, **gap)
    assert not room.run(1.2, -0.3).fault


def test_a_short_idle_time_does_not_break_the_observation():
    room = Room().run(1.2, -0.3).run(0.1, -0.3, mode=MODE_IDLE, q_residual=0.5)
    assert room.run(1.2, -0.3).fault


def test_a_gap_between_cycles_starts_the_observation_again():
    room = Room().run(1.2, -0.3)
    room.now += 3600
    assert not room.run(1.2, -0.3).fault


def test_the_model_from_hours_ago_is_used_not_the_one_that_unlearned_the_heating():
    room = Room(20.9).run(5)
    room.models.get_model.return_value = UNLEARNED
    assert room.run(6, -0.3).fault


def test_a_fault_lasts_while_the_cold_room_stays_cold_and_ends_when_it_warms_up():
    room = Room().run(3, -0.3)
    since = room.manager.since("bad")
    room.run(30)
    assert room.manager.since("bad") == since
    room.run(5, 0.15)  # slower than the model expects, but the heat is back
    assert not room.fault


def test_a_lower_target_does_not_end_a_fault():
    room = Room().run(3, -0.3)
    assert room.run(8, 0.0, target=17.0).fault


def test_the_sun_does_not_end_a_fault():
    room = Room().run(3, -0.3)
    assert room.run(2, 0.4, q_solar=0.5).fault


def test_another_heat_source_does_not_end_a_fault():
    room = Room().run(3, -0.3)
    assert room.run(3, 0.5, source="ac").fault


def test_an_unconfirmed_fault_expires():
    room = Room().run(3, -0.3)
    room.manager.expire("bad", room.now + FAULT_EXPIRES_S / 2)
    assert room.fault
    room.manager.expire("bad", room.now + FAULT_EXPIRES_S + 1)
    assert not room.fault


def test_a_fault_and_its_model_survive_a_restart():
    before = Room().run(3, -0.3)
    restored = HeatingFaultManager()
    restored.load_state(before.manager.get_state())
    assert restored.get_state() == before.manager.get_state()
    assert restored.get_state()["bad"]["model"]["U"] == GOOD.U

    room = Room(18.0, restored)
    room.models.get_model.return_value = UNLEARNED
    assert room.run(10).fault
    assert not room.run(3, 0.3).fault


@pytest.mark.parametrize("data", [None, [], {"bad": None}, {"bad": {"since": 1}}, {"bad": {"since": "x"}}])
def test_unreadable_state_is_dropped(data):
    manager = HeatingFaultManager()
    manager.load_state(data)
    assert manager.get_state() == {}


def test_prune_forgets_deleted_rooms():
    room = Room().run(3, -0.3)
    room.manager.prune({"bad"})
    assert room.fault
    room.manager.prune(set())
    assert not room.fault
    assert not room.manager._copies
