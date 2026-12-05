"""Base entities and devices: one device per room, one for RoomMind itself (Q-M4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, VERSION
from .store import find_store

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import RoomMindCoordinator

# Device identifier of RoomMind itself; area ids are slugs and never contain a hyphen
GLOBAL_DEVICE_ID = "roommind-global"
MANUFACTURER = "RoomMind"


def _area(hass: HomeAssistant, area_id: str) -> ar.AreaEntry | None:
    try:
        return ar.async_get(hass).async_get_area(area_id)
    except (KeyError, AttributeError, TypeError):  # no area registry loaded
        return None


def room_device_name(hass: HomeAssistant, area_id: str) -> str:
    """The room's display name, else its area's name, else the area id."""
    store = find_store(hass)
    room = (store.get_room(area_id) if store is not None else None) or {}
    if display_name := room.get("display_name"):
        return str(display_name)
    area = _area(hass, area_id)
    return area.name if area is not None else area_id


def global_device_info() -> DeviceInfo:
    """The device for RoomMind's global entities (vacation mode, climate control)."""
    return DeviceInfo(
        identifiers={(DOMAIN, GLOBAL_DEVICE_ID)},
        name="RoomMind",
        manufacturer=MANUFACTURER,
        entry_type=DeviceEntryType.SERVICE,
        sw_version=VERSION,
    )


def async_create_global_device(hass: HomeAssistant, config_entry_id: str) -> None:
    """Register RoomMind's own device before the platforms add their entities.

    Plain keywords: HA 2026.12 deprecates unpacking a DeviceInfo, older releases lack
    ``async_get_or_create_from_info``.
    """
    dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry_id,
        identifiers={(DOMAIN, GLOBAL_DEVICE_ID)},
        name="RoomMind",
        manufacturer=MANUFACTURER,
        entry_type=DeviceEntryType.SERVICE,
        sw_version=VERSION,
    )


def room_device_info(hass: HomeAssistant, area_id: str) -> DeviceInfo:
    """The device of one room.

    Home Assistant puts a new device into ``suggested_area`` once; an area the user changes
    later stays as it is.
    """
    area = _area(hass, area_id)
    # Keyword, not item assignment: HA 2026.12 made DeviceInfo a dataclass
    return DeviceInfo(
        identifiers={(DOMAIN, area_id)},
        name=room_device_name(hass, area_id),
        manufacturer=MANUFACTURER,
        model="Room",
        entry_type=DeviceEntryType.SERVICE,
        suggested_area=area.name if area is not None else None,
    )


def find_device(hass: HomeAssistant, identifier: str) -> dr.DeviceEntry | None:
    """RoomMind's device with this identifier.

    HA 2026.12 deprecates ``async_get_device`` in favour of ``async_get_devices``; older releases
    (hacs.json allows 2026.5) only have the former.
    """
    registry = dr.async_get(hass)
    key = (DOMAIN, identifier)
    if hasattr(registry, "async_get_devices"):
        devices = registry.async_get_devices(identifiers={key})
        return devices[0] if devices else None
    return registry.async_get_device(identifiers={key})


def async_update_room_device_name(hass: HomeAssistant, area_id: str) -> None:
    """Follow a renamed room or area; a name the user gave the device takes precedence anyway."""
    device = find_device(hass, area_id)
    if device is None:
        return
    name = room_device_name(hass, area_id)
    if device.name != name:
        dr.async_get(hass).async_update_device(device.id, name=name)


def async_remove_room_device(hass: HomeAssistant, area_id: str) -> None:
    """Remove a room's device once its entities are gone (room deleted or resting)."""
    device = find_device(hass, area_id)
    if device is not None:
        dr.async_get(hass).async_remove_device(device.id)


def async_remove_stale_room_devices(hass: HomeAssistant, config_entry_id: str, running: set[str]) -> None:
    """At startup: drop the devices of rooms deleted, or resting without area, while HA was down."""
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, config_entry_id):
        area_id = room_area_id(device)
        if area_id is not None and area_id not in running:
            registry.async_remove_device(device.id)


def async_drop_redundant_own_area(hass: HomeAssistant, entity_id: str) -> None:
    """A device's main entity follows its device's area; its own copy of that area goes.

    Up to 2.4 RoomMind put the room climate into the room's area itself. As the main entity of
    the room device (no name of its own) it must not carry an area: Home Assistant 2026.12
    raises a repair for it. Only an area equal to the device's goes; a different one was chosen
    by the user and stays (the repair then asks them).
    """
    entities = er.async_get(hass)
    entry = entities.async_get(entity_id)
    if entry is None or entry.area_id is None or entry.name is not None or entry.device_id is None:
        return
    device = dr.async_get(hass).async_get(entry.device_id)
    if device is not None and device.area_id == entry.area_id:
        entities.async_update_entity(entity_id, area_id=None)


def room_area_id(device: dr.DeviceEntry) -> str | None:
    """The area id a room device belongs to; None for RoomMind's own device."""
    for domain, identifier in device.identifiers:
        if domain == DOMAIN and identifier != GLOBAL_DEVICE_ID:
            return str(identifier)
    return None


class RoomMindEntity(CoordinatorEntity["RoomMindCoordinator"]):
    """An entity on RoomMind's own device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RoomMindCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_device_info = global_device_info()


class RoomMindRoomEntity(CoordinatorEntity["RoomMindCoordinator"]):
    """An entity on its room's device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RoomMindCoordinator, area_id: str) -> None:
        super().__init__(coordinator)
        self._area_id = area_id
        self._attr_device_info = room_device_info(coordinator.hass, area_id)
