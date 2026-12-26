"""Tests for window_detector.py: an open window seen in the temperature alone."""

from __future__ import annotations

from custom_components.roommind.managers.window_detector import MAX_PAUSE_S, WindowDetector

ROOM = "bath"
MINUTE = 60


def _feed(detector, readings, *, start=0, outdoor=2.0, disturbed=False):
    """One reading per minute, (temp, humidity) each; return the minutes with an assumed open window."""
    return [
        start + i
        for i, (temp, hum) in enumerate(readings)
        if detector.observe(ROOM, (start + i) * MINUTE, temp, outdoor, hum, disturbed=disturbed)
    ]


def _steady(minutes, temp=21.0, hum=50.0):
    return [(temp, hum)] * minutes


AIRING = [(20.6, 47.0), (20.2, 44.0), (19.8, 41.0), (19.4, 39.0)]


def test_airing_pauses_until_the_room_warms_up():
    detector = WindowDetector()
    assert _feed(detector, _steady(40)) == []
    assert _feed(detector, AIRING, start=40) == [41, 42, 43]
    assert detector.until(ROOM) == 41 * MINUTE + MAX_PAUSE_S
    # 0.3 K above the coldest reading ends it, less does not
    assert _feed(detector, [(19.6, 39.0), (19.7, 39.0)], start=44) == [44]
    assert detector.until(ROOM) is None


def test_the_pause_ends_after_its_limit_and_does_not_start_again():
    detector = WindowDetector()
    _feed(detector, _steady(40))
    cold = _feed(detector, AIRING + [(18.0, 35.0)] * 120, start=40)
    assert cold == list(range(41, 41 + MAX_PAUSE_S // MINUTE))


def test_a_missing_reading_keeps_the_running_pause():
    detector = WindowDetector()
    _feed(detector, _steady(40) + AIRING)
    assert _feed(detector, [(None, None)], start=44) == [44]


def test_heat_that_stops_takes_no_water_along():
    """A dehumidifier or heater stops: colder, but as much water in the air as before."""
    detector = WindowDetector()
    assert _feed(detector, _steady(40, 22.0, 50.0) + [(21.4, 52.0), (20.8, 53.5), (20.5, 54.5)]) == []


def test_a_fading_warm_spell_counts_from_the_usual_level():
    detector = WindowDetector()
    shower = [(22.5, 80.0)] * 8 + [(21.8, 70.0), (21.2, 60.0), (21.0, 52.0)]
    assert _feed(detector, _steady(40) + shower) == []


def test_without_humidity_only_a_larger_fall_counts():
    small = [(21.0, None)] * 40 + [(20.0, None), (19.6, None)]
    assert _feed(WindowDetector(), small) == []
    assert _feed(WindowDetector(), [*small, (19.5, None)]) == [42]


def test_a_slow_fall_is_no_window():
    slow = [(21.0 - 0.05 * i, 50.0 - 0.3 * i) for i in range(60)]
    assert _feed(WindowDetector(), _steady(40) + slow) == []


def test_mild_or_unknown_outdoor_temperature_says_nothing():
    for outdoor in (16.0, None):
        assert _feed(WindowDetector(), _steady(40) + AIRING, outdoor=outdoor) == []


def test_needs_a_known_level_after_a_start_a_gap_or_a_disturbance():
    assert _feed(WindowDetector(), _steady(15) + AIRING) == []

    detector = WindowDetector()
    _feed(detector, _steady(40))
    assert _feed(detector, AIRING, start=60) == []

    detector = WindowDetector()
    _feed(detector, _steady(40))
    _feed(detector, _steady(1), start=40, disturbed=True)
    assert _feed(detector, AIRING, start=41) == []


def test_removed_room_is_forgotten():
    detector = WindowDetector()
    _feed(detector, _steady(40) + AIRING)
    detector.remove_room(ROOM)
    detector.remove_room(ROOM)
    assert detector.until(ROOM) is None
