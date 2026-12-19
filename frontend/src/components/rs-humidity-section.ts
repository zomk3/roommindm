import { LitElement, html, css, nothing, type PropertyValues } from "lit";
import { property, state } from "lit/decorators.js";
import { customElement } from "../utils/define";
import type { HomeAssistant, HassArea, RoomLiveData } from "../types";
import { getEntitiesForArea } from "../utils/room-state";
import { localize, type TranslationKey } from "../utils/localize";
import { openEntityInfo } from "../utils/events";
import { tokens } from "../styles/tokens";
import { inputStyles } from "../styles/input-styles";
import { formStyles } from "../styles/form-styles";
import {
  DEFAULT_HUMIDITY_MAX,
  DEFAULT_HUMIDITY_MIN,
  HUMIDITY_LIMIT_GAP,
  MAX_HUMIDITY_MAX,
  MAX_HUMIDITY_MIN,
  MIN_HUMIDITY_MAX,
  MIN_HUMIDITY_MIN,
} from "../utils/constants";
import "./shared/rs-icon-button";
import "./shared/rs-info-icon";
import "./shared/rs-list-row";
import "./shared/rs-number-field";

type DeviceKind = "dehumidifier" | "humidifier";

const HUMIDITY_DEVICE_DOMAINS = ["humidifier", "switch", "input_boolean"];

const DEVICE_KEYS: Record<DeviceKind, string> = {
  dehumidifier: "dehumidifier_entity",
  humidifier: "humidifier_entity",
};

const DEVICE_META: Record<
  DeviceKind,
  { icon: string; title: TranslationKey; info: TranslationKey; empty: TranslationKey }
> = {
  dehumidifier: {
    icon: "mdi:water-minus",
    title: "detail.sensors.dehumidifier",
    info: "sensors.dehumidifier_info",
    empty: "sensors.no_dehumidifier",
  },
  humidifier: {
    icon: "mdi:water-plus",
    title: "detail.sensors.humidifier",
    info: "sensors.humidifier_info",
    empty: "sensors.no_humidifier",
  },
};

/**
 * Humidity limits (#518, #526): one switch per direction, its limit and its device.
 * The ventilation entity in the sensor section runs for the upper limit too.
 */
@customElement("rs-humidity-section")
export class RsHumiditySection extends LitElement {
  @property({ attribute: false }) public hass!: HomeAssistant;
  @property({ attribute: false }) public area!: HassArea;
  @property({ type: String }) public humiditySensor = "";
  /** Humidity limits in % RH, null = that side not regulated (#518, #526). */
  @property({ attribute: false }) public humidityMax: number | null = null;
  @property({ attribute: false }) public humidityMin: number | null = null;
  @property({ type: String }) public dehumidifierEntity = "";
  @property({ type: String }) public humidifierEntity = "";
  /** An AC may dry the room past the upper humidity limit (#440). */
  @property({ type: Boolean }) public acDryEnabled = true;
  /** The room has an AC that can dry (see rs-room-detail `_acDryChoice`): the switch is offered. */
  @property({ type: Boolean }) public acDryChoice = false;
  /** Heat Only room with an AC: its dry mode never starts there, so the upper limit needs another device. */
  @property({ type: Boolean }) public acDryHeatOnly = false;
  /** Live state of the room: whether RoomMind runs the devices. */
  @property({ attribute: false }) public live?: RoomLiveData;
  @property({ type: Boolean }) public editing = false;
  @property() public language = "en";

  /** Kind whose entity picker is open. */
  @state() private _pickerFor: DeviceKind | null = null;
  private _focusKind: DeviceKind | null = null;
  private _areaIds = new Set<string>();

  static styles = [
    tokens,
    inputStyles,
    formStyles,
    css`
      :host {
        display: block;
        --rs-form-inline: var(--rs-space-4);
      }

      .group-title ha-icon {
        --mdc-icon-size: 18px;
        margin-inline-end: var(--rs-space-1);
      }

      .rows {
        display: flex;
        flex-direction: column;
      }

      .picker {
        display: flex;
        align-items: center;
        gap: var(--rs-space-2);
      }

      .picker ha-entity-picker {
        flex: 1;
        min-width: 0;
      }
    `,
  ];

  render() {
    if (!this.humiditySensor) {
      // Nothing to edit without the sensor: a hint, not clickable
      return html`<rs-list-row
        icon="mdi:water-percent"
        wrap
        .heading=${localize("humidity.needs_sensor", this.hass.language)}
      ></rs-list-row>`;
    }
    return this.editing ? this._renderEditMode() : this._renderViewMode();
  }

  // ─── View mode ───

  /** The humidity limits and the devices RoomMind runs past them (#518, #526). */
  private _renderViewMode() {
    const l = this.hass.language;
    const live = this.live;
    const range = [
      this.humidityMax != null
        ? localize("sensors.humidity_range_high", l, { value: this.humidityMax })
        : "",
      this.humidityMin != null
        ? localize("sensors.humidity_range_low", l, { value: this.humidityMin })
        : "",
    ].filter(Boolean);
    if (!range.length) {
      return html`<rs-list-row
        clickable
        chevron
        icon="mdi:water-sync"
        .heading=${localize("detail.sensors.humidity_control", l)}
        .secondary=${localize("humidity.no_limits", l)}
        @row-click=${this._fireEdit}
      ></rs-list-row>`;
    }
    const past = live?.humidity_high ? "high" : live?.humidity_low ? "low" : null;
    const running = localize("sensors.ventilation_running_humidity", l);
    return html`
      <rs-list-row
        clickable
        chevron
        icon="mdi:water-sync"
        .iconColor=${past ? "var(--rs-warn)" : ""}
        .heading=${localize("detail.sensors.humidity_control", l)}
        .secondary=${range.join(" · ")}
        .value=${localize(
          past === "high"
            ? "sensors.humidity_too_high"
            : past === "low"
              ? "sensors.humidity_too_low"
              : "sensors.humidity_in_range",
          l,
        )}
        @row-click=${this._fireEdit}
      ></rs-list-row>
      ${
        this.dehumidifierEntity && this.humidityMax != null
          ? this._row(
              this.dehumidifierEntity,
              "mdi:water-minus",
              [localize("detail.sensors.dehumidifier", l), live?.dehumidifier_active ? running : ""]
                .filter(Boolean)
                .join(" · "),
              this._onOffValue(this.dehumidifierEntity),
              live?.dehumidifier_active ? "var(--rs-ok)" : "",
            )
          : nothing
      }
      ${
        this.humidifierEntity && this.humidityMin != null
          ? this._row(
              this.humidifierEntity,
              "mdi:water-plus",
              [localize("detail.sensors.humidifier", l), live?.humidifier_active ? running : ""]
                .filter(Boolean)
                .join(" · "),
              this._onOffValue(this.humidifierEntity),
              live?.humidifier_active ? "var(--rs-ok)" : "",
            )
          : nothing
      }
    `;
  }

  private _row(entityId: string, icon: string, secondary: string, value: string, color = "") {
    const name =
      (this.hass.states[entityId]?.attributes?.friendly_name as string | undefined) || entityId;
    return html`<rs-list-row
      clickable
      chevron
      .icon=${icon}
      .iconColor=${color}
      icon-label=${localize("detail.more_info", this.hass.language)}
      .heading=${name}
      .secondary=${secondary}
      .value=${value}
      @row-click=${this._fireEdit}
      @icon-click=${() => openEntityInfo(this, entityId)}
    ></rs-list-row>`;
  }

  private _onOffValue(entityId: string): string {
    const state = this.hass.states[entityId]?.state;
    if (state === "on") return localize("detail.on", this.hass.language);
    if (state === "off") return localize("detail.off", this.hass.language);
    return localize("detail.devices.unavailable", this.hass.language);
  }

  private _fireEdit(e: Event) {
    e.stopPropagation();
    this.dispatchEvent(new CustomEvent("edit-click", { bubbles: true, composed: true }));
  }

  // ─── Edit mode ───

  /** The pressed row or button is gone after an add or remove: keep the focus in its section. */
  protected updated(changed: PropertyValues): void {
    if (changed.has("_pickerFor") && changed.get("_pickerFor") !== undefined) {
      this._focusPicker(changed.get("_pickerFor") as DeviceKind | null);
    }
    if (!this._focusKind || !this.editing) return;
    if (!changed.has("dehumidifierEntity") && !changed.has("humidifierEntity")) return;
    const section = this.renderRoot.querySelector(`section[data-kind="${this._focusKind}"]`);
    this._focusKind = null;
    const target = section?.querySelector<HTMLElement & { updateComplete?: Promise<unknown> }>(
      "rs-list-row[clickable], rs-icon-button",
    );
    void target?.updateComplete?.then(() => target.focus());
  }

  /** Opened: focus the picker; closed with its button: back to the row that opened it. */
  private _focusPicker(previous: DeviceKind | null) {
    type Focusable = HTMLElement & { updateComplete?: Promise<unknown>; open?: () => void };
    const kind = this._pickerFor ?? previous;
    if (!kind || this._focusKind) return;
    const section = this.renderRoot.querySelector(`section[data-kind="${kind}"]`);
    const target = section?.querySelector<Focusable>(
      this._pickerFor ? "ha-entity-picker" : "rs-list-row[variant=primary]",
    );
    // HA's picker opens its search list itself; older releases only take the focus
    void target?.updateComplete?.then(() =>
      typeof target.open === "function" ? target.open() : target.focus(),
    );
  }

  /** A humidifier entity's device class tells its direction; plugs and helpers fit both. */
  private _accepts(kind: DeviceKind, entityId: string): boolean {
    const dc = this.hass.states[entityId]?.attributes?.device_class as string | undefined;
    const domain = entityId.split(".")[0];
    return (
      HUMIDITY_DEVICE_DOMAINS.includes(domain) &&
      dc !== (kind === "dehumidifier" ? "humidifier" : "dehumidifier")
    );
  }

  private _assigned(kind: DeviceKind): string[] {
    const id = kind === "dehumidifier" ? this.dehumidifierEntity : this.humidifierEntity;
    return id ? [id] : [];
  }

  private _renderEditMode() {
    const l = this.hass.language;
    const areaIds = getEntitiesForArea(this.area.area_id, this.hass?.entities, this.hass?.devices)
      .map((e) => e.entity_id)
      .filter((id) => !id.substring(id.indexOf(".") + 1).startsWith("roommind_"));
    this._areaIds = new Set(areaIds);
    // Candidates: humidifier entities of the area; plugs and helpers only through the picker
    const inArea = (kind: DeviceKind) =>
      this.hass?.states
        ? areaIds.filter((id) => id.startsWith("humidifier.") && this._accepts(kind, id))
        : [];
    const high = this.humidityMax != null;
    const low = this.humidityMin != null;
    return html`<section class="group" data-kind="humidity_control">
        <h4 class="group-title">
          <ha-icon icon="mdi:water-sync" aria-hidden="true"></ha-icon>
          ${localize("detail.sensors.humidity_control", l)}
          <rs-info-icon .text=${localize("sensors.humidity_control_info", l)}></rs-info-icon>
        </h4>
        <rs-list-row
          switch
          wrap
          .heading=${localize("sensors.humidity_lower_high", l)}
          .checked=${high}
          @toggle-changed=${(e: CustomEvent<boolean>) =>
            this._fireSensorChanged(
              "humidity_max",
              e.detail
                ? Math.min(
                    MAX_HUMIDITY_MAX,
                    Math.max(DEFAULT_HUMIDITY_MAX, (this.humidityMin ?? 0) + HUMIDITY_LIMIT_GAP),
                  )
                : null,
            )}
        >
          <rs-info-icon
            slot="end"
            .text=${localize("sensors.humidity_lower_high_info", l)}
          ></rs-info-icon>
        </rs-list-row>
        ${
          high
            ? html`<rs-number-field
                .label=${localize("sensors.humidity_max", l)}
                .info=${localize("sensors.humidity_max_info", l)}
                suffix="%"
                .min=${Math.max(MIN_HUMIDITY_MAX, (this.humidityMin ?? 0) + HUMIDITY_LIMIT_GAP)}
                .max=${MAX_HUMIDITY_MAX}
                .value=${this.humidityMax}
                @value-changed=${(e: CustomEvent<{ value: number }>) =>
                  this._fireSensorChanged("humidity_max", e.detail.value)}
              ></rs-number-field>`
            : nothing
        }
        ${
          high && this.acDryHeatOnly && !this.dehumidifierEntity
            ? html`<p class="note">${localize("sensors.ac_dry_heat_only_note", l)}</p>`
            : nothing
        }
        ${
          high && this.acDryChoice
            ? html`<rs-list-row
                switch
                wrap
                .heading=${localize("sensors.ac_dry", l)}
                .checked=${this.acDryEnabled}
                @toggle-changed=${(e: CustomEvent<boolean>) =>
                  this._fireSensorChanged("ac_dry_enabled", e.detail)}
              >
                <rs-info-icon slot="end" .text=${localize("sensors.ac_dry_info", l)}></rs-info-icon>
              </rs-list-row>`
            : nothing
        }
        <rs-list-row
          switch
          wrap
          .heading=${localize("sensors.humidity_raise_low", l)}
          .checked=${low}
          @toggle-changed=${(e: CustomEvent<boolean>) =>
            this._fireSensorChanged(
              "humidity_min",
              e.detail
                ? Math.max(
                    MIN_HUMIDITY_MIN,
                    Math.min(DEFAULT_HUMIDITY_MIN, (this.humidityMax ?? 100) - HUMIDITY_LIMIT_GAP),
                  )
                : null,
            )}
        >
          <rs-info-icon
            slot="end"
            .text=${localize("sensors.humidity_raise_low_info", l)}
          ></rs-info-icon>
        </rs-list-row>
        ${
          low
            ? html`<rs-number-field
                .label=${localize("sensors.humidity_min", l)}
                .info=${localize("sensors.humidity_min_info", l)}
                suffix="%"
                .min=${MIN_HUMIDITY_MIN}
                .max=${Math.min(MAX_HUMIDITY_MIN, (this.humidityMax ?? 100) - HUMIDITY_LIMIT_GAP)}
                .value=${this.humidityMin}
                @value-changed=${(e: CustomEvent<{ value: number }>) =>
                  this._fireSensorChanged("humidity_min", e.detail.value)}
              ></rs-number-field>`
            : nothing
        }
        ${
          high || low
            ? html`<p class="note">${localize("sensors.humidity_device_note", l)}</p>`
            : nothing
        }
      </section>
      ${
        high || this.dehumidifierEntity
          ? this._renderDevice("dehumidifier", inArea("dehumidifier"))
          : nothing
      }
      ${
        low || this.humidifierEntity
          ? this._renderDevice("humidifier", inArea("humidifier"))
          : nothing
      }`;
  }

  private _renderDevice(kind: DeviceKind, areaCandidates: string[]) {
    const l = this.hass.language;
    const meta = DEVICE_META[kind];
    const assigned = this._assigned(kind);
    const suggestions = areaCandidates.filter((id) => !assigned.includes(id));
    return html`<section class="group" data-kind=${kind}>
      <h4 class="group-title">
        <ha-icon .icon=${meta.icon} aria-hidden="true"></ha-icon>
        ${localize(meta.title, l)}
        <rs-info-icon .text=${localize(meta.info, l)}></rs-info-icon>
      </h4>
      <div class="rows">
        ${assigned.map((id) => this._renderAssigned(kind, id))}
        ${!assigned.length ? html`<p class="note">${localize(meta.empty, l)}</p>` : nothing}
        ${suggestions.map(
          (id) =>
            html`<rs-list-row
              clickable
              plain-icon
              icon="mdi:plus"
              .heading=${this._entityName(id)}
              .secondary=${localize(
                assigned.length ? "sensors.use_instead" : "detail.devices.add_suggestion",
                l,
              )}
              .value=${this._onOffValue(id)}
              @row-click=${() => this._add(kind, id)}
            ></rs-list-row>`,
        )}
        ${this._renderPicker(kind)}
      </div>
    </section>`;
  }

  private _renderAssigned(kind: DeviceKind, entityId: string) {
    const l = this.hass.language;
    const name = this._entityName(entityId);
    return html`<rs-list-row
      single-line
      .icon=${DEVICE_META[kind].icon}
      icon-label=${localize("detail.more_info", l)}
      .heading=${name}
      .secondary=${[entityId, this._areaIds.has(entityId) ? "" : localize("devices.other_area", l)]
        .filter(Boolean)
        .join(" · ")}
      .value=${this._onOffValue(entityId)}
      @icon-click=${() => openEntityInfo(this, entityId)}
    >
      <rs-icon-button
        slot="end"
        size="sm"
        icon="mdi:close"
        .label=${localize("common.remove_named", l, { name })}
        @click=${() => this._remove(kind)}
      ></rs-icon-button>
    </rs-list-row>`;
  }

  private _renderPicker(kind: DeviceKind) {
    const l = this.hass.language;
    const label = localize(
      this._assigned(kind).length ? "sensors.choose_other" : "sensors.choose",
      l,
    );
    if (this._pickerFor !== kind) {
      return html`<rs-list-row
        clickable
        plain-icon
        variant="primary"
        icon="mdi:magnify"
        .heading=${label}
        @row-click=${() => {
          this._pickerFor = kind;
        }}
      ></rs-list-row>`;
    }
    return html`<div class="picker">
      <ha-entity-picker
        .hass=${this.hass}
        .includeDomains=${HUMIDITY_DEVICE_DOMAINS}
        .entityFilter=${(e: { entity_id: string }) =>
          !e.entity_id.substring(e.entity_id.indexOf(".") + 1).startsWith("roommind_") &&
          !this._assigned(kind).includes(e.entity_id) &&
          this._accepts(kind, e.entity_id)}
        .value=${""}
        .autofocus=${true}
        .label=${label}
        @value-changed=${(e: CustomEvent) => {
          const id = e.detail?.value as string;
          (e.target as HTMLElement & { value: string }).value = "";
          if (id) this._add(kind, id);
        }}
      ></ha-entity-picker>
      <rs-icon-button
        size="sm"
        icon="mdi:close"
        .label=${localize("common.close", l)}
        @click=${() => {
          this._pickerFor = null;
        }}
      ></rs-icon-button>
    </div>`;
  }

  private _entityName(entityId: string): string {
    return (
      (this.hass.states[entityId]?.attributes?.friendly_name as string | undefined) || entityId
    );
  }

  /** One entity per kind: a new one replaces the old. */
  private _add(kind: DeviceKind, entityId: string) {
    this._pickerFor = null;
    this._focusKind = kind;
    this._fireSensorChanged(DEVICE_KEYS[kind], entityId);
  }

  private _remove(kind: DeviceKind) {
    this._focusKind = kind;
    this._fireSensorChanged(DEVICE_KEYS[kind], "");
  }

  private _fireSensorChanged(key: string, value: boolean | number | string | null) {
    this.dispatchEvent(
      new CustomEvent("sensor-changed", {
        detail: { key, value },
        bubbles: true,
        composed: true,
      }),
    );
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "rs-humidity-section": RsHumiditySection;
  }
}
