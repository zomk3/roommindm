<div align="center">

# RoomMind

**Room-by-room climate control for Home Assistant that learns how your home heats and cools.**

A fork of [snazzybean/roommind](https://github.com/snazzybean/roommind) with additions such as the thermostat card.

[![Home Assistant Marketplace](https://img.shields.io/badge/Marketplace-Custom%20repository-orange.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=zomk3&repository=roommindm&category=integration)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.5%2B-blue.svg)](https://www.home-assistant.io/)
[![GitHub Release](https://img.shields.io/github/v/release/zomk3/roommindm)](https://github.com/zomk3/roommindm/releases/latest)
[![Tests](https://github.com/zomk3/roommindm/actions/workflows/ci.yml/badge.svg)](https://github.com/zomk3/roommindm/actions/workflows/ci.yml)
![Coverage](https://raw.githubusercontent.com/zomk3/roommindm/python-coverage-comment-action-data/badge.svg)
[![License](https://img.shields.io/github/license/zomk3/roommindm)](https://github.com/zomk3/roommindm/blob/main/LICENSE)
[![Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20RoomMind-ff5e5b?logo=ko-fi&logoColor=white)](https://ko-fi.com/Y8Y31VP2VK)

<img src="docs/images/roommind-2.0-preview.gif" alt="RoomMind panel: room overview, room page, schedule editor and analytics" width="900">

</div>

RoomMind turns the thermostats, radiator valves and air conditioners you already have into one controller per room. It learns how quickly each room warms up, cools down and reacts to the sun, then plans ahead: the room is warm when the schedule says so and heating stops before it overshoots. You set it up in its own panel in Home Assistant, without YAML, and everything runs locally.

- 🎯 **Warm on time.** Heats ahead of the next schedule block and stops early enough for the radiators' residual heat.
- 🔌 **Works with your devices.** Any `climate` entity: radiator valves, ACs, heat pumps, underfloor heating, also mixed in one room.
- 🧭 **Set up in minutes.** Rooms, schedules and settings in one panel, plus two cards for any dashboard.
- 📊 **Shows its work.** How well each room held its target, how long it heated and what the model has learned.

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/dashboard.png" alt="Room overview with live state, curve of the last hours and quick override per room"></td>
    <td width="50%"><img src="docs/images/room.png" alt="Room page with target, override, schedule, devices and sensors"></td>
  </tr>
  <tr>
    <td align="center"><b>Rooms</b><br>Every room at a glance, with a quick override</td>
    <td align="center"><b>Room page</b><br>Target, schedule, devices and sensors in one place</td>
  </tr>
  <tr>
    <td><img src="docs/images/schedule.png" alt="Schedule editor with a week grid"></td>
    <td><img src="docs/images/analytics.png" alt="Analytics chart with temperature, target, outdoor temperature, humidity and electricity price"></td>
  </tr>
  <tr>
    <td align="center"><b>Schedule editor</b><br>Draw blocks on a week grid</td>
    <td align="center"><b>Analytics</b><br>History, time on target, daily rhythm, learned model</td>
  </tr>
</table>

<p align="center"><img src="docs/images/mobile.png" alt="RoomMind on a phone: room overview and room page" width="520"></p>

## Features

<table>
  <tr>
    <td>🧠 <b>Control</b></td>
    <td>Self-learning model per room with predictive control · pre-heating and pre-cooling before a schedule block · learned residual heat of the radiators · proportional setpoints or direct valve control for TRVs · solar gain from sun position and weather</td>
  </tr>
  <tr>
    <td>📅 <b>Schedules &amp; targets</b></td>
    <td>Schedule editor on a week grid · several schedules per room with a switch · comfort and eco, separate heating and cooling targets · temporary override · presence, empty room and vacation · optional: take over a temperature set on the TRV dial or AC remote</td>
  </tr>
  <tr>
    <td>🔥 <b>Devices</b></td>
    <td>TRVs, ACs, heat pumps, underfloor heating · one furnace or central air conditioner for several rooms, with or without dampers · heat source selection between radiators and AC · shared boiler or outdoor unit switched by room demand, with compressor protection for multi-split units · idle as off, fan only or setback · proportional or direct setpoint per device</td>
  </tr>
  <tr>
    <td>🏠 <b>Around the room</b></td>
    <td>Pause while a window is open or a stove or fireplace burns · cover shading, night close and cover schedules · mold risk with notifications and prevention · humidity limits with ventilation, dehumidifier, humidifier and AC dry · CO₂/VOC with ventilation control · electricity price shifts the target · valve protection · hints for low batteries, devices that do not respond and rooms that heat but stay cold</td>
  </tr>
  <tr>
    <td>📊 <b>Insight</b></td>
    <td>Analytics page · <a href="#dashboard-card">room card and thermostat card</a> · <a href="#room-climate-entity">room climate entity</a> for automations, thermostat cards and voice assistants · English, German, French, Italian, Spanish and Polish</td>
  </tr>
</table>

Every feature in detail: [docs/features.md](docs/features.md). Device types, setpoint modes and the `Priority` slider: [Control and Device Guide](docs/control-and-devices.md).

## Installation

[![Open your Home Assistant instance and open RoomMind in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=zomk3&repository=roommindm&category=integration)

1. Open the **Marketplace** in Home Assistant (formerly HACS), add `https://github.com/zomk3/roommindm` as a custom repository (type **Integration**) and install **RoomMind** from it. The button above does both. The entry the Marketplace lists by default is the original project, without the additions of this fork
2. Restart Home Assistant
3. Go to **Settings → Devices & Services → Add Integration → RoomMind**

<details>
<summary>Manual installation</summary>

1. Copy `custom_components/roommind/` to your `config/custom_components/` directory
2. Restart Home Assistant
3. Go to **Settings → Devices & Services → Add Integration → RoomMind**

</details>

## Getting Started

RoomMind appears as a panel in the sidebar (for administrators) and shows every Home Assistant area as a room.

1. **Open a room** from the overview
2. **Add a device**: at least one thermostat, radiator valve or AC (`climate.*`)
3. **Add a temperature sensor** (recommended): RoomMind then decides itself when to heat, see [Full Control vs. Managed Mode](#full-control-vs-managed-mode)
4. **Add a schedule**: create one right in RoomMind or pick an existing schedule helper
5. **Set comfort and eco**: comfort while the schedule is on, eco while it is off

RoomMind starts controlling right away.

**The first hours.** Until the model knows the room, RoomMind uses plain on/off control and learns in the background. It needs about three hours without and one hour with heating (or cooling) and switches to predictive control by itself once its forecasts are reliable, usually on the first day. Rooms that rarely heat take longer. The model card on the analytics page shows how far it is.

> [!TIP]
> **Plug-in heaters and other devices without a thermostat entity:** create a [Generic Thermostat](https://www.home-assistant.io/integrations/generic_thermostat/) for the switch and add that `climate` entity to the room.

## Dashboard Card

RoomMind ships two cards for any dashboard: Edit dashboard → Add card → **RoomMind room** or **RoomMind thermostat**. They come with the integration, no resource needs to be added. After installing or updating RoomMind, reload the browser tab (or restart the companion app) once so the cards are found.

Both cards work for every user. Devices, sensors, schedules and analytics are set up in the panel, which is for Home Assistant administrators only; administrators tap the room name on a card to open the room there.

<img src="docs/images/thermostat-dashboard.png" alt="A climate dashboard with one RoomMind card per room, thermostat cards and a room card" width="900">

### Room card

It shows the room's temperature, target, humidity and what RoomMind is doing, plus:

- **Quick choice**: Schedule, Comfort or Eco, with the time left. Comfort and Eco end at the next schedule change; without a schedule they follow the room's override duration (see Room climate entity). Tap Schedule to end it.
- **Mode**: Auto, Heat only or Cool only, same as in the panel
- **Climate control switch**: turns RoomMind's control of the room on or off, same as the switch in the panel
- **Comfort and eco temperatures**: change the room's comfort and eco targets

Each part can be hidden in the card editor, e.g. a card for the family that only offers the override. **Compact layout** makes the card smaller: icon-only buttons side by side and a smaller status block; with every part hidden it is a plain status card. Hiding only changes what the card shows: the room climate entity still offers the same controls. The RoomMind panel and every other setting are for Home Assistant administrators only; other users can use the card but cannot open the panel. Administrators tap the room name to open the room in the panel. Outdoor areas show their readings only.

<details>
<summary>YAML</summary>

```yaml
type: custom:roommind-room-card
area: living_room           # area ID of the room
compact: false
hide_override: false
hide_mode: false
hide_climate_control: false
hide_temperatures: false
```

</details>

### Thermostat card

One room as a round dial, in the style of the [Better Thermostat UI card](https://github.com/KartoffelToby/better-thermostat-ui-card). It shows the target, what RoomMind is doing, the room temperature and humidity, and warnings such as an open window.

<p align="center">
  <img src="docs/images/thermostat-card.png" alt="Thermostat card with target dial, room temperature, humidity, reason for the target and quick choices" width="360">
</p>

- **Target:** drag the handle or use − / +. Automatic mode has one handle for heating and one for cooling.
- **Compact:** `compact: true` shows only the dial with − / +.

Every other section is switched on in the card editor under **Content**. A card added from the picker starts with humidity, quick choices and modes.

| Option | Shows |
|---|---|
| `show_humidity` | Room humidity inside the dial |
| `show_presets` | Schedule, Comfort, Eco and Custom (holds the target the dial shows) |
| `show_modes` | Auto, Heat only, Cool only and Off |
| `show_duration` | How long a change holds: until the next schedule change, 1, 2 or 4 hours, or permanently |
| `show_hints` | All status hints for the room |
| `show_info` | Heating power, device setpoint, model confidence, CO₂, VOC, wall and outdoor temperature |
| `show_history` | Room temperature and target of the last 6 hours |
| `show_temperatures` | Change the comfort and eco temperatures |
| `show_covers` | Cover position and automation, resume after a manual move |
| `show_global` | Vacation mode and global climate control. These act on **all** rooms |

Outside compact mode the card also says why the room has its target and until when. **Off** switches the room's devices off as long as the room climate entity keeps its ID `climate.roommind_{area_id}`; with a renamed entity it only stops RoomMind controlling the room.

<details>
<summary>YAML</summary>

```yaml
type: custom:roommind-thermostat-card
area: living_room           # area ID of the room
name: Living room           # optional
compact: false
show_humidity: true
show_presets: true
show_modes: true
show_duration: false
show_hints: false
show_info: false
show_history: false
show_temperatures: false
show_covers: false
show_global: false
```

</details>

## How It Works

### Target Temperature Priority

```
Manual Override > Vacation > Presence Away > Schedule Block > Comfort / Eco  (+Mold Delta)
```

"Eco when the room is empty" lowers the schedule result to eco while the room is empty; override, vacation and presence away still take priority. The electricity price can move the schedule target by up to 2 °C, never an override, vacation or absence.

### Full Control vs. Managed Mode

An external temperature sensor is where RoomMind really starts to shine. It is the single most useful addition for any room: it unlocks the thermal model, predictive control and proportional device control.

| | Full Control | Managed Mode |
|---|---|---|
| **When** | External temperature sensor assigned | No external sensor |
| **How** | RoomMind decides heating/cooling/idle | Device self-regulates |
| **Setpoints** | Proportional boost (e.g. 28°C to force heating at 80% power) | Exact target sent to device |
| **Thermal model** | Learns how the room behaves and plans ahead | No learning, no optimization |

In **Full Control**, RoomMind calculates device setpoints from the planned heating power. Instead of sending 22°C to a TRV or AC, it might send 28°C to make the device heat at full capacity. This solves common issues where devices with inaccurate internal sensors or built-in deadbands refuse to turn on. Each room shows its current mode ("Full Control" or "Managed") on the room page.

### Predictive Control

An Extended Kalman Filter watches the room temperature and learns each room's heat loss, heating and cooling power and response to sun and occupancy. Once its forecasts are good enough (prediction accuracy better than 0.5 °C), the optimizer plans the next hours and calculates how much power the room needs. Until then RoomMind uses on/off control with hysteresis (see [The first hours](#getting-started)).

`Settings → Control → Control Mode` decides whether predictive control is used at all. **Predictive (MPC)** is the default. **Simple** keeps every room on on/off control with hysteresis; the model still learns in the background and feeds the analytics prediction, but it never makes heating or cooling decisions. Automatic blinds then shade from a simpler solar estimate instead of the forecast.

### Update Cycle

RoomMind works on Home Assistant's own entities and polls them every **30 seconds**. Each cycle reads the sensors and device states, resolves the targets and sends the commands for all rooms. It also checks the electricity price and the weather forecast if you configured them. A change you save in the panel, on the dashboard card or through the room climate entity starts a cycle at once. A cooling monitor you opted in to does the same when it changes.

- **Stale sensors:** RoomMind keeps using a room's last temperature for up to 5 minutes. After that the room goes idle until the sensor reports again.
- **History:** a room's history (temperature, target, mode, prediction) is written about every 3 minutes and kept under `.storage/roommind_history`.
- **Thermal model:** learned values are saved about every 15 minutes, so a restart can lose up to 15 minutes of learning.

## Entities

| Entity | Description |
|--------|-------------|
| `climate.roommind_{area_id}` | The room as one thermostat, see [Room climate entity](#room-climate-entity) |
| `switch.roommind_vacation` | Global vacation mode toggle |
| `switch.roommind_climate_control` | Global climate control toggle, the same as `Settings → General`. Off stops RoomMind controlling all rooms and leaves the devices as they are, e.g. for a summer/winter automation |
| `switch.roommind_{area_id}_cover_auto` | Per-room automatic cover control toggle |
| `binary_sensor.roommind_{area_id}_cover_paused` | On when manual cover override is detected |
| `binary_sensor.roommind_{area_id}_air_quality` | On while the room's CO₂ or VOC is past its threshold (rooms with an air quality sensor); attributes `co2`, `voc`, `reason`, `ventilation_active` |

The per-room switches `switch.roommind_{area_id}_cover_auto` and `switch.roommind_{area_id}_climate_control` are configuration entities: Home Assistant leaves them out of auto-generated dashboards. Automations and scripts use them as before.

### Room climate entity

`climate.roommind_{area_id}` shows and controls a room the way a thermostat card, an automation or a voice assistant expects. Changing its temperature sets an override for the room's override duration, by default until the next schedule change, like a thermostat's temporary hold.

<details>
<summary>What each climate feature does in RoomMind</summary>

| Climate feature | In RoomMind |
|---|---|
| Target temperature (range in Auto mode) | The targets currently in force. Changing it sets an override that holds for the room's override duration (see below). Sending the value already in force changes nothing. A single temperature in Auto mode (e.g. from a voice assistant) sets the heating side and keeps the cooling side at least at comfort cooling. |
| Presets Comfort / Eco | Comfort or eco override, also for the room's override duration |
| Preset Manual | Shown while a custom temperature is held (set here, in the panel or on the old override entity); picking it holds the targets in force for the room's override duration |
| Preset Schedule (`none`) | Ends the override and returns to the schedule |
| HVAC mode `heat` / `cool` / `heat_cool` | Climate mode Heat only / Cool only / Auto, and turns control on. `climate.turn_on` turns control on and keeps the climate mode. In Heat only, an AC in a room with thermostats stays off unless Smart source selection is on. |
| HVAC mode `off` | Switches the room's devices off and stops controlling them |
| `hvac_action` | What RoomMind is doing: `heating`, `cooling`, `idle` or `off` |
| Current temperature and humidity | The room's readings |

Attributes: `override_until`, `window_open`, `presence_away`, `occupancy_vacant`, `vacation`, `external_heat`. An open window shows as `idle` with `window_open: true`, a burning stove or fireplace as `idle` with `external_heat: true`.

How long a target or preset set here holds is chosen per room on the room page under Schedule → Manual changes:

- **Until the next schedule change** (default): like a thermostat's temporary hold. Without a schedule it holds until you pick the preset `none`; if the schedule helper cannot be read at that moment (unavailable, deleted), it holds for 6 hours.
- **For a fixed time**: 5 to 1440 minutes.
- **Until changed back**: until you pick the preset `none` or end the override on the room page.

The same duration applies to a temperature taken over from the device and to an AC switched off on the device (Take over changes made on the device). While a room is held off that way, the entity shows the preset `manual` without a target; the preset `none` or a `climate.turn_on` call ends the off. The quick choices on the room page and the dashboard card use it too: they end at the next schedule change, and without a schedule follow this duration. The 1, 2 and 4 hour buttons in the panel are fixed ends.

Each room is a device (Settings → Devices & services → RoomMind) that holds the room's entities; vacation mode and global climate control sit on a device named RoomMind. The room's device is placed in the room's area once when it is created, so its entities show up on area cards and Assist finds them by the area ("set the temperature in the living room to 22"). An area you change or remove later is kept. The device is named after the room's display name, else its area, and follows a rename; a name you give the device yourself takes precedence. The room climate entity carries the device's name, the others add theirs, e.g. "Living room Automatic covers". For voice control, hide the room's own thermostats and ACs from Assist (Settings → Voice assistants → Expose), otherwise Assist finds several climate entities in the room and cannot pick one.

Like every override, one set here also lifts the outdoor temperature limits for heating and cooling while it lasts.

A wall display or a thermostat RoomMind does not control can be linked with an automation: its setpoint → `climate.set_temperature` on the room entity, and the room entity's target → the display, so the display always shows what applies.

#### Action `roommind.set_override`

Sets an override on `climate.roommind_{area_id}` with an end the automation chooses:

| Field | Meaning |
|---|---|
| `preset` | `comfort` or `eco`: the room's comfort or eco targets |
| `temperature`, `target_temp_low`, `target_temp_high` | Targets like `climate.set_temperature` (in the HA unit system). Not together with `preset`. |
| `duration` | Ends after this time, e.g. `"01:30:00"` or `{minutes: 90}` |
| `until` | Ends at this date and time |
| `until_next_change` | `true`: ends at the active schedule's next change. Without a schedule it holds until changed; a schedule that cannot be read ends it after 6 hours. |

Only one of `duration`, `until` and `until_next_change`. Without any of them the override ends like one set on the entity (the room's override duration). Without `preset` and temperatures the targets in force are held, so a call with only an end extends or shortens a running override and keeps its preset.

```yaml
action: roommind.set_override
target:
  entity_id: climate.roommind_living_room
data:
  temperature: 22.5
  until_next_change: true
```

</details>

<details>
<summary>Deprecated entities</summary>

These per-room entities still work but will be removed in a future release. Rooms added since 2.0 get them disabled; rooms set up before keep them as they are. If automations or scripts reference them directly, Home Assistant shows a repair notice listing them; uses inside templates or dashboards are not detected, but every service call to an old entity logs a warning once.

| Old entity | Use instead |
|---|---|
| `sensor.roommind_{area_id}_target_temp` | Target temperature of `climate.roommind_{area_id}` |
| `sensor.roommind_{area_id}_mode` | `hvac_action` of `climate.roommind_{area_id}` |
| `climate.roommind_{area_id}_override` | `climate.set_temperature` or a preset on `climate.roommind_{area_id}`. Unlike the old entity, an override there ends at the next schedule change. |

`switch.roommind_{area_id}_climate_control` is not deprecated and stays. Its off only stops RoomMind controlling the room and leaves the devices as they are; `climate.turn_off` on the room entity switches them off.

</details>

## Troubleshooting

<details>
<summary><b>The room still uses on/off control after a few days</b></summary>

The model needs about three hours of data without and one hour with heating or cooling, and forecasts better than 0.5 °C. Rooms that rarely heat or that are disturbed often (open windows, heaters RoomMind does not control) take longer. The model card on the analytics page shows what is still missing.

</details>

<details>
<summary><b>The room does not heat or cool when expected</b></summary>

Check the outdoor limits in Settings → Control. Default: no cooling below 16 °C, no heating above 22 °C outside. An active manual override ignores these limits.

</details>

<details>
<summary><b>The old override entity switched on without a temperature</b></summary>

Turning `climate.roommind_{area_id}_override` on creates an override from the targets currently in force. Because an override ignores the outdoor limits, RoomMind waits 3 seconds for the follow-up temperature before acting on it; a repeated `turn_on` within that time does not shorten the wait. Reloading the integration within those 3 seconds drops the wait, and the seeded targets are then used right away, as for a plain `turn_on` without a follow-up temperature.

</details>

<details>
<summary><b>The model seems wrong after changes to the room</b></summary>

If you changed insulation or radiators or moved sensors, use "Re-learn faster" in Settings → Learning, or reset the model in Settings → Reset model.

</details>

<details>
<summary><b>The panel does not update after an update</b></summary>

Restart Home Assistant after the update, then reload the browser tab. If it still shows the old version (before 2.0.1, or files copied in by hand without a new version number), hard-refresh: **Cmd+Shift+R** (Mac) or **Ctrl+Shift+R** (Windows/Linux).

</details>

## Known Limitations

- **One instance:** RoomMind runs as a single integration entry for the whole home.
- **Rooms are areas:** every room belongs to a Home Assistant area. A room whose area is deleted rests (no control, no entities) until the area is back or you delete the room.
- **Home Assistant entities only:** RoomMind controls devices through their `climate`, `number`, `switch`, `fan`, `humidifier` and `cover` entities. It does not talk to devices directly, so a device works as well as its Home Assistant integration. A device without state feedback, such as an infrared AC, cannot confirm what it did.
- **Learning takes time:** predictive control starts once the model forecasts better than 0.5 °C, usually after a few days. Until then rooms use on/off control.
- **Without an external temperature sensor** a room runs in Managed Mode: the device regulates itself, and RoomMind neither learns nor optimizes for that room.
- **Configuration needs an admin:** other users can only change temperatures and the climate mode, from the dashboard card or the room climate entity.
- **Reaction time:** RoomMind acts at the next cycle, so a change outside the panel takes up to 30 seconds to reach the devices.

## Requirements

- **Home Assistant** 2026.5 or newer
- At least one Home Assistant area with a `climate.*` entity
- Optional: temperature, humidity, window, occupancy and CO₂/VOC sensors, weather entity, electricity price sensor, person entities, outdoor humidity and window sensor (airing hint), dehumidifier with tank-full sensor

No cloud services, no account: everything runs locally.

## Removing RoomMind

1. Settings → Devices & services → RoomMind → ⋮ → **Delete**.
   - RoomMind stops controlling, hands every valve it held back to its thermostat and removes the sidebar panel and the dashboard card resource.
   - Thermostats and ACs keep the last setpoint RoomMind sent; set them as you want them afterwards.
2. Remove RoomMind dashboard cards from your dashboards; they show an error once the card is gone.
3. Uninstall RoomMind where you installed it: in HACS, or in the Marketplace from Home Assistant 2026.11 on. If you copied it in by hand, delete `custom_components/roommind`. Then restart Home Assistant.
4. Optional: settings, schedules and learned models stay in `.storage/roommind`, history in `.storage/roommind_history`, so a reinstall picks them up again. Delete both with Home Assistant stopped to start from scratch.

## Feedback & Contributing

- 🐛 **Bug reports, ideas and questions**: [Open an issue](https://github.com/zomk3/roommindm/issues)

If RoomMind keeps your home comfortable, you can support its development:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/Y8Y31VP2VK)
