"""Electricity price signal and its history."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant

from ..managers.price_manager import PriceManager
from ..store import find_store
from ..utils.history_store import HistoryStore
from ..utils.price_utils import PriceSignal

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


class PricesMixin:
    """Electricity price signal and its history. Part of RoomMindCoordinator."""

    _price_manager: PriceManager
    hass: HomeAssistant
    history_store: HistoryStore | None

    @property
    def price_signal(self) -> PriceSignal | None:
        """The electricity price signal of the current cycle, None without a price source."""
        return self._price_manager.signal

    def price_status(self) -> dict | None:
        return self._price_manager.status()

    def _price_level_for(self, room: dict) -> str | None:
        """Price level the heat source orchestration may follow (opt-in per room)."""
        signal = self._price_manager.signal
        if signal is None or not room.get("heat_source_price_aware", False):
            return None
        return signal.current_level

    async def _async_load_price_history(self) -> list[tuple[float, float]]:
        """Prices recorded with the history, so ranking without a forecast survives a restart."""
        if self.history_store is None:
            return []
        store = find_store(self.hass)
        area_ids = list(store.get_rooms()) if store else []
        for area_id in area_ids:
            rows = await self.hass.async_add_executor_job(self.history_store.read_detail, area_id)
            rows += await self.hass.async_add_executor_job(self.history_store.read_history, area_id)
            prices = []
            for row in rows:
                try:
                    prices.append((float(row["timestamp"]), float(row["price"])))
                except (KeyError, TypeError, ValueError):
                    continue
            if prices:
                return prices
        return []
