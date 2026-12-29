// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSettingsTariff } from "./rs-settings-tariff";
import type { HomeAssistant, RoomConfig } from "../../types";

afterEach(() => document.body.replaceChildren());

const room = (display_name: string) =>
  ({
    display_name,
    temperature_sensor: "sensor.t",
    devices: [{ entity_id: "climate.ac", type: "ac" }],
    climate_mode: "auto",
  }) as unknown as RoomConfig;

async function page(unit = "°C") {
  const el = new RsSettingsTariff();
  el.hass = {
    language: "en",
    states: {},
    areas: {},
    config: { unit_system: { temperature: unit } },
  } as unknown as HomeAssistant;
  el.rooms = { a: room("Study"), b: room("Attic") };
  el.acMorningBoostRooms = ["a"];
  el.acTariffEnabled = true;
  const changes: unknown[] = [];
  el.addEventListener("setting-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  const root = el.shadowRoot!;
  const send = (node: Element, type: string, detail: unknown) =>
    node.dispatchEvent(new CustomEvent(type, { detail }));
  return { root, changes, send };
}

test("the page uses the shared building blocks", async () => {
  const { root } = await page();
  expect(root.querySelector("input, label, b")).toBeNull();
  expect(root.querySelectorAll("ha-textfield[type=time]")).toHaveLength(2);
});

test("times, lead and stop margin send their keys", async () => {
  const { root, changes, send } = await page();
  const [start] = [...root.querySelectorAll("ha-textfield")] as (HTMLElement & { value: string })[];
  start.value = "01:30";
  start.dispatchEvent(new Event("change"));
  const [lead, margin] = [...root.querySelectorAll("rs-stepper")];
  expect(lead).toMatchObject({ min: 5, max: 120, step: 5, unit: "min" });
  expect(margin).toMatchObject({ min: 0, max: 1, step: 0.1 });
  send(lead, "value-changed", { value: 45 });
  send(margin, "value-changed", { value: 0.4 });
  expect(changes).toEqual([
    { key: "acOffPeakStart", value: "01:30" },
    { key: "acMorningBoostMinutes", value: 45 },
    { key: "acMorningBoostStopMargin", value: 0.4 },
  ]);
});

test("the stop margin is stored in °C when shown in °F", async () => {
  const { root, changes, send } = await page("°F");
  const margin = root.querySelectorAll("rs-stepper")[1];
  send(margin, "value-changed", { value: 0.9 });
  expect((changes[0] as { value: number }).value).toBeCloseTo(0.5);
});

test("each room has a switch that adds or removes it", async () => {
  const { root, changes, send } = await page();
  const rows = [...root.querySelectorAll("rs-list-row")] as unknown as (HTMLElement & {
    heading: string;
    checked: boolean;
  })[];
  const attic = rows.find((r) => r.heading === "Attic")!;
  const study = rows.find((r) => r.heading === "Study")!;
  expect([study.checked, attic.checked]).toEqual([true, false]);
  send(attic, "toggle-changed", true);
  send(study, "toggle-changed", false);
  expect(changes).toEqual([
    { key: "acMorningBoostRooms", value: ["a", "b"] },
    { key: "acMorningBoostRooms", value: [] },
  ]);
});
