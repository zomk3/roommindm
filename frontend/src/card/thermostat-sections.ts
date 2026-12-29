/**
 * The thermostat card's sections below the dial: everything RoomMind knows about one room.
 * Plain render functions, no elements of their own. Configuration (devices, sensors,
 * schedules, analytics) stays in the panel.
 */
import { html, css, svg, nothing } from "lit";
import type { HomeAssistant, RoomConfig } from "../types";
import { localize, type TranslationKey } from "../utils/localize";
import { hintText, mpcStatus, type RoomHint } from "../utils/room-state";
import { formatHours, formatNumber, formatPercent } from "../utils/format";
import {
  MAX_TARGET_TEMP_C,
  MIN_TARGET_TEMP_C,
  formatTempLocale,
  tempUnit,
  toCelsius,
  toDisplay,
  usesFahrenheit,
} from "../utils/temperature";
import { stepOnGrid } from "../utils/number-entry";
import { buildSparkline } from "../utils/sparkline";
import { displayTimeZone, formatTimeOfDay } from "../utils/time-format";
import { OVERRIDE_DURATIONS_H, OVERRIDE_PERMANENT_H, type RoomTemps } from "../utils/override";
import type { RoomsFeed } from "./rooms-feed";

/** How long a new target or preset holds: the next schedule change, or hours (0 = permanent). */
export type Duration = "next" | number;

type Run = (action: () => Promise<unknown>) => void;

export function renderDurations(selected: Duration, l: string, pick: (d: Duration) => void) {
  const options: [Duration, string][] = [
    ["next", localize("roomcard.thermostat.next_change", l)],
    ...OVERRIDE_DURATIONS_H.map((h): [Duration, string] => [h, formatHours(h, l)]),
    [OVERRIDE_PERMANENT_H, localize("roomcard.thermostat.permanent", l)],
  ];
  return html`<div
    class="duration"
    role="group"
    aria-label=${localize("detail.override.duration", l)}
  >
    ${options.map(
      ([value, label]) =>
        html`<button
          class="chip ${selected === value ? "active" : ""}"
          data-hours=${value}
          aria-pressed=${selected === value}
          @click=${() => pick(value)}
        >
          ${label}
        </button>`,
    )}
  </div>`;
}

export function renderHints(hints: RoomHint[], l: string) {
  if (!hints.length) return nothing;
  return html`<ul class="hints">
    ${hints.map(
      (h) =>
        html`<li class=${h.severity}>
          <ha-icon icon=${h.icon} aria-hidden="true"></ha-icon><span>${hintText(h, l)}</span>
        </li>`,
    )}
  </ul>`;
}

/** Readings and model state as small icon + value pairs; only what the room has. */
export function renderInfo(hass: HomeAssistant, room: RoomConfig, feed: RoomsFeed) {
  const live = room.live!;
  const l = hass.language;
  const temp = (c: number) => `${formatTempLocale(c, hass)} ${tempUnit(hass)}`;
  const items: [string, string][] = [];
  const add = (icon: string, text: string) => items.push([icon, text]);
  if (live.heating_power > 0) {
    add(
      "mdi:gauge",
      `${localize("roomcard.thermostat.power", l)} ${formatPercent(live.heating_power, { language: l })}`,
    );
  }
  if (live.device_setpoint != null) {
    add(
      "mdi:thermostat",
      localize("detail.hero.device_setpoint", l, { value: temp(live.device_setpoint) }),
    );
  }
  const mpc = mpcStatus(room, feed.control_mode ?? "mpc");
  if (mpc === "active") add("mdi:brain", localize("card.mpc_active", l));
  if (live.confidence != null) {
    add(
      "mdi:chart-bell-curve",
      `${localize("roomcard.thermostat.confidence", l)} ${formatPercent(live.confidence * 100, { language: l })}`,
    );
  }
  if (live.co2 != null) add("mdi:molecule-co2", `${formatNumber(live.co2, { language: l })} ppm`);
  if (live.voc != null) add("mdi:air-filter", `VOC ${formatNumber(live.voc, { language: l })}`);
  if (live.mold_surface_temp != null) {
    add("mdi:wall", localize("room.mold_surface_temp", l, { value: temp(live.mold_surface_temp) }));
  }
  if (feed.outdoor_temp != null) {
    add(
      "mdi:tree-outline",
      `${localize("roomcard.thermostat.outdoor", l)} ${temp(feed.outdoor_temp)}`,
    );
  }
  if (!items.length) return nothing;
  return html`<div class="readings">
    ${items.map(
      ([icon, text]) =>
        html`<span><ha-icon icon=${icon} aria-hidden="true"></ha-icon>${text}</span>`,
    )}
  </div>`;
}

export function renderHistory(hass: HomeAssistant, room: RoomConfig) {
  const points = room.live?.recent_temps;
  const paths = buildSparkline(points, { width: 300, height: 60 });
  if (!paths) return nothing;
  const temps = points!.map((p) => p[1]).filter((t): t is number => t != null);
  const range = localize("card.range_recent", hass.language, {
    min: formatTempLocale(Math.min(...temps), hass),
    max: `${formatTempLocale(Math.max(...temps), hass)} ${tempUnit(hass)}`,
  });
  return html`<figure class="history">
    <svg viewBox="0 0 300 60" preserveAspectRatio="none" aria-hidden="true">
      ${svg`<path class="area" d=${paths.area} />
      <path class="target-line" d=${paths.target} />
      <path class="line" d=${paths.line} />`}
    </svg>
    <figcaption>${range}</figcaption>
  </figure>`;
}

/** Comfort and eco targets; the cooling column only where the room's mode cools. */
export function renderTemps(
  hass: HomeAssistant,
  room: RoomConfig,
  temps: RoomTemps,
  edit: (key: keyof RoomTemps, celsius: number) => void,
) {
  const l = hass.language;
  const mode = room.climate_mode ?? "auto";
  const min = Math.ceil(toDisplay(MIN_TARGET_TEMP_C, hass));
  const max = Math.floor(toDisplay(MAX_TARGET_TEMP_C, hass));
  const step = usesFahrenheit(hass) ? 1 : 0.5;
  const stepper = (key: keyof RoomTemps, preset: TranslationKey, side: TranslationKey) => {
    const name = `${localize(preset, l)} ${localize(side, l)}`;
    const shown = toDisplay(temps[key], hass);
    const move = (dir: 1 | -1) =>
      edit(key, toCelsius(stepOnGrid(shown, step, dir, min, max), hass));
    return html`<div class="stepper ${key.endsWith("Cool") ? "cool" : "heat"}" data-key=${key}>
      <button aria-label=${localize("roomcard.lower", l, { name })} @click=${() => move(-1)}>
        <ha-icon icon="mdi:minus"></ha-icon>
      </button>
      <span>${formatTempLocale(temps[key], hass)} ${tempUnit(hass)}</span>
      <button
        class="up"
        aria-label=${localize("roomcard.raise", l, { name })}
        @click=${() => move(1)}
      >
        <ha-icon icon="mdi:plus"></ha-icon>
      </button>
    </div>`;
  };
  const row = (preset: TranslationKey, heat: keyof RoomTemps, cool: keyof RoomTemps) =>
    html`<div class="temp-row ${mode === "auto" ? "both" : ""}">
      <span>${localize(preset, l)}</span>
      ${mode !== "cool_only" ? stepper(heat, preset, "mode.heating") : nothing}
      ${mode !== "heat_only" ? stepper(cool, preset, "mode.cooling") : nothing}
    </div>`;
  return html`<details>
    <summary>${localize("roomcard.temperatures", l)}</summary>
    ${row("override.comfort", "comfortHeat", "comfortCool")}
    ${row("override.eco", "ecoHeat", "ecoCool")}
  </details>`;
}

export function renderCovers(hass: HomeAssistant, room: RoomConfig, run: Run) {
  const live = room.live!;
  if (!room.covers?.length) return nothing;
  const l = hass.language;
  const auto = `switch.roommind_${room.area_id}_cover_auto`;
  const autoState = hass.states[auto];
  const forced =
    live.cover_forced_reason === "night_close"
      ? "roomcard.thermostat.cover_night"
      : live.cover_forced_reason === "schedule_active"
        ? "roomcard.thermostat.cover_schedule"
        : null;
  const until = live.cover_override_until
    ? formatTimeOfDay(live.cover_override_until * 1000, {
        language: l,
        time_format: hass.locale?.time_format,
        time_zone: displayTimeZone(hass),
      })
    : null;
  return html`<div class="covers">
    <div class="row">
      <ha-icon icon="mdi:window-shutter" aria-hidden="true"></ha-icon>
      <span>
        ${
          live.blind_position != null
            ? localize("roomcard.thermostat.cover_position", l, {
                value: formatPercent(live.blind_position, { language: l }),
              })
            : localize("covers.auto_control", l)
        }
        ${forced ? ` · ${localize(forced, l)}` : nothing}
      </span>
      ${
        autoState
          ? html`<button
              class="chip ${autoState.state === "on" ? "active" : ""}"
              aria-pressed=${autoState.state === "on"}
              title=${localize("covers.auto_control", l)}
              @click=${() =>
                run(() =>
                  hass.callService("switch", autoState.state === "on" ? "turn_off" : "turn_on", {
                    entity_id: auto,
                  }),
                )}
            >
              <ha-icon icon="mdi:autorenew" aria-hidden="true"></ha-icon>
              <span class="sr-only">${localize("covers.auto_control", l)}</span>
            </button>`
          : nothing
      }
    </div>
    ${
      live.cover_auto_paused
        ? html`<div class="row">
            <span>
              ${
                until
                  ? `${localize("covers.auto_paused_until", l)} ${until}`
                  : localize("covers.auto_paused", l)
              }
            </span>
            <button
              class="chip resume"
              @click=${() =>
                run(() =>
                  hass.callWS({ type: "roommind/covers/clear_override", area_id: room.area_id }),
                )}
            >
              ${localize("covers.resume_auto", l)}
            </button>
          </div>`
        : nothing
    }
  </div>`;
}

/** Vacation and global climate control, through RoomMind's own switches. */
export function renderGlobal(hass: HomeAssistant, run: Run) {
  const l = hass.language;
  const switches: [string, string, TranslationKey][] = [
    ["switch.roommind_vacation", "mdi:airplane", "vacation.title"],
    [
      "switch.roommind_climate_control",
      "mdi:home-thermometer",
      "roomcard.thermostat.global_control",
    ],
  ];
  return html`<div class="global">
    ${switches
      .filter(([id]) => hass.states[id])
      .map(([id, icon, key]) => {
        const on = hass.states[id].state === "on";
        return html`<button
          class="chip ${on ? "active" : ""}"
          aria-pressed=${on}
          @click=${() =>
            run(() => hass.callService("switch", on ? "turn_off" : "turn_on", { entity_id: id }))}
        >
          <ha-icon icon=${icon} aria-hidden="true"></ha-icon>${localize(key, l)}
        </button>`;
      })}
  </div>`;
}

export const extraStyles = css`
  .duration,
  .global,
  .readings {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 6px;
    margin-top: 10px;
  }

  .chip {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    min-height: 32px;
    padding: 0 10px;
    border-radius: 16px;
    background: rgba(var(--rgb-primary-text-color, 127, 127, 127), 0.06);
    font-size: 12px;
  }

  .chip.active {
    color: var(--primary-color);
    background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.18);
  }

  .chip ha-icon,
  .readings ha-icon,
  .hints ha-icon,
  .reason ha-icon {
    --mdc-icon-size: 16px;
    flex: none;
  }

  .reason {
    display: flex;
    justify-content: center;
    align-items: center;
    gap: 6px;
    margin-top: 10px;
    text-align: center;
    font-size: 13px;
    color: var(--secondary-text-color);
  }

  .hints {
    list-style: none;
    margin: 10px 0 0;
    padding: 0;
    font-size: 13px;
  }

  .hints li {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 3px 0;
    color: var(--secondary-text-color);
  }

  .hints li.warn {
    color: var(--rs-warn-text);
  }

  .hints li.error {
    color: var(--rs-err-text);
  }

  .readings {
    font-size: 12px;
    color: var(--secondary-text-color);
  }

  .readings span {
    display: inline-flex;
    align-items: center;
    gap: 3px;
  }

  .history {
    margin: 12px 0 0;
  }

  .history svg {
    display: block;
    width: 100%;
    height: 60px;
  }

  .history .area {
    stroke: none;
    fill: var(--tone);
    opacity: 0.12;
  }

  .history .line,
  .history .target-line {
    fill: none;
    stroke: var(--tone);
    stroke-width: 1.5;
    vector-effect: non-scaling-stroke;
  }

  .history .target-line {
    stroke: var(--secondary-text-color);
    stroke-dasharray: 3 3;
  }

  figcaption {
    font-size: 11px;
    text-align: end;
    color: var(--secondary-text-color);
  }

  details,
  .covers {
    margin-top: 12px;
    padding-top: 8px;
    border-top: 1px solid var(--divider-color, rgba(127, 127, 127, 0.2));
    font-size: 13px;
  }

  summary {
    min-height: 32px;
    line-height: 32px;
    cursor: pointer;
    color: var(--secondary-text-color);
  }

  .temp-row,
  .covers .row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    min-height: 40px;
  }

  .temp-row.both > span {
    flex-basis: 100%;
  }

  .covers .row > span {
    flex: 1;
    min-width: 0;
  }

  .stepper {
    display: inline-flex;
    align-items: center;
    border-radius: 16px;
    background: rgba(var(--rgb-primary-text-color, 127, 127, 127), 0.06);
    font-variant-numeric: tabular-nums;
  }

  .stepper.heat > span {
    color: var(--rs-heat-text);
  }

  .stepper.cool > span {
    color: var(--rs-cool-text);
  }

  .stepper button {
    width: 32px;
    height: 32px;
    padding: 0;
    border-radius: 50%;
  }

  .stepper ha-icon {
    --mdc-icon-size: 16px;
  }
`;
