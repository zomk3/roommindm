// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsScheduleSettings } from "./rs-schedule-settings";
import type { HomeAssistant } from "../types";

afterEach(() => document.body.replaceChildren());

test("the lead field has its own Pre-heating group and shows the default as its hint", async () => {
  const el = new RsScheduleSettings();
  el.hass = { language: "en", states: {}, entities: {}, devices: {} } as unknown as HomeAssistant;
  el.schedules = [];
  el.editing = true;
  el.preheatSides = "heat" as RsScheduleSettings["preheatSides"];
  el.preheatEnabled = true;
  el.preheatMaxMinutes = null as unknown as number;
  el.effective = { preheat_max_minutes: { value: 60, source: "default" } };
  document.body.append(el);
  await el.updateComplete;
  const field = el.shadowRoot!.querySelector("rs-number-field")!;
  expect(field.closest(".group")!.querySelector(".group-title")!.textContent).toBe("Pre-heating");
  expect((field as unknown as { hint: string }).hint).toContain("60 min");
  expect(el.shadowRoot!.textContent).not.toContain("Default: 60 min");
});
