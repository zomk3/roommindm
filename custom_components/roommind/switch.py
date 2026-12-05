"""Switch platform for RoomMind."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, VACATION_SENTINEL_UNTIL
from .coordinator import RoomMindConfigEntry, RoomMindCoordinator
from .store import get_store
from .utils.area_utils import rooms_with_area

# Coordinator entities: updates come from the coordinator, commands need no limit
PARALLEL_UPDATES = 0


def _create_room_switches(
    coordinator: RoomMindCoordinator,
    area_id: str,
) -> list[SwitchEntity]:
    """Create switch entities for a room."""
    return [RoomMindCoverAutoSwitch(coordinator, area_id)]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RoomMindConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up RoomMind switch entities from a config entry."""
    coordinator = entry.runtime_data
    store = get_store(hass)
    coordinator.async_add_switch_entities = async_add_entities

    entities: list[SwitchEntity] = [
        RoomMindVacationSwitch(coordinator),
        RoomMindGlobalClimateControlSwitch(coordinator),
    ]

    rooms = rooms_with_area(hass, store.get_rooms())
    for area_id, room in rooms.items():
        entities.append(RoomMindClimateControlSwitch(coordinator, area_id))
        coordinator.climate_control_switch_areas.add(area_id)
        if room.get("covers"):
            entities.extend(_create_room_switches(coordinator, area_id))
            coordinator.switch_entity_areas.add(area_id)

    async_add_entities(entities)


class RoomMindCoverAutoSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to toggle automatic cover control per room."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "cover_auto"

    def __init__(self, coordinator: RoomMindCoordinator, area_id: str) -> None:
        super().__init__(coordinator)
        self._area_id = area_id
        self._attr_unique_id = f"{DOMAIN}_{area_id}_cover_auto"
        self._attr_name = f"{area_id} Cover Auto"
        self.entity_id = f"switch.{DOMAIN}_{area_id}_cover_auto"

    @property
    def is_on(self) -> bool:
        """Return True if automatic cover control is enabled."""
        store = get_store(self.coordinator.hass)
        room = store.get_room(self._area_id)
        return bool(room.get("covers_auto_enabled", False)) if room else False

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable automatic cover control."""
        store = get_store(self.coordinator.hass)
        await store.async_update_room(self._area_id, {"covers_auto_enabled": True})
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable automatic cover control."""
        store = get_store(self.coordinator.hass)
        await store.async_update_room(self._area_id, {"covers_auto_enabled": False})
        await self.coordinator.async_request_refresh()


class RoomMindClimateControlSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "room_climate_control"

    def __init__(self, coordinator: RoomMindCoordinator, area_id: str) -> None:
        super().__init__(coordinator)
        self._area_id = area_id
        self._attr_unique_id = f"{DOMAIN}_{area_id}_climate_control"
        self._attr_name = f"{area_id} Climate Control"
        self.entity_id = f"switch.{DOMAIN}_{area_id}_climate_control"

    @property
    def is_on(self) -> bool:
        store = get_store(self.coordinator.hass)
        room = store.get_room(self._area_id)
        return bool(room.get("climate_control_enabled", True)) if room else True

    async def async_turn_on(self, **kwargs: Any) -> None:
        store = get_store(self.coordinator.hass)
        await store.async_update_room(self._area_id, {"climate_control_enabled": True})
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        store = get_store(self.coordinator.hass)
        await store.async_update_room(self._area_id, {"climate_control_enabled": False})
        await self.coordinator.async_request_refresh()


class RoomMindVacationSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to toggle vacation mode globally."""

    _attr_has_entity_name = True
    _attr_translation_key = "vacation"

    def __init__(self, coordinator: RoomMindCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_vacation"
        self._attr_name = "Vacation Mode"
        self.entity_id = f"switch.{DOMAIN}_vacation"

    @property
    def is_on(self) -> bool:
        """Return True if vacation mode is active."""
        store = get_store(self.coordinator.hass)
        settings = store.get_settings()
        vacation_until = settings.get("vacation_until")
        return bool(vacation_until is not None and time.time() < vacation_until)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Activate vacation mode with stored temp, no end date."""
        store = get_store(self.coordinator.hass)
        settings = store.get_settings()
        temp = settings.get("vacation_temp", 15.0)
        await store.async_save_settings(
            {
                "vacation_temp": temp,
                "vacation_until": VACATION_SENTINEL_UNTIL,
            }
        )
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deactivate vacation mode."""
        store = get_store(self.coordinator.hass)
        await store.async_save_settings({"vacation_until": None})
        await self.coordinator.async_request_refresh()


class RoomMindGlobalClimateControlSwitch(CoordinatorEntity, SwitchEntity):
    """Switch mirroring the global climate control setting of the settings page (#291)."""

    _attr_has_entity_name = True
    _attr_translation_key = "climate_control"

    def __init__(self, coordinator: RoomMindCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_climate_control"
        self._attr_name = "RoomMind Climate Control"
        self.entity_id = f"switch.{DOMAIN}_climate_control"

    @property
    def is_on(self) -> bool:
        store = get_store(self.coordinator.hass)
        return bool(store.get_settings().get("climate_control_active", True))

    async def async_turn_on(self, **kwargs: Any) -> None:
        store = get_store(self.coordinator.hass)
        await store.async_save_settings({"climate_control_active": True})
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        store = get_store(self.coordinator.hass)
        await store.async_save_settings({"climate_control_active": False})
        await self.coordinator.async_request_refresh()
