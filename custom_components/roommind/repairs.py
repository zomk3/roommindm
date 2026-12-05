"""Repair flows for the RoomMind integration."""

from __future__ import annotations

import voluptuous as vol
from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .store import find_store
from .utils.presence_utils import rooms_with_foreign_persons

PRESENCE_PERSONS_ISSUE = "presence_persons_not_global"


@callback
def async_check_presence_persons(hass: HomeAssistant) -> None:
    """Raise a repair issue while a room has presence persons outside the global list."""
    store = find_store(hass)
    if store is None:
        return
    found = rooms_with_foreign_persons(store.get_settings(), store.get_rooms())
    if not found:
        ir.async_delete_issue(hass, DOMAIN, PRESENCE_PERSONS_ISSUE)
        return
    lines = [f"- {area_id}: {', '.join(persons)}" for area_id, persons in sorted(found.items())]
    ir.async_create_issue(
        hass,
        DOMAIN,
        PRESENCE_PERSONS_ISSUE,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=PRESENCE_PERSONS_ISSUE,
        translation_placeholders={"rooms": "\n".join(lines)},
    )


class RestartRequiredFixFlow(RepairsFlow):
    """Handler for restart-required repair."""

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Ask the user to confirm a restart."""
        return await self.async_step_confirm_restart()

    async def async_step_confirm_restart(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Handle the confirm step."""
        if user_input is not None:
            await self.hass.services.async_call("homeassistant", "restart")
            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="confirm_restart",
            data_schema=vol.Schema({}),
        )


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str, data: dict[str, str] | None) -> RepairsFlow:
    """Create flow."""
    return RestartRequiredFixFlow()
