// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSettingsControl } from "./rs-settings-control";
import type { HomeAssistant } from "../../types";

afterEach(() => document.body.replaceChildren());

test("the close delay is a stepper row under Window that sends only itself", async () => {
  const el = new RsSettingsControl();
  el.hass = { language: "en", states: {} } as unknown as HomeAssistant;
  el.windowCloseDelay = 120;
  const changes: unknown[] = [];
  el.addEventListener("setting-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  const row = [...el.shadowRoot!.querySelectorAll("rs-list-row")].find(
    (r) => (r as unknown as { heading: string }).heading === "Resume after an open window",
  )!;
  expect(row.closest(".settings-section")!.querySelector(".section-title")!.textContent).toBe(
    "Window",
  );
  const stepper = row.querySelector("rs-stepper")! as unknown as {
    value: number;
    step: number;
    unit: string;
    dispatchEvent(e: Event): void;
  };
  expect(stepper).toMatchObject({ value: 120, step: 30, unit: "s" });
  stepper.dispatchEvent(new CustomEvent("value-changed", { detail: { value: 300 } }));
  expect(changes).toEqual([{ key: "windowCloseDelay", value: 300 }]);
});
