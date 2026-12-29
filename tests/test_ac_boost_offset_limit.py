"""The 35 °C heating limit also holds for the fork's temporary AC boost offset."""

from types import SimpleNamespace

import pytest

from custom_components.roommind.control.mpc_controller import MPCController


@pytest.mark.parametrize(("target", "offset", "sent"), [(21.0, 3.0, 24.0), (30.0, 8.0, 35.0)])
def test_boost_offset_stays_within_the_heating_limit(hass, target, offset, sent):
    hass.config.units.temperature_unit = "°C"
    controller = SimpleNamespace(
        hass=hass, has_external_sensor=True, _direct_offsets={}, _head_offset=lambda eid, intent: 0.0
    )
    setpoint = MPCController._ac_heating_setpoint_ha(controller, "climate.ac", target, target, offset)
    assert setpoint == sent
