// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSettingsMold } from "./rs-settings-mold";
import type { HomeAssistant } from "../../types";

afterEach(() => document.body.replaceChildren());

test("the dehumidifier times are stepper rows with their old keys and limits", async () => {
  const el = new RsSettingsMold();
  el.hass = { language: "en", states: {} } as unknown as HomeAssistant;
  const changes: unknown[] = [];
  el.addEventListener("setting-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  expect(el.shadowRoot!.querySelector("rs-number-field")).toBeNull();
  const steppers = [...el.shadowRoot!.querySelectorAll("rs-stepper")].filter(
    (s) => (s as unknown as { unit: string }).unit === "min" && !("kind" in s.dataset),
  ) as unknown as (HTMLElement & { label: string; max: number; step: number })[];
  const times = steppers.filter((s) => [120, 60].includes(s.max) && s.step === 1);
  expect(times.map((s) => s.max)).toEqual([120, 60, 60]);
  times[1].dispatchEvent(new CustomEvent("value-changed", { detail: { value: 20 } }));
  expect(changes).toEqual([{ key: "dehumidifierMinOnMinutes", value: 20 }]);
});
