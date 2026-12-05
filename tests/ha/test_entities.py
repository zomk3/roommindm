"""Snapshots of every RoomMind entity: registry entry and state, one platform at a time.

The snapshots hold names, classes, categories, icons and devices. A change there, wanted or
not, shows up as a snapshot diff (update with ``pytest tests/ha --snapshot-update``).
"""

from __future__ import annotations

import pytest
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from pytest_homeassistant.typing import WebSocketGenerator
from syrupy.assertion import SnapshotAssertion

from .conftest import room_config

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default", "room_area", "room_states")


@pytest.fixture
def platforms(request: pytest.FixtureRequest) -> list[str]:
    return [request.param]


@pytest.mark.parametrize(
    "platforms",
    [Platform.BINARY_SENSOR, Platform.CLIMATE, Platform.SENSOR, Platform.SWITCH],
    indirect=True,
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(room_config())
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()

    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)
