// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSensorSection } from "./rs-sensor-section";
import type { HomeAssistant } from "../types";

afterEach(() => document.body.replaceChildren());

async function fields(editing: boolean) {
  const el = new RsSensorSection();
  el.hass = { language: "en", states: {}, entities: {}, devices: {} } as unknown as HomeAssistant;
  el.area = { area_id: "living" } as unknown as RsSensorSection["area"];
  el.windowSensors = new Set(["binary_sensor.w"]);
  el.windowOpenDelay = 30;
  el.editing = editing;
  document.body.append(el);
  await el.updateComplete;
  // Fields and rows render their texts from properties, in their own shadow roots
  return [...el.shadowRoot!.querySelectorAll("rs-number-field, rs-list-row")]
    .map((node) => {
      const n = node as unknown as { label?: string; secondary?: string };
      return `${n.label ?? ""} ${n.secondary ?? ""}`;
    })
    .join("\n");
}

test("a room sets the pause delay but no resume delay", async () => {
  const edit = await fields(true);
  expect(edit).toContain("Pause after");
  expect(edit).not.toContain("Resume after");
  expect(await fields(false)).not.toContain("Resume after");
});
