/**
 * RoomMind – dashboard card entry point.
 *
 * Bundled on its own into roommind-card.js, which the integration loads on every
 * dashboard. It must not import panel components: both bundles would define the
 * same custom elements and the second one would fail to load.
 */
import "./card/roommind-room-card";
import "./card/roommind-thermostat-card";
import { localize, uiLanguage } from "./utils/localize";

interface CustomCardEntry {
  type: string;
  name: string;
  description: string;
  preview?: boolean;
  documentationURL?: string;
}

const w = window as unknown as { customCards?: CustomCardEntry[] };
w.customCards = w.customCards ?? [];
// Getters: HA is not connected yet when this runs, the card picker reads them later.
for (const [type, key] of [
  ["roommind-room-card", "roomcard"],
  ["roommind-thermostat-card", "roomcard.thermostat"],
] as const) {
  if (w.customCards.some((c) => c.type === type)) continue;
  w.customCards.push({
    type,
    get name() {
      return localize(`${key}.name`, uiLanguage());
    },
    get description() {
      return localize(`${key}.description`, uiLanguage());
    },
    preview: true,
    documentationURL: "https://github.com/snazzybean/roommind#dashboard-card",
  });
}
