/**
 * RoomMind thermostat card: a round dial in the style of the Better Thermostat card
 * (own implementation, no code taken from it). Lives in the dashboard card bundle.
 */
import { LitElement, html, css, svg, nothing, type PropertyValues } from "lit";
import { property, state } from "lit/decorators.js";
import type { ClimateMode, HomeAssistant, RoomConfig } from "../types";
import { localize, type TranslationKey } from "../utils/localize";
import { errorText, useBackendErrors } from "../utils/errors";
import { deviceAbilities, modeFits } from "../utils/device-utils";
import {
  hintText,
  roomHints,
  roomKind,
  roomStateInfo,
  targetReason,
  type RoomHint,
  type RoomKind,
} from "../utils/room-state";
import { toDisplayDelta } from "../utils/temperature";
import { displayTimeZone } from "../utils/time-format";
import { withRoomNames } from "../utils/shared-device";
import {
  extraStyles,
  renderCovers,
  renderDurations,
  renderGlobal,
  renderHints,
  renderHistory,
  renderInfo,
  renderTemps,
  type Duration,
} from "./thermostat-sections";
import { formatPercent } from "../utils/format";
import { srOnly, tokens } from "../styles/tokens";
import {
  MAX_TARGET_TEMP_C,
  MIN_TARGET_TEMP_C,
  formatTempLocale,
  tempUnit,
  toCelsius,
  toDisplay,
  usesFahrenheit,
} from "../utils/temperature";
import { formatEntry, stepOnGrid } from "../utils/number-entry";
import { serverNow } from "../utils/server-clock";
import {
  overrideSetMessage,
  quickMessage,
  quickOptions,
  quickValueOf,
  liveOverride,
  type QuickValue,
  type RoomTemps,
} from "../utils/override";
import {
  DIAL_CENTER,
  DIAL_RADIUS,
  DIAL_START,
  DIAL_SWEEP,
  angleToValue,
  arcPath,
  dialPoint,
  valueToAngle,
} from "../utils/dial";
import { RoomMindThermostatCardEditor } from "./thermostat-editor";
import { refreshRooms, setFeedHass, subscribeRooms, type RoomsFeed } from "./rooms-feed";

export interface ThermostatCardConfig {
  type: string;
  area?: string;
  name?: string;
  /** Dial, readings and +/- only; the show_ switches below have no effect. */
  compact?: boolean;
  /** Every section is opt-in; without any the card is the dial with +/-. */
  show_humidity?: boolean;
  show_presets?: boolean;
  show_modes?: boolean;
  show_hints?: boolean;
  show_duration?: boolean;
  show_info?: boolean;
  show_history?: boolean;
  show_temperatures?: boolean;
  show_covers?: boolean;
  /** Vacation and global climate control: off by default, they act on every room. */
  show_global?: boolean;
}

type Side = "heat" | "cool";

/** Targets in °C; a side the room's mode does not use is null. */
interface Band {
  heat: number | null;
  cool: number | null;
}

const SAVE_DELAY_MS = 800;

const MODES: { value: ClimateMode; icon: string; key: TranslationKey }[] = [
  { value: "auto", icon: "mdi:autorenew", key: "mode.auto" },
  { value: "heat_only", icon: "mdi:fire", key: "mode.heat_only" },
  { value: "cool_only", icon: "mdi:snowflake", key: "mode.cool_only" },
];

export class RoomMindThermostatCard extends LitElement {
  @property({ attribute: false }) public hass!: HomeAssistant;

  @state() private _config?: ThermostatCardConfig;
  @state() private _feed: RoomsFeed | null = null;
  @state() private _feedError = "";
  @state() private _duration: Duration = "next";
  @state() private _temps: RoomTemps | null = null;
  @state() private _draft: Band | null = null;
  @state() private _side: Side = "heat";
  @state() private _dragging: Side | null = null;
  @state() private _error = "";

  private _unsubscribe?: () => void;
  private _tempsTimer?: ReturnType<typeof setTimeout>;
  private _timer?: ReturnType<typeof setTimeout>;
  private _edit = 0;

  public static getConfigElement(): HTMLElement {
    return document.createElement(EDITOR_TAG);
  }

  public static getStubConfig(hass?: HomeAssistant): ThermostatCardConfig {
    const own = Object.values(hass?.entities ?? {}).find(
      (e) => e.platform === "roommind" && e.entity_id.startsWith("climate.") && e.area_id,
    );
    return {
      type: "custom:roommind-thermostat-card",
      area: own?.area_id ?? Object.keys(hass?.areas ?? {})[0] ?? "",
      show_humidity: true,
      show_presets: true,
      show_modes: true,
    };
  }

  public setConfig(config: ThermostatCardConfig): void {
    if (!config) throw new Error("Invalid configuration");
    if (config.area !== this._config?.area) {
      this._flush();
      this._draft = null;
      this._temps = null;
      this._duration = "next";
      this._error = "";
    }
    this._config = config;
  }

  public getCardSize(): number {
    return this._config?.compact ? 6 : 12;
  }

  public getGridOptions() {
    return { columns: 6, min_columns: 6 };
  }

  connectedCallback(): void {
    super.connectedCallback();
    if (this.hass) setFeedHass(this.hass);
    this._unsubscribe = subscribeRooms((feed, error) => {
      this._feed = feed;
      this._feedError = error;
    });
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this._unsubscribe?.();
    this._unsubscribe = undefined;
    this._dragging = null;
    this._flush();
  }

  protected willUpdate(changed: PropertyValues<this>): void {
    if (changed.has("hass") && this.hass) {
      setFeedHass(this.hass);
      useBackendErrors(this.hass);
    }
  }

  private get _lang(): string {
    return this.hass?.language ?? "en";
  }

  private get _room(): RoomConfig | undefined {
    const area = this._config?.area;
    return area ? this._feed?.rooms[area] : undefined;
  }

  /** The room's own climate entity, if it kept its default entity ID. */
  private get _entityId(): string | null {
    const id = `climate.roommind_${this._config?.area}`;
    return this.hass.states[id] ? id : null;
  }

  private _enabled(room: RoomConfig): boolean {
    return room.climate_control_enabled !== false;
  }

  /** What the room is held at: a pending edit, a running override, else the live targets. */
  private _band(room: RoomConfig): Band {
    if (this._draft) return this._draft;
    const live = room.live;
    const mode = room.climate_mode ?? "auto";
    const held = !!live?.override_active && !live.override_suppressed;
    // The climate entity's targets carry no temporary shifts (price, mold), so a new hold
    // does not freeze them into the untouched side.
    const id = this._entityId;
    const attrs = (id ? this.hass.states[id]?.attributes : undefined) as
      { temperature?: number; target_temp_low?: number; target_temp_high?: number } | undefined;
    const entity = (v: number | undefined) =>
      typeof v === "number" ? toCelsius(v, this.hass) : null;
    const heat = held
      ? live!.override_heat
      : (entity(attrs?.target_temp_low) ??
        (mode === "heat_only" ? entity(attrs?.temperature) : null) ??
        live?.heat_target ??
        null);
    const cool = held
      ? live!.override_cool
      : (entity(attrs?.target_temp_high) ??
        (mode === "cool_only" ? entity(attrs?.temperature) : null) ??
        live?.cool_target ??
        null);
    return { heat: mode === "cool_only" ? null : heat, cool: mode === "heat_only" ? null : cool };
  }

  private get _range() {
    return {
      min: Math.ceil(toDisplay(MIN_TARGET_TEMP_C, this.hass)),
      max: Math.floor(toDisplay(MAX_TARGET_TEMP_C, this.hass)),
      step: usesFahrenheit(this.hass) ? 1 : 0.5,
    };
  }

  /** The side the big number and the +/- buttons act on. */
  private _activeSide(band: Band): Side {
    if (band[this._side] != null) return this._side;
    return band.heat != null ? "heat" : "cool";
  }

  // ---- Rendering ----

  render() {
    if (!this._config || !this.hass) return nothing;
    const l = this._lang;
    const area = this._config.area;
    if (!area) return this._renderMessage(localize("roomcard.no_area", l));
    if (!this._feed) {
      return this._renderMessage(this._feedError || localize("roomcard.loading", l));
    }
    const room = this._room;
    const kind = room ? roomKind(room, 0) : "empty";
    const monitorOnly = kind === "outdoor" || kind === "sensor";
    if (!room || (!monitorOnly && !room.devices?.length)) {
      return this._renderMessage(localize("roomcard.unknown_room", l));
    }
    const live = room.live;
    if (!live) return this._renderMessage(localize("card.waiting", l));

    const st = roomStateInfo(room, this._feed.climate_control_active);
    const band: Band = monitorOnly ? { heat: null, cool: null } : this._band(room);
    const on = !monitorOnly && this._enabled(room) && this._feed.climate_control_active;
    const tone = on && (st.tone === "heat" || st.tone === "cool") ? st.tone : on ? "idle" : "off";

    return html`
      <ha-card class="tone-${tone}">
        ${this._renderHeader(room)}
        <div class="dial">
          ${this._renderArc(room, on ? band : { heat: null, cool: null })}
          <div class="center">
            <div class="badges">${this._renderBadges(room, kind)}</div>
            <div class="state">
              ${
                monitorOnly
                  ? localize(room.is_outdoor ? "card.outdoor" : "card.measure_only", l)
                  : localize(st.key, l)
              }
            </div>
            ${this._renderTarget(room, band, on, monitorOnly)}
            ${
              monitorOnly || !on
                ? nothing
                : html`<div class="reading temp">
                    <ha-icon icon="mdi:thermometer" aria-hidden="true"></ha-icon>
                    ${
                      live.current_temp != null
                        ? `${formatTempLocale(live.current_temp, this.hass)} ${tempUnit(this.hass)}`
                        : "--"
                    }
                  </div>`
            }
            ${
              live.current_humidity != null && (this._config.show_humidity || this._config.compact)
                ? html`<div class="reading humidity">
                    <ha-icon icon="mdi:water-percent" aria-hidden="true"></ha-icon>
                    ${formatPercent(live.current_humidity, { language: l })}
                  </div>`
                : nothing
            }
          </div>
        </div>
        ${on && !monitorOnly ? this._renderButtons(room, band) : nothing}
        ${this._config.compact ? nothing : this._renderSections(room, kind, on, monitorOnly)}
        <div class="error" role="status" aria-live="polite">${this._error}</div>
      </ha-card>
    `;
  }

  /** Everything below the dial's buttons; the compact card has none of it. */
  private _renderSections(room: RoomConfig, kind: RoomKind, on: boolean, monitorOnly: boolean) {
    const l = this._lang;
    return html`
      ${
        on && !monitorOnly && this._config!.show_duration
          ? renderDurations(this._duration, l, (d) => (this._duration = d))
          : nothing
      }
      ${monitorOnly ? nothing : this._renderReason(room)}
      ${monitorOnly || !this._config!.show_presets || !on ? nothing : this._renderPresets(room)}
      ${monitorOnly || !this._config!.show_modes ? nothing : this._renderModes(room)}
      ${!this._config!.show_hints ? nothing : renderHints(this._hints(room, kind), l)}
      ${!this._config!.show_info ? nothing : renderInfo(this.hass, room, this._feed!)}
      ${!this._config!.show_history ? nothing : renderHistory(this.hass, room)}
      ${
        monitorOnly || !this._config!.show_temperatures
          ? nothing
          : renderTemps(this.hass, room, this._targets(room), (k, v) => this._editTemps(room, k, v))
      }
      ${
        !this._config!.show_covers
          ? nothing
          : renderCovers(
              this.hass,
              room,
              (action) => void this._call(action, "roomcard.error_save"),
            )
      }
      ${
        this._config!.show_global
          ? renderGlobal(this.hass, (action) => void this._call(action, "roomcard.error_save"))
          : nothing
      }
    `;
  }

  private _renderMessage(text: string) {
    return html`<ha-card><div class="message">${text}</div></ha-card>`;
  }

  private _renderHeader(room: RoomConfig) {
    const name =
      this._config?.name ||
      room.display_name ||
      this.hass.areas?.[room.area_id]?.name ||
      room.area_id;
    const path = `/roommind/room/${encodeURIComponent(room.area_id)}`;
    const id = this._entityId;
    return html`
      <div class="header">
        ${
          this.hass.user?.is_admin
            ? html`<a class="name" href=${path} @click=${(e: MouseEvent) => this._open(e, path)}
                >${name}</a
              >`
            : html`<span class="name">${name}</span>`
        }
        ${
          id
            ? html`<button
                class="more"
                aria-label=${localize("roomcard.thermostat.more_info", this._lang)}
                @click=${() => this._moreInfo(id)}
              >
                <ha-icon icon="mdi:dots-vertical"></ha-icon>
              </button>`
            : nothing
        }
      </div>
    `;
  }

  private _renderArc(room: RoomConfig, band: Band) {
    const { min, max } = this._range;
    const current = room.live?.current_temp;
    const angle = (c: number) => valueToAngle(toDisplay(c, this.hass), min, max);
    const end = DIAL_START + DIAL_SWEEP;
    const sides = (["heat", "cool"] as Side[]).filter((s) => band[s] != null);
    const dot = current != null ? dialPoint(angle(current)) : null;
    return html`
      <svg
        viewBox="0 0 ${DIAL_CENTER * 2} 270"
        @pointermove=${(e: PointerEvent) => this._onDrag(e, room)}
        @pointerup=${() => this._endDrag()}
        @pointercancel=${() => this._endDrag()}
      >
        ${svg`<path class="track" d=${arcPath(DIAL_START, end)} />`}
        ${sides.map((s) => {
          const a = angle(band[s]!);
          return svg`<path class="bar ${s}" d=${s === "heat" ? arcPath(DIAL_START, a) : arcPath(a, end)} />`;
        })}
        ${dot ? svg`<circle class="current-dot" cx=${dot.x} cy=${dot.y} r="4" />` : nothing}
        ${
          sides.length
            ? svg`<path class="hit" d=${arcPath(DIAL_START, end)}
              @pointerdown=${(e: PointerEvent) => this._startDrag(e, room)} />`
            : nothing
        }
        ${sides.map((s) => {
          const p = dialPoint(angle(band[s]!));
          const value = toDisplay(band[s]!, this.hass);
          return svg`<circle
            class="handle ${s}"
            cx=${p.x} cy=${p.y} r="10"
            role="slider" tabindex="0"
            aria-label=${localize(s === "heat" ? "mode.heating" : "mode.cooling", this._lang)}
            aria-valuemin=${min} aria-valuemax=${max} aria-valuenow=${value}
            aria-valuetext=${`${formatEntry(value, this._lang)} ${tempUnit(this.hass)}`}
            @pointerdown=${(e: PointerEvent) => this._startDrag(e, room, s)}
            @keydown=${(e: KeyboardEvent) => this._onKey(e, room, s)}
          />`;
        })}
      </svg>
    `;
  }

  private _renderTarget(room: RoomConfig, band: Band, on: boolean, monitorOnly: boolean) {
    const side = this._activeSide(band);
    // Switched off or monitored only: the big number is the measured temperature
    const valueC = on ? band[side] : (room.live?.current_temp ?? null);
    if (valueC == null) return html`<div class="big">--</div>`;
    const value = toDisplay(valueC, this.hass);
    const [whole, fraction] = value.toFixed(1).split(".");
    const separator = (1.1).toLocaleString(this._lang).charAt(1);
    const other: Side = side === "heat" ? "cool" : "heat";
    return html`
      <div class="big ${on && !monitorOnly ? side : ""}">
        <span class="whole">${whole}</span
        ><span class="side"
          ><span class="unit">${tempUnit(this.hass)}</span
          ><span class="fraction">${separator}${fraction}</span></span
        >
      </div>
      ${
        on && band[other] != null
          ? html`<button class="other ${other}" @click=${() => (this._side = other)}>
              <ha-icon
                icon=${other === "heat" ? "mdi:fire" : "mdi:snowflake"}
                aria-hidden="true"
              ></ha-icon>
              ${formatTempLocale(band[other]!, this.hass)} ${tempUnit(this.hass)}
            </button>`
          : nothing
      }
    `;
  }

  private _hints(room: RoomConfig, kind: RoomKind): RoomHint[] {
    const feed = this._feed!;
    return roomHints(room, kind, {
      climateControlActive: feed.climate_control_active,
      controlMode: feed.control_mode ?? "mpc",
      language: this._lang,
      timeFormat: this.hass.locale?.time_format,
      timeZone: displayTimeZone(this.hass),
      displayDelta: (d) => toDisplayDelta(d, this.hass),
      formatTemp: (c) => formatTempLocale(c, this.hass, 0, 1),
      unit: tempUnit(this.hass),
      sharedDevices: withRoomNames(
        feed.shared_devices ?? [],
        (a) => feed.rooms[a]?.display_name || this.hass.areas?.[a]?.name || a,
      ),
      now: serverNow(),
      // the reason line already says which override runs
    }).filter((h) => h.id !== "override");
  }

  /** Warnings as icons inside the dial; the list below says what they mean. */
  private _renderBadges(room: RoomConfig, kind: RoomKind) {
    const l = this._lang;
    return this._hints(room, kind)
      .filter((h) => h.severity !== "info" || h.id === "window_open" || h.id === "presence_away")
      .slice(0, 5)
      .map((h) => {
        const label = hintText(h, l);
        return html`<ha-icon
          class=${h.severity}
          icon=${h.icon}
          role="img"
          title=${label}
          aria-label=${label}
        ></ha-icon>`;
      });
  }

  /** What sets the target and until when. */
  private _renderReason(room: RoomConfig) {
    const feed = this._feed!;
    const reason = targetReason(room, liveOverride(room.live), {
      language: this._lang,
      timeFormat: this.hass.locale?.time_format,
      timeZone: displayTimeZone(this.hass),
      states: this.hass.states,
      vacationActive: !!feed.vacation_active,
      vacationUntil: feed.vacation_until ?? null,
      presenceAwayAction: feed.presence_away_action,
      now: serverNow(),
    });
    return html`<div class="reason">
      <ha-icon icon=${reason.icon} aria-hidden="true"></ha-icon>
      <span>${reason.label} · ${reason.detail}</span>
    </div>`;
  }

  private _renderButtons(room: RoomConfig, band: Band) {
    const l = this._lang;
    const side = this._activeSide(band);
    if (band[side] == null) return nothing;
    const name = localize(side === "heat" ? "mode.heating" : "mode.cooling", l);
    const button = (dir: 1 | -1, cls: string, icon: string, key: TranslationKey) =>
      html`<button
        class="round ${cls}"
        aria-label=${localize(key, l, { name })}
        @click=${() => this._step(room, side, dir)}
      >
        <ha-icon icon=${icon}></ha-icon>
      </button>`;
    return html`<div class="buttons">
      ${button(-1, "minus", "mdi:minus", "roomcard.lower")}
      ${button(1, "plus", "mdi:plus", "roomcard.raise")}
    </div>`;
  }

  private _tile(cls: string, icon: string, label: string, active: boolean, onClick: () => unknown) {
    return html`<button
      class="tile ${cls} ${active ? "active" : ""}"
      aria-pressed=${active}
      aria-label=${label}
      title=${label}
      @click=${onClick}
    >
      <ha-icon icon=${icon} aria-hidden="true"></ha-icon>
    </button>`;
  }

  private _renderPresets(room: RoomConfig) {
    // A pending target is a custom hold in the making
    const custom = !!this._draft || room.live?.override_type === "custom";
    const selected = custom ? null : quickValueOf(room.live);
    return html`<div class="tiles presets">
      ${quickOptions(room, this._lang).map((o) =>
        this._tile(o.value, o.icon, o.label, selected === o.value, () =>
          this._quick(room, o.value),
        ),
      )}
      ${this._tile(
        "custom",
        "mdi:thermometer",
        localize("override.custom", this._lang),
        custom,
        () => this._holdCurrent(room),
      )}
    </div>`;
  }

  /** Keeps what the dial shows, for the chosen duration. */
  private _holdCurrent(room: RoomConfig): void {
    this._drop();
    this._draft = this._band(room);
    this._edit += 1;
    void this._save();
  }

  private _renderModes(room: RoomConfig) {
    const l = this._lang;
    const current = room.climate_mode ?? "auto";
    const enabled = this._enabled(room);
    const devices = room.devices ?? [];
    const ability = deviceAbilities(devices, this.hass);
    const offered = MODES.filter((m) => m.value === current || modeFits(m.value, devices, ability));
    return html`<div class="tiles modes">
      ${offered.map((m) =>
        this._tile(m.value, m.icon, localize(m.key, l), enabled && current === m.value, () =>
          this._setMode(room, m.value),
        ),
      )}
      ${this._tile("power", "mdi:power", localize("override.off", l), !enabled, () =>
        this._togglePower(room),
      )}
    </div>`;
  }

  // ---- Input ----

  private _pointerValue(e: PointerEvent): number | null {
    const svgEl = this.shadowRoot?.querySelector("svg");
    const box = svgEl?.getBoundingClientRect();
    if (!box?.width) return null;
    const scale = box.width / (DIAL_CENTER * 2);
    const dx = (e.clientX - box.left) / scale - DIAL_CENTER;
    const dy = (e.clientY - box.top) / scale - DIAL_CENTER;
    if (Math.hypot(dx, dy) < DIAL_RADIUS / 3) return null;
    const { min, max, step } = this._range;
    return angleToValue(dx, dy, min, max, step);
  }

  private _startDrag(e: PointerEvent, room: RoomConfig, side?: Side): void {
    if (e.button !== 0) return;
    e.preventDefault();
    const value = this._pointerValue(e);
    const band = this._band(room);
    let target = side;
    if (!target) {
      // A tap on the arc moves the nearer handle
      if (value == null) return;
      const distance = (s: Side) =>
        band[s] == null ? Infinity : Math.abs(toDisplay(band[s]!, this.hass) - value);
      target = distance("heat") <= distance("cool") ? "heat" : "cool";
    }
    this._side = target;
    this._dragging = target;
    // A running save timer would send a half-dragged value
    if (this._timer) clearTimeout(this._timer);
    (e.target as Element).closest("svg")?.setPointerCapture?.(e.pointerId);
    if (!side && value != null) this._change(room, target, value);
  }

  private _onDrag(e: PointerEvent, room: RoomConfig): void {
    if (!this._dragging) return;
    const value = this._pointerValue(e);
    if (value != null) this._change(room, this._dragging, value);
  }

  private _endDrag(): void {
    if (!this._dragging) return;
    this._dragging = null;
    if (this._draft) this._schedule();
  }

  private _onKey(e: KeyboardEvent, room: RoomConfig, side: Side): void {
    const dir =
      e.key === "ArrowUp" || e.key === "ArrowRight"
        ? 1
        : e.key === "ArrowDown" || e.key === "ArrowLeft"
          ? -1
          : 0;
    if (!dir) return;
    e.preventDefault();
    this._side = side;
    this._step(room, side, dir);
  }

  private _step(room: RoomConfig, side: Side, dir: 1 | -1): void {
    const current = this._band(room)[side];
    if (current == null) return;
    const { min, max, step } = this._range;
    this._change(room, side, stepOnGrid(toDisplay(current, this.hass), step, dir, min, max));
  }

  /** `value` in display units. Heating never ends up above cooling: the other side follows. */
  private _change(room: RoomConfig, side: Side, value: number): void {
    const c = toCelsius(value, this.hass);
    const next: Band = { ...this._band(room), [side]: c };
    if (side === "heat" && next.cool != null && next.cool < c) next.cool = c;
    if (side === "cool" && next.heat != null && next.heat > c) next.heat = c;
    this._draft = next;
    this._edit += 1;
    this._error = "";
    if (!this._dragging) this._schedule();
  }

  // ---- Actions ----

  private _schedule(): void {
    if (this._timer) clearTimeout(this._timer);
    this._timer = setTimeout(() => void this._save(), SAVE_DELAY_MS);
  }

  private _flush(): void {
    void this._saveTemps();
    if (!this._timer) return;
    clearTimeout(this._timer);
    void this._save();
  }

  /** A new target is a hold until the next schedule change, like the room climate entity. */
  private async _save(): Promise<void> {
    this._timer = undefined;
    const band = this._draft;
    const room = this._room;
    if (!band || !room) return;
    const edit = this._edit;
    await this._call(
      () =>
        this.hass.callWS(
          overrideSetMessage(
            room.area_id,
            "custom",
            this._duration === "next" ? null : this._duration,
            room.climate_mode ?? "auto",
            // the message builder drops the side the mode does not use
            { heat: band.heat ?? band.cool!, cool: band.cool ?? band.heat! },
            this._duration === "next",
          ),
        ),
      "override.error_set",
    );
    if (edit === this._edit) this._draft = null;
  }

  /** A newer choice replaces a target still waiting to be saved. */
  private _drop(): void {
    if (this._timer) clearTimeout(this._timer);
    this._timer = undefined;
    this._draft = null;
  }

  private _quick(room: RoomConfig, value: QuickValue): void {
    this._drop();
    void this._call(
      async () => {
        // Comfort/eco take the stored targets on the server: save a pending edit first
        await this._saveTemps();
        await this.hass.callWS(
          value === "schedule" || this._duration === "next"
            ? quickMessage(room, value)
            : overrideSetMessage(
                room.area_id,
                value === "comfort" ? "boost" : "eco",
                this._duration,
                room.climate_mode ?? "auto",
                { heat: 0, cool: 0 },
              ),
        );
      },
      value === "schedule" ? "override.error_clear" : "override.error_set",
    );
  }

  private _targets(room: RoomConfig): RoomTemps {
    return (
      this._temps ?? {
        comfortHeat: room.comfort_heat ?? 21,
        comfortCool: room.comfort_cool ?? 24,
        ecoHeat: room.eco_heat ?? 17,
        ecoCool: room.eco_cool ?? 27,
      }
    );
  }

  private _editTemps(room: RoomConfig, key: keyof RoomTemps, value: number): void {
    const next = { ...this._targets(room), [key]: value };
    // Same rule as the panel: the cooling target never lands below the heating target
    if (key === "comfortHeat" && next.comfortCool < value) next.comfortCool = value;
    if (key === "comfortCool" && next.comfortHeat > value) next.comfortHeat = value;
    if (key === "ecoHeat" && next.ecoCool < value) next.ecoCool = value;
    if (key === "ecoCool" && next.ecoHeat > value) next.ecoHeat = value;
    this._temps = next;
    if (this._tempsTimer) clearTimeout(this._tempsTimer);
    this._tempsTimer = setTimeout(() => void this._saveTemps(), SAVE_DELAY_MS);
  }

  private async _saveTemps(): Promise<void> {
    if (!this._tempsTimer) return;
    clearTimeout(this._tempsTimer);
    this._tempsTimer = undefined;
    const t = this._temps;
    const area = this._config?.area;
    if (!t || !area) return;
    await this._call(
      () =>
        this.hass.callWS({
          type: "roommind/rooms/save",
          area_id: area,
          comfort_heat: t.comfortHeat,
          comfort_cool: t.comfortCool,
          eco_heat: t.ecoHeat,
          eco_cool: t.ecoCool,
        }),
      "roomcard.error_save",
    );
    if (this._temps === t) this._temps = null;
  }

  private _setMode(room: RoomConfig, mode: ClimateMode): void {
    this._drop();
    void this._call(
      () =>
        this.hass.callWS({
          type: "roommind/rooms/save",
          area_id: room.area_id,
          climate_mode: mode,
          climate_control_enabled: true,
        }),
      "roomcard.error_save",
    );
  }

  private _togglePower(room: RoomConfig): void {
    this._drop();
    const on = !this._enabled(room);
    const id = this._entityId;
    void this._call(
      () =>
        // The entity's turn_off also switches the devices off; without it only control stops
        id
          ? this.hass.callService("climate", on ? "turn_on" : "turn_off", { entity_id: id })
          : this.hass.callWS({
              type: "roommind/rooms/save",
              area_id: room.area_id,
              climate_control_enabled: on,
            }),
      "roomcard.error_save",
    );
  }

  private async _call(action: () => Promise<unknown>, fallback: TranslationKey): Promise<void> {
    this._error = "";
    try {
      await action();
      await refreshRooms(true);
    } catch (err) {
      this._error = errorText(err, localize(fallback, this._lang), this._lang);
    }
  }

  private _open(e: MouseEvent, path: string): void {
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  private _moreInfo(entityId: string): void {
    this.dispatchEvent(
      new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId } }),
    );
  }

  static styles = [
    tokens,
    srOnly,
    extraStyles,
    css`
      :host {
        display: block;
      }

      ha-card {
        height: 100%;
        box-sizing: border-box;
        padding: 0 16px 16px;
        color: var(--primary-text-color);
        --tone: var(--disabled-text-color, #9e9e9e);
      }

      ha-card.tone-heat {
        --tone: var(--rs-heat);
      }

      ha-card.tone-cool {
        --tone: var(--rs-cool);
      }

      .message {
        padding: 16px 0 0;
        color: var(--secondary-text-color);
      }

      .header {
        position: relative;
        display: flex;
        justify-content: center;
        align-items: center;
        min-height: 44px;
      }

      .name {
        max-width: calc(100% - 88px);
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        line-height: 44px;
        font-size: var(--ha-font-size-l, 16px);
        font-weight: 500;
        color: var(--primary-text-color);
        text-decoration: none;
      }

      button {
        font: inherit;
        color: var(--primary-text-color);
        background: transparent;
        border: none;
        cursor: pointer;
        touch-action: manipulation;
      }

      button:focus-visible {
        outline: 2px solid var(--primary-color);
        outline-offset: 2px;
      }

      .more {
        position: absolute;
        right: -10px;
        width: 44px;
        height: 44px;
        border-radius: 50%;
        padding: 0;
      }

      .dial {
        position: relative;
        max-width: 300px;
        margin: 0 auto;
        container-type: inline-size;
      }

      svg {
        display: block;
        width: 100%;
        overflow: visible;
        /* dial direction does not mirror in right-to-left languages */
        direction: ltr;
      }

      path {
        fill: none;
        stroke-linecap: round;
        stroke-width: 20;
      }

      .track {
        stroke: rgba(var(--rgb-primary-text-color, 127, 127, 127), 0.1);
      }

      .bar.heat {
        stroke: var(--rs-heat);
      }

      .bar.cool {
        stroke: var(--rs-cool);
      }

      .tone-idle .bar {
        opacity: 0.55;
      }

      .hit {
        stroke: transparent;
        stroke-width: 36;
        pointer-events: stroke;
        cursor: pointer;
        touch-action: none;
      }

      .current-dot {
        fill: var(--primary-text-color);
        opacity: 0.5;
        pointer-events: none;
      }

      .handle {
        fill: #fff;
        stroke: rgba(0, 0, 0, 0.2);
        cursor: grab;
        touch-action: none;
      }

      .handle:focus-visible {
        outline: none;
        stroke: var(--primary-color);
        stroke-width: 4;
      }

      .center {
        position: absolute;
        inset: 14% 14% 2%;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 1.5cqw;
        border-radius: 50%;
        text-align: center;
        pointer-events: none;
      }

      .tone-heat .center,
      .tone-cool .center {
        background: radial-gradient(
          closest-side,
          color-mix(in srgb, var(--tone) 18%, transparent),
          transparent
        );
      }

      .center button {
        pointer-events: auto;
      }

      .badges {
        display: flex;
        gap: 8px;
        min-height: 24px;
      }

      .badges ha-icon {
        pointer-events: auto;
      }

      .badges .warn {
        color: var(--rs-warn);
      }

      .badges .error {
        color: var(--error-color, #db4437);
      }

      .badges .info {
        color: var(--secondary-text-color);
      }

      .state {
        font-size: clamp(13px, 6cqw, 18px);
        font-weight: 500;
        color: var(--tone);
      }

      /* the grey of an idle or switched off dial is too faint for text */
      .tone-idle .state,
      .tone-off .state {
        color: var(--secondary-text-color);
      }

      .big {
        display: flex;
        align-items: stretch;
        justify-content: center;
        direction: ltr;
        line-height: 1;
        color: var(--primary-text-color);
        font-variant-numeric: tabular-nums;
      }

      .whole {
        font-size: clamp(40px, 22cqw, 68px);
      }

      .side {
        display: flex;
        flex-direction: column;
        justify-content: space-evenly;
        align-items: flex-start;
        font-size: clamp(16px, 8cqw, 24px);
      }

      .other {
        display: flex;
        align-items: center;
        gap: 4px;
        min-height: 28px;
        font-size: 14px;
      }

      .other.heat {
        color: var(--rs-heat);
      }

      .other.cool {
        color: var(--rs-cool);
      }

      .reading {
        display: flex;
        align-items: center;
        gap: 4px;
        font-size: clamp(13px, 6cqw, 18px);
        font-weight: 500;
        color: var(--primary-text-color);
      }

      .reading ha-icon,
      .other ha-icon {
        --mdc-icon-size: 1.1em;
      }

      .tone-heat .reading.temp {
        color: var(--rs-heat);
      }

      .reading.humidity {
        color: var(--rs-cool);
      }

      .buttons {
        display: flex;
        justify-content: center;
        gap: 64px;
      }

      .round {
        width: 44px;
        height: 44px;
        border-radius: 50%;
        border: 1px solid var(--secondary-text-color);
        padding: 0;
      }

      .tiles {
        display: grid;
        grid-auto-flow: column;
        grid-auto-columns: minmax(0, 1fr);
        gap: 8px;
        margin-top: 10px;
      }

      .tile {
        min-height: 44px;
        padding: 0;
        border-radius: 12px;
        background: rgba(var(--rgb-primary-text-color, 127, 127, 127), 0.06);
        --accent: var(--primary-color);
      }

      .tile.heat_only,
      .tile.comfort {
        --accent: var(--rs-heat);
      }

      .tile.cool_only,
      .tile.custom {
        --accent: var(--rs-cool);
      }

      .tile.eco {
        --accent: var(--rs-ok);
      }

      .tile.power {
        --accent: var(--primary-text-color);
      }

      .tile.active {
        color: var(--accent);
        background: color-mix(in srgb, var(--accent) 20%, transparent);
      }

      .error {
        color: var(--rs-err-text);
        font-size: 13px;
      }

      .error:not(:empty) {
        margin-top: 10px;
      }
    `,
  ];
}

const TAG = "roommind-thermostat-card";
const EDITOR_TAG = "roommind-thermostat-card-editor";

// Same wait as the room card: HA swaps the element registry while it starts.
void customElements.whenDefined("home-assistant").then(() => {
  if (!window.customElements.get(EDITOR_TAG)) {
    window.customElements.define(EDITOR_TAG, RoomMindThermostatCardEditor);
  }
  if (!window.customElements.get(TAG)) {
    window.customElements.define(TAG, RoomMindThermostatCard);
  }
});

declare global {
  interface HTMLElementTagNameMap {
    "roommind-thermostat-card": RoomMindThermostatCard;
  }
}
