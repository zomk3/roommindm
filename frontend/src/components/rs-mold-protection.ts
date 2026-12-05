/**
 * rs-mold-protection – a room's mold protection: the room's own switch and intensity, prevention
 * heating, the airing hint and the dehumidifier.
 *
 * Lives in the room's own "Mold protection" card. The dehumidifier device and its tank sensor
 * are chosen under Devices, the humidity sensor under Sensors.
 */
import { LitElement, html, css, nothing } from "lit";
import { property } from "lit/decorators.js";
import { customElement } from "../utils/define";
import type { EffectiveSource, HomeAssistant } from "../types";
import { localize } from "../utils/localize";
import { MOLD_INTENSITIES, moldIntensityLabel } from "../utils/mold";
import { tokens } from "../styles/tokens";
import "./shared/rs-field";
import "./shared/rs-info-icon";
import "./shared/rs-list-row";
import "./shared/rs-number-field";
import "./shared/rs-segmented";

@customElement("rs-mold-protection")
export class RsMoldProtection extends LitElement {
  @property({ attribute: false }) public hass!: HomeAssistant;
  @property({ type: Boolean }) public editing = false;
  @property({ type: String }) public humiditySensor = "";
  /** The airing hint needs one: without it RoomMind cannot see the airing it asks for. */
  @property({ type: Boolean }) public hasWindowSensor = false;
  @property({ type: String }) public dehumidifierEntity = "";
  @property({ type: Boolean }) public dehumidifierEnabled = false;
  @property({ type: Number }) public dehumidifierLower = 50;
  /** The room's upper humidity limit (`effective.dehumidifier_upper`); edited under Humidity, read-only here. */
  @property({ type: Number }) public dehumidifierUpper = 60;
  /** Where `dehumidifierUpper` comes from: the room's limit or the built-in default. */
  @property({ type: String }) public dehumidifierUpperSource: EffectiveSource = "room";
  @property({ type: Boolean }) public moldPreventionHeating = true;
  @property({ type: Boolean }) public ventilationHintEnabled = true;
  /** Global mold switches; the room's own switch and intensity only show while one is on. */
  @property({ type: Boolean }) public moldDetectionEnabled = false;
  @property({ type: Boolean }) public moldPreventionEnabled = false;
  @property({ type: String }) public moldPreventionIntensityGlobal = "medium";
  @property({ type: Boolean }) public moldEnabled = true;
  /** Room override of the prevention intensity; null = the room follows the global intensity. */
  @property({ attribute: false }) public moldPreventionIntensity: string | null = null;

  static styles = [
    tokens,
    css`
      :host {
        display: block;
      }
      .bounds {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: var(--rs-space-4);
        margin-top: var(--rs-space-3);
      }
      @media (max-width: 420px) {
        .bounds {
          grid-template-columns: 1fr;
        }
      }
    `,
  ];

  render() {
    const l = this.hass.language;
    return this.editing ? this._renderEdit(l) : this._renderView(l);
  }

  /** The room's own switch shows only with a humidity sensor and a global mold switch on. */
  private _roomSwitchShown(): boolean {
    return !!this.humiditySensor && (this.moldDetectionEnabled || this.moldPreventionEnabled);
  }

  private _intensityLabel(intensity: string, l: string): string {
    return moldIntensityLabel(intensity, this.hass, l);
  }

  private _renderView(l: string) {
    const name =
      (this.hass.states[this.dehumidifierEntity]?.attributes?.friendly_name as string) ||
      this.dehumidifierEntity;
    return html`
      ${this._roomSwitchShown() ? this._renderRoomSwitchView(l) : nothing}
      <rs-list-row
        clickable
        chevron
        icon="mdi:shield-check"
        .heading=${localize("mold.room_heating_title", l)}
        .value=${localize(this.moldPreventionHeating ? "common.on" : "common.off", l)}
        @row-click=${this._fireEdit}
      ></rs-list-row>
      ${
        this.humiditySensor
          ? html`<rs-list-row
              clickable
              chevron
              icon="mdi:window-open-variant"
              .heading=${localize("mold.room_ventilation_title", l)}
              .secondary=${this.ventilationHintEnabled ? `≥ ${this.dehumidifierUpper} %` : ""}
              .value=${localize(this.ventilationHintEnabled ? "common.on" : "common.off", l)}
              @row-click=${this._fireEdit}
            ></rs-list-row>`
          : nothing
      }
      ${
        this.dehumidifierEntity
          ? html`<rs-list-row
              clickable
              chevron
              icon=${this.dehumidifierEnabled ? "mdi:air-humidifier" : "mdi:air-humidifier-off"}
              .heading=${localize("dehumidifier.enabled", l)}
              .secondary=${
                this.dehumidifierEnabled
                  ? `${name} · ${this.dehumidifierLower}–${this.dehumidifierUpper} %`
                  : ""
              }
              .value=${localize(this.dehumidifierEnabled ? "common.on" : "common.off", l)}
              @row-click=${this._fireEdit}
            ></rs-list-row>`
          : nothing
      }
    `;
  }

  /** Room switch in view mode; its secondary line tells off or the room's intensity. */
  private _renderRoomSwitchView(l: string) {
    const secondary = !this.moldEnabled
      ? localize("mold.room_off_view", l)
      : this.moldPreventionEnabled && this.moldPreventionIntensity
        ? localize("mold.room_intensity_view", l, {
            intensity: this._intensityLabel(this.moldPreventionIntensity, l),
          })
        : "";
    return html`<rs-list-row
      clickable
      chevron
      icon="mdi:water-percent"
      .heading=${localize("mold.room_enabled", l)}
      .secondary=${secondary}
      .value=${localize(this.moldEnabled ? "common.on" : "common.off", l)}
      @row-click=${this._fireEdit}
    ></rs-list-row>`;
  }

  /** Room switch and its intensity in edit mode; the intensity only while prevention is on. */
  private _renderRoomSwitchEdit(l: string) {
    const options = [
      {
        value: "global",
        label: localize("mold.room_intensity_global", l, {
          intensity: this._intensityLabel(this.moldPreventionIntensityGlobal, l),
        }),
      },
      ...MOLD_INTENSITIES.map((v) => ({ value: v, label: this._intensityLabel(v, l) })),
    ];
    return html`
      <rs-list-row
        switch
        wrap
        icon="mdi:water-percent"
        .heading=${localize("mold.room_enabled", l)}
        .checked=${this.moldEnabled}
        @toggle-changed=${(e: CustomEvent<boolean>) => {
          e.stopPropagation();
          this._fire("mold_enabled", e.detail);
        }}
      >
        <rs-info-icon slot="end" .text=${localize("mold.room_enabled_hint", l)}></rs-info-icon>
      </rs-list-row>
      ${
        this.moldEnabled && this.moldPreventionEnabled
          ? html`<rs-field .label=${localize("mold.room_intensity", l)}>
              <rs-segmented
                wrap
                .label=${localize("mold.room_intensity", l)}
                .options=${options}
                .value=${this.moldPreventionIntensity || "global"}
                @value-changed=${(e: CustomEvent<{ value: string }>) => {
                  const v = e.detail.value === "global" ? null : e.detail.value;
                  if (e.detail.value && v !== this.moldPreventionIntensity)
                    this._fire("mold_prevention_intensity", v);
                }}
              ></rs-segmented>
            </rs-field>`
          : nothing
      }
    `;
  }

  private _renderEdit(l: string) {
    const dehumidifierReady = !!this.dehumidifierEntity && !!this.humiditySensor;
    const ventilationReady = !!this.humiditySensor && this.hasWindowSensor;
    return html`
      ${this._roomSwitchShown() ? this._renderRoomSwitchEdit(l) : nothing}
      <rs-list-row
        switch
        wrap
        icon="mdi:shield-check"
        .heading=${localize("mold.room_heating_title", l)}
        .secondary=${localize("mold.room_heating_hint", l)}
        .checked=${this.moldPreventionHeating}
        @toggle-changed=${(e: CustomEvent<boolean>) => {
          e.stopPropagation();
          this._fire("mold_prevention_heating", e.detail);
        }}
      ></rs-list-row>
      <rs-list-row
        switch
        wrap
        icon="mdi:window-open-variant"
        .heading=${localize("mold.room_ventilation_title", l)}
        .secondary=${localize(
          ventilationReady ? "mold.room_ventilation_hint" : "mold.room_ventilation_requires",
          l,
        )}
        .checked=${this.ventilationHintEnabled && ventilationReady}
        .disabled=${!ventilationReady}
        @toggle-changed=${(e: CustomEvent<boolean>) => {
          e.stopPropagation();
          this._fire("ventilation_hint_enabled", e.detail);
        }}
      ></rs-list-row>
      <rs-list-row
        switch
        wrap
        icon="mdi:air-humidifier"
        .heading=${localize("dehumidifier.enabled", l)}
        .secondary=${localize(dehumidifierReady ? "dehumidifier.hint" : "dehumidifier.requires", l)}
        .checked=${this.dehumidifierEnabled}
        .disabled=${!dehumidifierReady}
        @toggle-changed=${(e: CustomEvent<boolean>) => {
          e.stopPropagation();
          this._fire("dehumidifier_enabled", e.detail);
        }}
      >
        <rs-info-icon slot="end" .text=${localize("dehumidifier.enabled_info", l)}></rs-info-icon>
      </rs-list-row>
      ${
        this.dehumidifierEnabled || (this.ventilationHintEnabled && this.humiditySensor)
          ? html`<rs-list-row
                icon="mdi:water-percent"
                wrap
                .heading=${localize(
                  this.dehumidifierEnabled ? "dehumidifier.upper" : "mold.room_ventilation_upper",
                  l,
                )}
                .secondary=${localize(
                  this.dehumidifierUpperSource === "room"
                    ? "dehumidifier.upper_hint"
                    : "dehumidifier.upper_hint_default",
                  l,
                )}
                .value=${`${this.dehumidifierUpper} %`}
              ></rs-list-row>
              ${
                this.dehumidifierEnabled
                  ? html`<div class="bounds">
                      <rs-number-field
                        .label=${localize("dehumidifier.lower", l)}
                        suffix="%"
                        .min=${1}
                        .max=${this.dehumidifierUpper - 1}
                        .step=${1}
                        .value=${this.dehumidifierLower}
                        @value-changed=${(e: CustomEvent<{ value: number }>) =>
                          this._fire("dehumidifier_lower_bound", e.detail.value)}
                      ></rs-number-field>
                    </div>`
                  : nothing
              }`
          : nothing
      }
    `;
  }

  private _fireEdit(e: Event) {
    e.stopPropagation();
    this.dispatchEvent(new CustomEvent("edit-click", { bubbles: true, composed: true }));
  }

  private _fire(key: string, value: boolean | number | string | null) {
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
    "rs-mold-protection": RsMoldProtection;
  }
}
