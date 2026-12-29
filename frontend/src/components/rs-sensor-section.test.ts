// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSensorSection } from "./rs-sensor-section";
import type { HomeAssistant } from "../types";

afterEach(() => document.body.replaceChildren());

async function view(windowCloseDelay: number | null) {
  const el = new RsSensorSection();
  el.hass = { language: "en", states: {}, entities: {}, devices: {} } as unknown as HomeAssistant;
  el.windowSensors = new Set(["binary_sensor.w"]);
  el.windowCloseDelay = windowCloseDelay;
  el.effective = {
    window_close_delay: { value: windowCloseDelay ?? 300, source: "global" },
  };
  document.body.append(el);
  await el.updateComplete;
  // The rows render their texts from properties, in their own shadow roots
  return [...el.shadowRoot!.querySelectorAll("rs-list-row")]
    .map((row) => {
      const r = row as unknown as { heading?: string; secondary?: string };
      return `${r.heading ?? ""} ${r.secondary ?? ""}`;
    })
    .join("\n");
}

test("a room without its own close delay shows the inherited one", async () => {
  expect(await view(null)).toContain("300 s");
});

test("a room's own close delay wins", async () => {
  expect(await view(60)).toContain("60 s");
});
