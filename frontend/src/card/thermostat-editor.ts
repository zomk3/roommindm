/**
 * The thermostat card's visual editor. Its own element instead of `getConfigForm`, so the
 * section switches can disappear while the compact card ignores them.
 */
import { LitElement, html, nothing } from "lit";
import { property, state } from "lit/decorators.js";
import type { HomeAssistant } from "../types";
import { localize, type TranslationKey } from "../utils/localize";
import type { ThermostatCardConfig } from "./roommind-thermostat-card";

const SECTIONS = [
  "show_humidity",
  "show_presets",
  "show_modes",
  "show_hints",
  "show_duration",
  "show_info",
  "show_history",
  "show_temperatures",
  "show_covers",
  "show_global",
];

export function editorSchema(compact: boolean, language: string) {
  return [
    { name: "area", required: true, selector: { area: {} } },
    { name: "name", selector: { text: {} } },
    { name: "compact", selector: { boolean: {} } },
    ...(compact
      ? []
      : [
          {
            type: "expandable",
            name: "",
            flatten: true,
            title: localize("roomcard.editor.content", language),
            schema: SECTIONS.map((name) => ({ name, selector: { boolean: {} } })),
          },
        ]),
  ];
}

export class RoomMindThermostatCardEditor extends LitElement {
  @property({ attribute: false }) public hass!: HomeAssistant;
  @state() private _config?: ThermostatCardConfig;

  public setConfig(config: ThermostatCardConfig): void {
    this._config = config;
  }

  render() {
    if (!this._config || !this.hass) return nothing;
    return html`<ha-form
      .hass=${this.hass}
      .data=${this._config}
      .schema=${editorSchema(!!this._config.compact, this.hass.language)}
      .computeLabel=${(field: { name: string }) =>
        localize(`roomcard.editor.${field.name}` as TranslationKey, this.hass.language)}
      @value-changed=${this._changed}
    ></ha-form>`;
  }

  private _changed(e: CustomEvent<{ value: ThermostatCardConfig }>): void {
    e.stopPropagation();
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        bubbles: true,
        composed: true,
        detail: { config: e.detail.value },
      }),
    );
  }
}
