"""Tests for the repair flows."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.roommind.repairs import (
    RestartRequiredFixFlow,
    async_create_fix_flow,
)


@pytest.mark.asyncio
async def test_create_fix_flow_returns_instance():
    """Factory returns a RestartRequiredFixFlow."""
    hass = MagicMock()
    flow = await async_create_fix_flow(hass, "restart_required", None)
    assert isinstance(flow, RestartRequiredFixFlow)


@pytest.mark.asyncio
async def test_init_step_delegates_to_confirm():
    """async_step_init delegates to async_step_confirm_restart."""
    flow = RestartRequiredFixFlow()
    flow.hass = MagicMock()
    # Patch the confirm step to track the call
    flow.async_step_confirm_restart = AsyncMock(return_value={"type": "form"})

    result = await flow.async_step_init()
    flow.async_step_confirm_restart.assert_called_once()
    assert result == {"type": "form"}


@pytest.mark.asyncio
async def test_confirm_restart_shows_form_without_input():
    """Without user_input, shows a confirmation form."""
    flow = RestartRequiredFixFlow()
    flow.hass = MagicMock()
    flow.async_show_form = MagicMock(return_value={"type": "form", "step_id": "confirm_restart"})

    await flow.async_step_confirm_restart(user_input=None)
    flow.async_show_form.assert_called_once()
    call_kwargs = flow.async_show_form.call_args
    assert call_kwargs[1]["step_id"] == "confirm_restart"


@pytest.mark.asyncio
async def test_confirm_restart_triggers_restart():
    """With user_input, triggers HA restart and creates entry."""
    flow = RestartRequiredFixFlow()
    flow.hass = MagicMock()
    flow.hass.services.async_call = AsyncMock()
    flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})

    result = await flow.async_step_confirm_restart(user_input={})

    flow.hass.services.async_call.assert_called_once_with("homeassistant", "restart")
    flow.async_create_entry.assert_called_once_with(title="", data={})
    assert result == {"type": "create_entry"}


def _presence_run(settings, rooms):
    from unittest.mock import patch

    from custom_components.roommind.repairs import async_check_presence_persons

    store = MagicMock()
    store.get_settings.return_value = settings
    store.get_rooms.return_value = rooms
    hass = MagicMock()
    hass.data = {"roommind": {"store": store}}
    with (
        patch("homeassistant.helpers.issue_registry.async_create_issue") as create,
        patch("homeassistant.helpers.issue_registry.async_delete_issue") as delete,
    ):
        async_check_presence_persons(hass)
    return create, delete


def test_presence_issue_created_for_foreign_persons():
    create, delete = _presence_run(
        {"presence_persons": ["person.a"]},
        {"kitchen": {"presence_persons": ["person.a", "person.b"]}, "bath": {}},
    )
    delete.assert_not_called()
    assert create.call_args[0][2] == "presence_persons_not_global"
    assert create.call_args.kwargs["translation_placeholders"] == {"rooms": "- kitchen: person.b"}


def test_presence_issue_cleared_when_all_global():
    create, delete = _presence_run({"presence_persons": ["person.a"]}, {"kitchen": {"presence_persons": ["person.a"]}})
    create.assert_not_called()
    assert delete.call_args[0][2] == "presence_persons_not_global"
