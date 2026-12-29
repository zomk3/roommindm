"""Tests for RoomMind room store."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from custom_components.roommind.const import DEFAULT_COMFORT_TEMP, DEFAULT_ECO_TEMP


@pytest.mark.asyncio
async def test_save_room_creates_new(store):
    """Saving a room with a new area_id creates it with defaults."""
    await store.async_load()

    room = await store.async_save_room("wohnzimmer", {})

    assert room["area_id"] == "wohnzimmer"
    assert room["thermostats"] == []
    assert room["acs"] == []
    assert room["temperature_sensor"] == ""
    assert room["humidity_sensor"] == ""
    assert room["climate_mode"] == "auto"
    assert room["schedules"] == []
    assert room["schedule_selector_entity"] == ""
    assert room["comfort_temp"] == DEFAULT_COMFORT_TEMP
    assert room["eco_temp"] == DEFAULT_ECO_TEMP
    assert room["climate_control_enabled"] is True


@pytest.mark.asyncio
async def test_save_room_updates_existing(store):
    """Saving a room twice updates the existing room."""
    await store.async_load()

    await store.async_save_room("wohnzimmer", {"thermostats": ["climate.wz_trv"]})
    updated = await store.async_save_room("wohnzimmer", {"thermostats": ["climate.wz_trv", "climate.wz_trv2"]})

    assert updated["area_id"] == "wohnzimmer"
    assert updated["thermostats"] == ["climate.wz_trv", "climate.wz_trv2"]


@pytest.mark.asyncio
async def test_save_room_with_all_fields(store):
    """Saving a room with all fields stores them correctly."""
    await store.async_load()

    room = await store.async_save_room(
        "schlafzimmer",
        {
            "thermostats": ["climate.sz_trv"],
            "acs": ["climate.sz_ac"],
            "devices": [
                {"entity_id": "climate.sz_trv", "type": "trv", "role": "auto", "heating_system_type": ""},
                {"entity_id": "climate.sz_ac", "type": "ac", "role": "auto", "heating_system_type": ""},
            ],
            "temperature_sensor": "sensor.sz_temp",
            "humidity_sensor": "sensor.sz_humidity",
            "climate_mode": "heat_only",
            "schedules": [{"entity_id": "schedule.bedroom_heating"}],
            "schedule_selector_entity": "",
            "comfort_temp": 22.0,
            "eco_temp": 18.0,
        },
    )

    assert room["area_id"] == "schlafzimmer"
    assert room["thermostats"] == ["climate.sz_trv"]
    assert room["acs"] == ["climate.sz_ac"]
    assert room["temperature_sensor"] == "sensor.sz_temp"
    assert room["humidity_sensor"] == "sensor.sz_humidity"
    assert room["climate_mode"] == "heat_only"
    assert room["schedules"] == [{"entity_id": "schedule.bedroom_heating"}]
    assert room["schedule_selector_entity"] == ""
    assert room["comfort_temp"] == 22.0
    assert room["eco_temp"] == 18.0


@pytest.mark.asyncio
async def test_get_rooms(store):
    """After saving a room it appears in get_rooms()."""
    await store.async_load()

    await store.async_save_room("wohnzimmer", {"thermostats": ["climate.wz_trv"]})

    rooms = store.get_rooms()
    assert "wohnzimmer" in rooms
    assert rooms["wohnzimmer"]["thermostats"] == ["climate.wz_trv"]


@pytest.mark.asyncio
async def test_get_room(store):
    """get_room returns the correct room or None."""
    await store.async_load()

    await store.async_save_room("kueche", {"temperature_sensor": "sensor.kueche_temp"})

    result = store.get_room("kueche")
    assert result is not None
    assert result["area_id"] == "kueche"
    assert result["temperature_sensor"] == "sensor.kueche_temp"

    assert store.get_room("nonexistent_id") is None


@pytest.mark.asyncio
async def test_delete_room(store):
    """Deleting a room removes it from the store."""
    await store.async_load()

    await store.async_save_room("badezimmer", {})
    await store.async_delete_room("badezimmer")

    assert store.get_rooms() == {}


@pytest.mark.asyncio
async def test_delete_nonexistent_raises(store):
    """Deleting a room that doesn't exist raises KeyError."""
    await store.async_load()

    with pytest.raises(KeyError):
        await store.async_delete_room("nonexistent_id")


@pytest.mark.asyncio
async def test_load_restores_data(store):
    """Loading from store restores room data correctly."""
    stored_data = {
        "rooms": {
            "wohnzimmer": {
                "area_id": "wohnzimmer",
                "thermostats": ["climate.wz_trv"],
                "acs": [],
                "devices": [{"entity_id": "climate.wz_trv", "type": "trv", "role": "auto", "heating_system_type": ""}],
                "temperature_sensor": "sensor.wz_temp",
                "climate_mode": "auto",
                "schedules": [{"entity_id": "schedule.wz_heating"}],
                "schedule_selector_entity": "",
                "comfort_temp": 21.0,
                "eco_temp": 17.0,
            }
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)

    await store.async_load()

    rooms = store.get_rooms()
    assert "wohnzimmer" in rooms
    assert rooms["wohnzimmer"]["thermostats"] == ["climate.wz_trv"]
    assert rooms["wohnzimmer"]["schedules"] == [{"entity_id": "schedule.wz_heating"}]
    assert rooms["wohnzimmer"]["schedule_selector_entity"] == ""
    assert rooms["wohnzimmer"]["comfort_temp"] == 21.0
    assert rooms["wohnzimmer"]["eco_temp"] == 17.0


@pytest.mark.asyncio
async def test_get_rooms_returns_copy(store):
    """get_rooms returns a copy, not the internal dict."""
    await store.async_load()

    await store.async_save_room("wohnzimmer", {})

    rooms = store.get_rooms()
    rooms.clear()
    assert store.get_rooms() != {}


@pytest.mark.asyncio
async def test_save_room_with_multiple_schedules(store):
    """Saving a room with multiple schedules stores them correctly."""
    await store.async_load()

    room = await store.async_save_room(
        "wohnzimmer",
        {
            "schedules": [
                {"entity_id": "schedule.morning"},
                {"entity_id": "schedule.evening"},
            ],
            "schedule_selector_entity": "input_boolean.schedule_toggle",
        },
    )

    assert room["schedules"] == [
        {"entity_id": "schedule.morning"},
        {"entity_id": "schedule.evening"},
    ]
    assert room["schedule_selector_entity"] == "input_boolean.schedule_toggle"


@pytest.mark.asyncio
async def test_get_settings_default_empty(store):
    """Fresh store returns empty settings dict."""
    await store.async_load()
    assert store.get_settings() == {}


@pytest.mark.asyncio
async def test_save_settings_persists(store):
    """Saving settings merges and persists."""
    await store.async_load()
    result = await store.async_save_settings({"outdoor_temp_sensor": "sensor.outdoor"})
    assert result["outdoor_temp_sensor"] == "sensor.outdoor"
    saved_data = store._store.async_save.call_args[0][0]
    assert saved_data["settings"]["outdoor_temp_sensor"] == "sensor.outdoor"
    assert "rooms" in saved_data


@pytest.mark.asyncio
async def test_settings_migration_from_old_store(store):
    """Stores without 'settings' key get an empty dict."""
    store._store.async_load = AsyncMock(return_value={"rooms": {"r1": {"area_id": "r1", "schedules": []}}})
    await store.async_load()
    assert store.get_settings() == {}


@pytest.mark.asyncio
async def test_orphan_settings_removed_on_load(store):
    """Legacy heating_threshold/cooling_threshold are stripped and persisted."""
    store._store.async_load = AsyncMock(
        return_value={
            "rooms": {},
            "settings": {
                "outdoor_temp_sensor": "sensor.outdoor",
                "heating_threshold": 0.3,
                "cooling_threshold": 1,
            },
        }
    )
    await store.async_load()

    settings = store.get_settings()
    assert "heating_threshold" not in settings
    assert "cooling_threshold" not in settings
    assert settings["outdoor_temp_sensor"] == "sensor.outdoor"
    saved_data = store._store.async_save.call_args[0][0]
    assert "heating_threshold" not in saved_data["settings"]
    assert "cooling_threshold" not in saved_data["settings"]


@pytest.mark.asyncio
async def test_orphan_settings_load_without_them_no_save(store):
    """Clean settings don't trigger a migration save."""
    store._store.async_load = AsyncMock(
        return_value={"rooms": {}, "settings": {"outdoor_temp_sensor": "sensor.outdoor"}}
    )
    await store.async_load()
    assert not store._store.async_save.called


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("old", "mode"),
    [
        ({}, None),
        ({"presence_clears_override": False, "presence_ends_override": False}, "keep"),
        ({"presence_clears_override": True}, "pause"),
        ({"presence_ends_override": True}, "end"),
        ({"presence_clears_override": True, "presence_ends_override": True}, "end"),
    ],
)
async def test_presence_override_migration(store, old, mode):
    """The two presence booleans become presence_override and are dropped; end wins over pause."""
    store._store.async_load = AsyncMock(return_value={"rooms": {}, "settings": {"presence_enabled": True, **old}})
    await store.async_load()

    settings = store.get_settings()
    assert settings.get("presence_override") == mode
    assert "presence_clears_override" not in settings
    assert "presence_ends_override" not in settings
    assert settings["presence_enabled"] is True
    assert store._store.async_save.called is bool(old)


@pytest.mark.asyncio
async def test_presence_override_migration_keeps_existing_new_key(store):
    store._store.async_load = AsyncMock(
        return_value={"rooms": {}, "settings": {"presence_override": "pause", "presence_ends_override": True}}
    )
    await store.async_load()
    assert store.get_settings() == {"presence_override": "pause"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("room", "expected"),
    [
        ({"dehumidifier_upper_bound": 60, "dehumidifier_entity": "humidifier.d"}, 60),
        ({"dehumidifier_upper_bound": 62, "humidity_max": None, "dehumidifier_enabled": True}, 62),
        ({"dehumidifier_upper_bound": 62, "humidity_max": 55, "dehumidifier_entity": "humidifier.d"}, 55),
        # A room without a dehumidifier only had the stored default: no humidity control from it
        ({"dehumidifier_upper_bound": 65, "dehumidifier_entity": "", "dehumidifier_enabled": False}, None),
        ({}, None),
    ],
)
async def test_dehumidifier_upper_bound_migrates_to_humidity_max(store, room, expected):
    """An unset humidity_max takes the old bound; the old key is dropped from the store and saved once."""
    store._store.async_load = AsyncMock(return_value={"rooms": {"bath": {"area_id": "bath", **room}}})
    await store.async_load()

    stored = store.get_room("bath")
    assert stored.get("humidity_max") == expected
    assert "dehumidifier_upper_bound" not in stored
    assert "dehumidifier_upper_bound" not in store._data["bath"]


@pytest.mark.asyncio
async def test_new_room_has_no_dehumidifier_upper_bound(store):
    await store.async_load()
    room = await store.async_save_room("bath", {"dehumidifier_upper_bound": 65})
    assert "dehumidifier_upper_bound" not in room


@pytest.mark.asyncio
async def test_room_lists_migrate_onto_room_flags(store):
    """Named rooms get the list's value, all others the opposite; the lists are dropped and saved once."""
    rooms = {a: {"area_id": a} for a in ("kitchen", "living", "bed")}
    settings = {"learning_disabled_rooms": ["kitchen"], "ac_morning_boost_rooms": ["living"], "hidden_rooms": ["bed"]}
    store._store.async_load = AsyncMock(return_value={"rooms": rooms, "settings": settings})
    await store.async_load()

    assert store.get_settings() == {"hidden_rooms": ["bed"]}
    assert {a: r["learning_enabled"] for a, r in store.get_rooms().items()} == {
        "kitchen": False,
        "living": True,
        "bed": True,
    }
    assert {a: r["ac_morning_boost"] for a, r in store.get_rooms().items()} == {
        "kitchen": False,
        "living": True,
        "bed": False,
    }
    store._store.async_save.assert_awaited_once()
    assert store.legacy_room_lists() == {"learning_disabled_rooms": ["kitchen"], "ac_morning_boost_rooms": ["living"]}


@pytest.mark.asyncio
async def test_empty_morning_boost_list_migrates_to_no_room_boosting(store):
    """An empty ac_morning_boost_rooms never matched a room, so every room stays off."""
    rooms = {a: {"area_id": a} for a in ("kitchen", "living")}
    store._store.async_load = AsyncMock(
        return_value={"rooms": rooms, "settings": {"ac_morning_boost_rooms": [], "learning_disabled_rooms": []}}
    )
    await store.async_load()
    assert all(r["ac_morning_boost"] is False and r["learning_enabled"] is True for r in store.get_rooms().values())
    assert store.get_settings() == {}


@pytest.mark.asyncio
async def test_rooms_without_flags_get_defaults_and_new_rooms_too(store):
    store._store.async_load = AsyncMock(return_value={"rooms": {"old": {"area_id": "old"}}, "settings": {}})
    await store.async_load()
    assert store.get_room("old")["learning_enabled"] is True
    assert store.get_room("old")["ac_morning_boost"] is False
    new = await store.async_save_room("new", {})
    assert new["learning_enabled"] is True and new["ac_morning_boost"] is False


@pytest.mark.asyncio
async def test_save_settings_translates_legacy_room_lists(store):
    await store.async_load()
    for area in ("a", "b"):
        await store.async_save_room(area, {})
    await store.async_save_settings({"learning_disabled_rooms": ["a"], "ac_morning_boost_rooms": ["b"]})
    assert store.get_room("a")["learning_enabled"] is False
    assert store.get_room("b")["learning_enabled"] is True
    assert store.get_room("a")["ac_morning_boost"] is False
    assert store.get_room("b")["ac_morning_boost"] is True
    assert "learning_disabled_rooms" not in store.get_settings()
    assert "ac_morning_boost_rooms" not in store.get_settings()
    await store.async_save_settings({"learning_disabled_rooms": []})
    assert store.get_room("a")["learning_enabled"] is True


@pytest.mark.asyncio
async def test_thermal_data_persistence(store):
    """Thermal data can be saved and retrieved."""
    await store.async_load()
    data = {"room1": {"heating_rate": 0.5, "cooling_rate": -0.3}}
    await store.async_save_thermal_data(data)
    result = store.get_thermal_data()
    assert result == data


@pytest.mark.asyncio
async def test_thermal_data_migration_from_old_store(store):
    """Old store without thermal_data key loads cleanly."""
    store._store.async_load = AsyncMock(return_value={"rooms": {"r1": {"area_id": "r1", "schedules": []}}})
    await store.async_load()
    # After fresh load, thermal data should be empty dict
    assert store.get_thermal_data() == {}


# ---------------------------------------------------------------------------
# Split heat/cool temperature migration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_migrate_room_temps_adds_split_fields(store):
    """Room with only comfort_temp/eco_temp gets split fields on read."""
    from custom_components.roommind.const import DEFAULT_COMFORT_COOL, DEFAULT_ECO_COOL

    stored_data = {
        "rooms": {
            "wohnzimmer": {
                "area_id": "wohnzimmer",
                "comfort_temp": 22.0,
                "eco_temp": 18.0,
                "thermostats": [],
                "acs": [],
                "schedules": [],
            }
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)
    await store.async_load()

    room = store.get_room("wohnzimmer")
    assert room is not None
    assert room["comfort_heat"] == 22.0
    assert room["comfort_cool"] == DEFAULT_COMFORT_COOL  # 24.0
    assert room["eco_heat"] == 18.0
    assert room["eco_cool"] == DEFAULT_ECO_COOL  # 27.0


@pytest.mark.asyncio
async def test_migrate_room_temps_preserves_existing(store):
    """Room that already has split fields is not overwritten by migration."""
    stored_data = {
        "rooms": {
            "wohnzimmer": {
                "area_id": "wohnzimmer",
                "comfort_temp": 22.0,
                "eco_temp": 18.0,
                "comfort_heat": 20.0,
                "comfort_cool": 25.0,
                "eco_heat": 16.0,
                "eco_cool": 28.0,
                "thermostats": [],
                "acs": [],
                "schedules": [],
            }
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)
    await store.async_load()

    room = store.get_room("wohnzimmer")
    assert room is not None
    # Migration must NOT overwrite existing split fields
    assert room["comfort_heat"] == 20.0
    assert room["comfort_cool"] == 25.0
    assert room["eco_heat"] == 16.0
    assert room["eco_cool"] == 28.0


# ---------------------------------------------------------------------------
# Reverse-sync: comfort_temp/eco_temp → comfort_heat/eco_heat
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_save_comfort_temp_reverse_syncs_comfort_heat(store):
    """Saving comfort_temp without comfort_heat should update comfort_heat too."""
    await store.async_load()

    # Create a room first (so it has comfort_heat from defaults)
    await store.async_save_room("wohnzimmer", {"thermostats": ["climate.wz_trv"]})

    # Now update with only comfort_temp (no comfort_heat in the dict)
    updated = await store.async_save_room("wohnzimmer", {"comfort_temp": 22.0})

    assert updated["comfort_heat"] == 22.0


@pytest.mark.asyncio
async def test_save_eco_temp_reverse_syncs_eco_heat(store):
    """Saving eco_temp without eco_heat should update eco_heat too."""
    await store.async_load()

    # Create a room first
    await store.async_save_room("wohnzimmer", {"thermostats": ["climate.wz_trv"]})

    # Now update with only eco_temp (no eco_heat in the dict)
    updated = await store.async_save_room("wohnzimmer", {"eco_temp": 16.0})

    assert updated["eco_heat"] == 16.0


@pytest.mark.asyncio
async def test_save_room_syncs_comfort_heat_to_comfort_temp_on_update(store):
    """Updating an existing room with comfort_heat should sync comfort_temp."""
    await store.async_load()
    await store.async_save_room("wohnzimmer", {})
    updated = await store.async_save_room("wohnzimmer", {"comfort_heat": 23.0})
    assert updated["comfort_temp"] == 23.0


@pytest.mark.asyncio
async def test_save_room_syncs_eco_heat_to_eco_temp_on_update(store):
    """Updating an existing room with eco_heat should sync eco_temp."""
    await store.async_load()
    await store.async_save_room("wohnzimmer", {})
    updated = await store.async_save_room("wohnzimmer", {"eco_heat": 15.0})
    assert updated["eco_temp"] == 15.0


@pytest.mark.asyncio
async def test_update_room_override_change_disarms_presence_end(store):
    """A new or cleared override starts unarmed, only the coordinator arms it."""
    await store.async_load()
    await store.async_save_room("wohnzimmer", {})
    await store.async_update_room("wohnzimmer", {"override_home_seen": True})
    room = await store.async_update_room("wohnzimmer", {"override_heat": 23.0, "override_cool": None})
    assert room["override_home_seen"] is False
    await store.async_update_room("wohnzimmer", {"override_home_seen": True})
    room = await store.async_update_room("wohnzimmer", {"comfort_heat": 22.0})
    assert room["override_home_seen"] is True
    changes = {"area_id": "x", "override_heat": None}
    await store.async_update_room("wohnzimmer", changes)
    assert changes == {"area_id": "x", "override_heat": None}


@pytest.mark.asyncio
async def test_update_room_missing_raises_key_error(store):
    """async_update_room on a non-existent room should raise KeyError."""
    await store.async_load()
    with pytest.raises(KeyError):
        await store.async_update_room("nonexistent", {"comfort_temp": 21.0})


@pytest.mark.asyncio
async def test_is_outdoor_default(store):
    """Saving without is_outdoor defaults to False; explicit True persists."""
    await store.async_load()

    room = await store.async_save_room("terrasse", {})
    assert room["is_outdoor"] is False

    outdoor = await store.async_save_room("balkon", {"is_outdoor": True})
    assert outdoor["is_outdoor"] is True


@pytest.mark.asyncio
async def test_save_room_defaults_valve_protection_exclude(store):
    """Saving a room without valve_protection_exclude defaults to empty list."""
    await store.async_load()

    room = await store.async_save_room("wohnzimmer", {"thermostats": ["climate.wz_trv"]})

    assert room["valve_protection_exclude"] == []


@pytest.mark.asyncio
async def test_save_room_defaults_heat_source_orchestration(store):
    """Saving a room without heat source fields defaults correctly."""
    await store.async_load()

    room = await store.async_save_room("wohnzimmer", {})

    assert room["heat_source_orchestration"] is False
    assert room["heat_source_primary_delta"] == 1.5
    assert room["heat_source_outdoor_threshold"] == 5.0
    assert room["heat_source_ac_min_outdoor"] == -15.0


@pytest.mark.asyncio
async def test_save_room_heat_source_explicit_values(store):
    """Saving with explicit heat source config stores them correctly."""
    await store.async_load()

    room = await store.async_save_room(
        "wohnzimmer",
        {
            "heat_source_orchestration": True,
            "heat_source_primary_delta": 2.0,
            "heat_source_outdoor_threshold": 8.0,
            "heat_source_ac_min_outdoor": -10.0,
        },
    )

    assert room["heat_source_orchestration"] is True
    assert room["heat_source_primary_delta"] == 2.0
    assert room["heat_source_outdoor_threshold"] == 8.0
    assert room["heat_source_ac_min_outdoor"] == -10.0


@pytest.mark.asyncio
async def test_save_room_heat_source_update_merges(store):
    """Updating an existing room with heat source fields merges them."""
    await store.async_load()
    await store.async_save_room("wohnzimmer", {})
    updated = await store.async_save_room("wohnzimmer", {"heat_source_orchestration": True})
    assert updated["heat_source_orchestration"] is True
    # Other heat source defaults should remain from creation
    assert updated["heat_source_primary_delta"] == 1.5


# ---------------------------------------------------------------------------
# Unified Device Model migration and sync
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_migration_legacy_room_gets_devices(store):
    """Room loaded without 'devices' key gets it via migration."""
    stored_data = {
        "rooms": {
            "wohnzimmer": {
                "area_id": "wohnzimmer",
                "thermostats": ["climate.trv1", "climate.trv2"],
                "acs": ["climate.ac1"],
                "heating_system_type": "radiator",
                "schedules": [],
            }
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)
    await store.async_load()

    # Migration should have persisted
    assert store._store.async_save.called

    room = store.get_room("wohnzimmer")
    assert "devices" in room
    assert len(room["devices"]) == 3
    # TRVs get the room-level heating_system_type
    assert room["devices"][0] == {
        "entity_id": "climate.trv1",
        "type": "trv",
        "role": "auto",
        "heating_system_type": "radiator",
        "idle_action": "off",
        "idle_fan_mode": "low",
        "setpoint_mode": "proportional",
        "coil_dry": "inherit",
        "coil_dry_minutes": 0,
        "coil_dry_mode": "",
        "coil_dry_fan_mode": "",
    }
    assert room["devices"][2] == {
        "entity_id": "climate.ac1",
        "type": "ac",
        "role": "auto",
        "heating_system_type": "",
        "idle_action": "off",
        "idle_fan_mode": "low",
        "setpoint_mode": "proportional",
        "coil_dry": "inherit",
        "coil_dry_minutes": 0,
        "coil_dry_mode": "",
        "coil_dry_fan_mode": "",
    }
    # Legacy keys are consistent
    assert room["thermostats"] == ["climate.trv1", "climate.trv2"]
    assert room["acs"] == ["climate.ac1"]


@pytest.mark.asyncio
async def test_migration_room_with_devices_not_saved(store):
    """Room already having 'devices' key does not trigger migration save."""
    stored_data = {
        "rooms": {
            "wohnzimmer": {
                "area_id": "wohnzimmer",
                "thermostats": ["climate.trv1"],
                "acs": [],
                "devices": [{"entity_id": "climate.trv1", "type": "trv", "role": "auto", "heating_system_type": ""}],
                "schedules": [],
            }
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)
    await store.async_load()

    # No migration save needed
    assert not store._store.async_save.called


@pytest.mark.asyncio
async def test_save_room_with_devices_syncs_legacy(store):
    """Saving with 'devices' regenerates thermostats/acs from devices."""
    await store.async_load()
    room = await store.async_save_room(
        "wohnzimmer",
        {
            "devices": [
                {"entity_id": "climate.trv1", "type": "trv", "role": "auto", "heating_system_type": "underfloor"},
                {"entity_id": "climate.ac1", "type": "ac", "role": "auto", "heating_system_type": ""},
            ],
        },
    )
    assert room["thermostats"] == ["climate.trv1"]
    assert room["acs"] == ["climate.ac1"]
    assert room["heating_system_type"] == "underfloor"


@pytest.mark.asyncio
async def test_save_room_with_legacy_syncs_devices(store):
    """Saving with thermostats/acs (no devices) regenerates devices."""
    await store.async_load()
    room = await store.async_save_room(
        "wohnzimmer",
        {
            "thermostats": ["climate.trv1"],
            "acs": ["climate.ac1"],
            "heating_system_type": "radiator",
        },
    )
    assert "devices" in room
    assert len(room["devices"]) == 2
    assert room["devices"][0]["entity_id"] == "climate.trv1"
    assert room["devices"][0]["type"] == "trv"
    assert room["devices"][0]["heating_system_type"] == "radiator"
    assert room["devices"][1]["entity_id"] == "climate.ac1"
    assert room["devices"][1]["type"] == "ac"
    assert room["devices"][1]["heating_system_type"] == ""


@pytest.mark.asyncio
async def test_update_existing_with_devices_syncs_legacy(store):
    """Updating an existing room with 'devices' regenerates legacy keys."""
    await store.async_load()
    await store.async_save_room("wohnzimmer", {"thermostats": ["climate.trv1"]})
    updated = await store.async_save_room(
        "wohnzimmer",
        {
            "devices": [
                {"entity_id": "climate.trv1", "type": "trv", "role": "auto", "heating_system_type": ""},
                {"entity_id": "climate.trv2", "type": "trv", "role": "auto", "heating_system_type": ""},
            ],
        },
    )
    assert updated["thermostats"] == ["climate.trv1", "climate.trv2"]
    assert updated["acs"] == []


@pytest.mark.asyncio
async def test_update_existing_with_legacy_syncs_devices(store):
    """Updating an existing room with thermostats (no devices) regenerates devices."""
    await store.async_load()
    # Create room with devices
    await store.async_save_room(
        "wohnzimmer",
        {
            "devices": [{"entity_id": "climate.trv1", "type": "trv", "role": "auto", "heating_system_type": ""}],
        },
    )
    # Update with legacy format (old frontend) — no devices key
    updated = await store.async_save_room(
        "wohnzimmer",
        {
            "thermostats": ["climate.trv1", "climate.trv2"],
            "acs": ["climate.ac1"],
        },
    )
    assert len(updated["devices"]) == 3
    assert updated["devices"][0]["entity_id"] == "climate.trv1"
    assert updated["devices"][0]["type"] == "trv"
    assert updated["devices"][1]["entity_id"] == "climate.trv2"
    assert updated["devices"][1]["type"] == "trv"
    assert updated["devices"][2]["entity_id"] == "climate.ac1"
    assert updated["devices"][2]["type"] == "ac"


@pytest.mark.asyncio
async def test_migration_heat_pump_to_ac(store):
    """Rooms with heat_pump devices get migrated to ac on load."""
    stored_data = {
        "rooms": {
            "wohnzimmer": {
                "area_id": "wohnzimmer",
                "thermostats": ["climate.trv1"],
                "acs": ["climate.hp1"],
                "devices": [
                    {"entity_id": "climate.trv1", "type": "trv", "role": "auto", "heating_system_type": ""},
                    {"entity_id": "climate.hp1", "type": "heat_pump", "role": "auto", "heating_system_type": ""},
                ],
                "schedules": [],
            }
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)
    await store.async_load()

    # Migration should have persisted
    assert store._store.async_save.called

    room = store.get_room("wohnzimmer")
    # heat_pump should be migrated to ac
    assert room["devices"][1]["type"] == "ac"
    assert room["acs"] == ["climate.hp1"]


def test_migrate_override_auto_creates_dead_band():
    from custom_components.roommind.store import _migrate_override_fields

    room = {"climate_mode": "auto", "comfort_cool": 24.0, "override_temp": 21.0}
    _migrate_override_fields(room)
    assert "override_temp" not in room
    assert room["override_heat"] == 21.0
    assert room["override_cool"] == 24.0


def test_migrate_override_auto_legacy_above_comfort_cool():
    from custom_components.roommind.store import _migrate_override_fields

    room = {"climate_mode": "auto", "comfort_cool": 24.0, "override_temp": 26.0}
    _migrate_override_fields(room)
    assert room["override_heat"] == 26.0
    assert room["override_cool"] == 26.0


def test_migrate_override_heat_only():
    from custom_components.roommind.store import _migrate_override_fields

    room = {"climate_mode": "heat_only", "override_temp": 22.0}
    _migrate_override_fields(room)
    assert room["override_heat"] == 22.0
    assert room["override_cool"] is None


def test_migrate_override_cool_only():
    from custom_components.roommind.store import _migrate_override_fields

    room = {"climate_mode": "cool_only", "override_temp": 22.0}
    _migrate_override_fields(room)
    assert room["override_heat"] is None
    assert room["override_cool"] == 22.0


def test_migrate_override_none_value_dropped():
    from custom_components.roommind.store import _migrate_override_fields

    room = {"climate_mode": "auto", "override_temp": None}
    _migrate_override_fields(room)
    assert "override_temp" not in room
    assert "override_heat" not in room
    assert "override_cool" not in room


def test_migrate_override_no_legacy_is_noop():
    from custom_components.roommind.store import _migrate_override_fields

    room = {"climate_mode": "auto", "override_heat": 19.0, "override_cool": 26.0}
    _migrate_override_fields(room)
    assert room["override_heat"] == 19.0
    assert room["override_cool"] == 26.0
    assert "override_temp" not in room


@pytest.mark.asyncio
async def test_migration_override_temp_on_load(store):
    """Rooms with legacy override_temp get migrated and persisted on load."""
    stored_data = {
        "rooms": {
            "wohnzimmer": {
                "area_id": "wohnzimmer",
                "climate_mode": "auto",
                "comfort_cool": 24.0,
                "override_temp": 21.0,
                "override_type": "custom",
                "override_until": None,
                "schedules": [],
            }
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)
    await store.async_load()

    assert store._store.async_save.called

    room = store.get_room("wohnzimmer")
    assert "override_temp" not in room
    assert room["override_heat"] == 21.0
    assert room["override_cool"] == 24.0


@pytest.mark.asyncio
async def test_migrate_mold_intensity_empty_string_to_none(store):
    """A stored "" (inherit) reads as None."""
    stored_data = {
        "rooms": {
            "bad": {
                "area_id": "bad",
                "mold_prevention_intensity": "",
                "thermostats": [],
                "acs": [],
                "schedules": [],
            },
            "kueche": {
                "area_id": "kueche",
                "mold_prevention_intensity": "light",
                "thermostats": [],
                "acs": [],
                "schedules": [],
            },
        }
    }
    store._store.async_load = AsyncMock(return_value=stored_data)
    await store.async_load()

    assert store.get_room("bad")["mold_prevention_intensity"] is None
    assert store.get_room("kueche")["mold_prevention_intensity"] == "light"


@pytest.mark.asyncio
async def test_a_rooms_own_window_close_delay_is_dropped(store):
    """The close delay is a global setting only; stored room values go."""
    rooms = {"a": {"area_id": "a", "window_close_delay": 0}, "b": {"area_id": "b", "window_close_delay": 120}}
    store._store.async_load = AsyncMock(return_value={"rooms": rooms, "settings": {}})
    await store.async_load()
    assert "window_close_delay" not in store.get_rooms()["a"]
    assert "window_close_delay" not in store.get_rooms()["b"]


@pytest.mark.asyncio
async def test_reads_are_independent_copies(store):
    """Callers change what they read; nested data and unusual types must not reach the stored room."""
    when = datetime(2026, 1, 1)
    devices = [{"entity_id": "climate.a", "type": "trv"}]
    store._data["r"] = {"thermostats": ["climate.a"], "devices": devices, "at": when, "pair": (1, [2])}
    room = store.get_room("r")
    assert (room["at"], room["pair"]) == (when, (1, [2]))
    room["devices"][0]["entity_id"] = "climate.b"
    room["pair"][1].append(3)
    store.get_rooms()["r"]["devices"].clear()
    assert store._data["r"]["devices"][0]["entity_id"] == "climate.a"
    assert store._data["r"]["pair"] == (1, [2])
