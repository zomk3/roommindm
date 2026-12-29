// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSettingsSensors } from "./rs-settings-sensors";
import type { HomeAssistant } from "../../types";

afterEach(() => document.body.replaceChildren());

test("the heat pump wattage is a stepper row that sends the same key", async () => {
  const el = new RsSettingsSensors();
  el.hass = { language: "en", states: {} } as unknown as HomeAssistant;
  el.heatPumpActiveWatts = 150;
  const changes: unknown[] = [];
  el.addEventListener("setting-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  expect(el.shadowRoot!.querySelector("ha-textfield")).toBeNull();
  const stepper = el.shadowRoot!.querySelector("rs-stepper")!;
  expect(stepper).toMatchObject({ value: 150, min: 10, max: 10000, step: 10, unit: "W" });
  stepper.dispatchEvent(new CustomEvent("value-changed", { detail: { value: 300 } }));
  expect(changes).toEqual([{ key: "heatPumpActiveWatts", value: 300 }]);
});
