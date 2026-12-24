"""RoomMind – Holistic room climate management for Home Assistant."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from collections.abc import Callable
from pathlib import Path

from homeassistant.components.frontend import (
    add_extra_js_url,
    async_register_built_in_panel,
    async_remove_panel,
    remove_extra_js_url,
)
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .climate import async_register_actions
from .const import DOMAIN, PLATFORMS, VERSION
from .control.direct_valve import async_release_all_valves, clear_valve_cache
from .coordinator import RoomMindConfigEntry, RoomMindCoordinator
from .deprecation import async_schedule_deprecation_check
from .entity import async_create_global_device, async_update_room_device_name, room_area_id
from .repairs import async_check_presence_persons
from .store import DATA_STORE, RoomMindStore, find_store, get_store
from .utils.area_utils import rooms_with_area
from .utils.device_utils import configured_valves
from .websocket import async_register_websocket_commands
from .websocket.rooms import async_pause_room, async_resume_room

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

CARD_URL = "/roommind/roommind-card.js"
DATA_CARD_REGISTERED = "card_registered"
DATA_PANEL_REGISTERED = "panel_registered"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the RoomMind integration (YAML, runs once)."""
    hass.data.setdefault(DOMAIN, {})
    async_register_websocket_commands(hass)
    async_register_actions(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RoomMindConfigEntry) -> bool:
    """Set up RoomMind from a config entry."""
    # The store outlives a reload: the websocket API (registered once in async_setup) reads it too
    if find_store(hass) is None:
        await _async_migrate_storage(hass)
        store = RoomMindStore(hass)
        await store.async_load()
        hass.data[DOMAIN][DATA_STORE] = store

    clear_valve_cache()  # after an unload, which stopped valve control
    coordinator = RoomMindCoordinator(hass, entry)
    # Before the first refresh: its commands are what later setpoint changes are judged against (#259)
    entry.async_on_unload(coordinator.device_setpoints.async_track(hass))
    # Opted-in cooling monitors refresh at once, including app writes; the coordinator follows the room config
    entry.async_on_unload(coordinator.async_unsubscribe_cooling_monitors)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    # Exists from the start, also before the switch platform adds its global entities
    async_create_global_device(hass, entry.entry_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(async_track_area_changes(hass))

    # Clean up orphaned entities (e.g. cover entities for rooms without covers)
    coordinator.cleanup_orphaned_entities()
    async_schedule_deprecation_check(hass)
    async_check_presence_persons(hass)

    await _async_register_panel(hass)
    await _async_register_card(hass)
    await _async_check_version_mismatch(hass)

    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: RoomMindConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing a room device whose room no longer exists; RoomMind's own device and live rooms stay."""
    area_id = room_area_id(device_entry)
    if area_id is None:
        return False
    return get_store(hass).get_room(area_id) is None


def async_track_area_changes(hass: HomeAssistant) -> Callable[[], None]:
    """A room rests while its Home Assistant area is deleted and runs again once it is back (#494)."""

    async def _async_area_updated(event: Event[ar.EventAreaRegistryUpdatedData]) -> None:
        area_id = event.data["area_id"]
        if get_store(hass).get_room(area_id) is None:
            return
        if event.data["action"] == "remove":
            _LOGGER.info("Area '%s' was deleted, its room rests until the area is back or it is deleted", area_id)
            await async_pause_room(hass, area_id)
        elif event.data["action"] == "create":
            _LOGGER.info("Area '%s' is back, its room runs again", area_id)
            await async_resume_room(hass, area_id)
        elif event.data["action"] == "update":
            # A room without a display name is named after its area
            async_update_room_device_name(hass, area_id)

    unsub: Callable[[], None] = hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, _async_area_updated)
    return unsub


async def _async_migrate_storage(hass: HomeAssistant) -> None:
    """Migrate storage from old 'roomsense' name if present."""
    storage_dir = Path(hass.config.path(".storage"))
    await hass.async_add_executor_job(_migrate_storage_sync, storage_dir)


def _migrate_storage_sync(storage_dir: Path) -> None:
    """Blocking portion of storage migration — must run in an executor."""
    # Rename main storage file
    old_path = storage_dir / "roomsense"
    new_path = storage_dir / "roommind"
    if old_path.exists() and not new_path.exists():
        old_path.rename(new_path)
        _LOGGER.info("Migrated storage file from 'roomsense' to 'roommind'")
    # Update the internal storage key so HA's Store recognises the data
    if new_path.exists():
        try:
            data = json.loads(new_path.read_text())
            if data.get("key") == "roomsense":
                data["key"] = "roommind"
                new_path.write_text(json.dumps(data, indent=2))
                _LOGGER.info("Migrated storage key from 'roomsense' to 'roommind'")
        except (OSError, ValueError, AttributeError):
            _LOGGER.warning("Failed to migrate storage key", exc_info=True)
    # Migrate history CSV directory
    old_history = storage_dir / "roomsense_history"
    new_history = storage_dir / "roommind_history"
    if old_history.exists():
        if not new_history.exists():
            old_history.rename(new_history)
            _LOGGER.info("Migrated history directory to 'roommind_history'")
        else:
            # Both exist — merge old CSVs into new (append old data before new)
            for old_csv in old_history.iterdir():
                new_csv = new_history / old_csv.name
                if new_csv.exists():
                    old_lines = old_csv.read_text().splitlines()
                    new_lines = new_csv.read_text().splitlines()
                    # old_lines[0] is header, old_lines[1:] is data
                    # new_lines[0] is header, new_lines[1:] is new data
                    merged = old_lines + new_lines[1:]
                    new_csv.write_text("\n".join(merged) + "\n")
                else:
                    old_csv.rename(new_csv)
            shutil.rmtree(old_history)
            _LOGGER.info("Merged old history into 'roommind_history'")


async def async_unload_entry(hass: HomeAssistant, entry: RoomMindConfigEntry) -> bool:
    """Unload a RoomMind config entry."""
    unload_ok: bool = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await _async_release_all_valves(hass)
        if (coordinator := getattr(entry, "runtime_data", None)) is not None:
            coordinator.cancel_master_delay_timers()
            await coordinator.async_release_shared()
        # Single config entry: nothing is left to show in the sidebar or on dashboards
        _async_unregister_frontend(hass)
    return unload_ok


async def _async_release_all_valves(hass: HomeAssistant) -> None:
    """Hand pinned valves back to their TRVs (#413): without RoomMind nobody would.

    A reload pins them again on the next cycle.
    """
    store = find_store(hass)
    await async_release_all_valves(
        hass, configured_valves(rooms_with_area(hass, store.get_rooms())) if store is not None else {}
    )


async def _async_check_version_mismatch(hass: HomeAssistant) -> None:
    """Compare in-memory VERSION (from boot) with manifest.json on disk."""
    manifest_path = Path(__file__).parent / "manifest.json"
    try:
        disk_version: str = await hass.async_add_executor_job(lambda: json.loads(manifest_path.read_text())["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return

    if disk_version != VERSION:
        ir.async_create_issue(
            hass,
            DOMAIN,
            "restart_required",
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="restart_required",
            translation_placeholders={"version": disk_version},
        )
        _LOGGER.warning(
            "RoomMind on disk is %s but running %s – restart required",
            disk_version,
            VERSION,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, "restart_required")


def _file_hash(path: Path) -> str:
    """Short content hash of *path*, for cache busting; the version when it cannot be read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return VERSION


async def _async_register_card(hass: HomeAssistant) -> None:
    """Load the dashboard card on every frontend page, so it needs no manual resource (#346).

    The version query makes browsers fetch the new card after an update.
    """
    if hass.data[DOMAIN].get(DATA_CARD_REGISTERED):
        return

    card_js = Path(__file__).parent / "frontend" / "roommind-card.js"
    if not card_js.exists():
        _LOGGER.warning("RoomMind card JS not found at %s – dashboard card not available", card_js)
        return

    try:
        await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card_js), False)])
    except RuntimeError:
        _LOGGER.debug("RoomMind card static path already registered")

    add_extra_js_url(hass, _card_url())
    hass.data[DOMAIN][DATA_CARD_REGISTERED] = True


async def _async_register_panel(hass: HomeAssistant) -> None:
    """Register the RoomMind custom panel in the sidebar.

    The content hash query (the version when the bundle cannot be read) makes browsers fetch
    the new panel after an update instead of a cached one.
    """
    if hass.data[DOMAIN].get(DATA_PANEL_REGISTERED):
        return

    panel_js = Path(__file__).parent / "frontend" / "roommind-panel.js"
    if not panel_js.exists():
        _LOGGER.warning(
            "RoomMind panel JS not found at %s – sidebar panel not registered",
            panel_js,
        )
        return

    # Content hash in the URL: a new build is a new URL, so no browser or app cache
    # keeps serving the previous panel after an update
    panel_hash = await hass.async_add_executor_job(_file_hash, panel_js)

    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig("/roommind/roommind-panel.js", str(panel_js), False)]
        )
    except RuntimeError:
        _LOGGER.debug("RoomMind static path already registered")

    try:
        async_register_built_in_panel(
            hass,
            component_name="custom",
            sidebar_title="RoomMind",
            sidebar_icon="mdi:home-thermometer",
            frontend_url_path="roommind",
            require_admin=True,
            config={
                "_panel_custom": {
                    "name": "roommind-panel",
                    "embed_iframe": False,
                    # Newer HA pads the panel by the safe area unless told otherwise, older HA never did;
                    # the panel insets itself so its sticky toolbar can cover the iOS status bar
                    "handle_safe_area": True,
                    "trust_external": False,
                    "js_url": f"/roommind/roommind-panel.js?v={panel_hash}",
                }
            },
        )
    except ValueError:
        _LOGGER.debug("RoomMind panel already registered")

    hass.data[DOMAIN][DATA_PANEL_REGISTERED] = True
    _LOGGER.info("RoomMind panel registered in sidebar")


def _card_url() -> str:
    """URL of the dashboard card, with the version query that busts browser caches."""
    return f"{CARD_URL}?v={VERSION}"


@callback
def _async_unregister_frontend(hass: HomeAssistant) -> None:
    """Take the sidebar panel and the dashboard card away again; the next setup adds them back.

    The static paths stay registered: aiohttp cannot remove a route, and registering it again is skipped.
    """
    if hass.data[DOMAIN].pop(DATA_PANEL_REGISTERED, False):
        async_remove_panel(hass, "roommind")
    if hass.data[DOMAIN].pop(DATA_CARD_REGISTERED, False):
        remove_extra_js_url(hass, _card_url())
