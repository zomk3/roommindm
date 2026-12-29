import { html, css, nothing } from "lit";
import { property } from "lit/decorators.js";
import { customElement } from "../../utils/define";
import type { HomeAssistant, RoomConfig } from "../../types";
import { localize } from "../../utils/localize";
import { numberRow } from "../shared/number-row";
import { RsSettingsBase } from "./rs-settings-base";

@customElement("rs-settings-tariff")
export class RsSettingsTariff extends RsSettingsBase {
  @property({ attribute: false }) public hass!: HomeAssistant;
  @property({ attribute: false }) public rooms: Record<string, RoomConfig> = {};
  @property({ type: Boolean }) public acTariffEnabled = false;
  @property({ type: String }) public acOffPeakStart = "00:00";
  @property({ type: String }) public acOffPeakEnd = "05:00";
  @property({ type: Boolean }) public acMorningBoostEnabled = false;
  @property({ type: Number }) public acMorningBoostMinutes = 30;
  @property({ type: Number }) public acMorningBoostStopMargin = 0.2;
  @property({ attribute: false }) public acMorningBoostRooms: string[] = [];
  private _t(key: string) {
    return localize(`tariff.${key}` as Parameters<typeof localize>[0], this.hass.language);
  }
  render() {
    const eligible = Object.entries(this.rooms).filter(
      ([, room]) =>
        !room.is_outdoor &&
        room.temperature_sensor &&
        (room.devices?.some((d) => d.type === "ac") || room.acs?.length) &&
        room.climate_mode !== "cool_only",
    );
    return html`
      <div class="settings-section first">
        <rs-list-row
          switch
          wrap
          .heading=${this._t("lockout")}
          .secondary=${this._t("lockout_hint")}
          .checked=${this.acTariffEnabled}
          @toggle-changed=${(e: CustomEvent<boolean>) => this._fire("acTariffEnabled", e.detail)}
        ></rs-list-row>
      </div>
      <div class="settings-section">
        <div class="threshold-grid">
          ${this._timeField("acOffPeakStart", this.acOffPeakStart, "start")}
          ${this._timeField("acOffPeakEnd", this.acOffPeakEnd, "end")}
        </div>
        <p class="note">${this._t("utc_hint")}</p>
      </div>
      <div class="settings-section">
        <rs-list-row
          switch
          wrap
          .heading=${this._t("boost")}
          .secondary=${this._t("boost_hint")}
          .checked=${this.acMorningBoostEnabled}
          .disabled=${!this.acTariffEnabled}
          @toggle-changed=${(e: CustomEvent<boolean>) => this._fire("acMorningBoostEnabled", e.detail)}
        ></rs-list-row>
        ${numberRow({
          hass: this.hass,
          label: this._t("lead"),
          unit: "min",
          min: 5,
          max: 120,
          step: 5,
          value: this.acMorningBoostMinutes,
          onChange: (v) => this._fire("acMorningBoostMinutes", v),
        })}
        ${numberRow({
          hass: this.hass,
          kind: "temperature-delta",
          label: this._t("stop_margin"),
          info: this._t("stop_margin_hint"),
          min: 0,
          max: 1,
          step: 0.1,
          value: this.acMorningBoostStopMargin,
          onChange: (v) => this._fire("acMorningBoostStopMargin", v),
        })}
        <p class="note">${this._t("hold_hint")}</p>
      </div>
      <div class="settings-section">
        <h3 class="section-title">${this._t("rooms")}</h3>
        ${eligible.map(
          ([id, room]) =>
            html`<rs-list-row
              switch
              wrap
              .heading=${room.display_name || this.hass.areas?.[id]?.name || id}
              .checked=${this.acMorningBoostRooms.includes(id)}
              @toggle-changed=${(e: CustomEvent<boolean>) => this._toggleRoom(id, e.detail)}
            ></rs-list-row>`,
        )}
        ${!eligible.length ? html`<p class="note">${this._t("no_rooms")}</p>` : nothing}
      </div>
    `;
  }

  private _timeField(key: string, value: string, label: string) {
    return html`<ha-textfield
      type="time"
      .label=${this._t(label)}
      .value=${value}
      @change=${(e: Event) => {
        const v = (e.target as HTMLInputElement).value;
        if (v) this._fire(key, v);
      }}
    ></ha-textfield>`;
  }

  private _toggleRoom(areaId: string, on: boolean) {
    const others = this.acMorningBoostRooms.filter((a) => a !== areaId);
    this._fire("acMorningBoostRooms", on ? [...others, areaId] : others);
  }

  static styles = [
    RsSettingsBase.settingsBaseStyles,
    css`
      ha-textfield {
        width: 100%;
      }
    `,
  ];
}
