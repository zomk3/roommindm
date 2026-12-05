// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsHumiditySection } from "./rs-humidity-section";
import type { HomeAssistant } from "../types";

afterEach(() => document.body.replaceChildren());

async function section(props: Partial<RsHumiditySection>) {
  const el = new RsHumiditySection();
  el.hass = { language: "en", states: {}, entities: {}, devices: {} } as unknown as HomeAssistant;
  el.area = { area_id: "a", name: "A" } as RsHumiditySection["area"];
  Object.assign(el, props);
  const changes: { key: string; value: unknown }[] = [];
  el.addEventListener("sensor-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  const rows = [...el.shadowRoot!.querySelectorAll("rs-list-row")] as unknown as {
    heading: string;
    secondary?: string;
    value?: string;
    dispatchEvent: (e: Event) => boolean;
  }[];
  return { el, rows, changes };
}

test("without a humidity sensor only a hint shows", async () => {
  const { rows } = await section({ editing: true });
  expect(rows.map((r) => r.heading)).toEqual(["Needs a humidity sensor (Sensors card)"]);
});

test("view mode shows the limits and where the humidity is", async () => {
  const { rows } = await section({ humiditySensor: "sensor.h", humidityMax: 60, humidityMin: 40 });
  expect(rows[0].heading).toBe("Humidity control");
  expect(rows[0].secondary).toContain("60");
  expect(rows[0].secondary).toContain("40");
});

test("the limit field shows only while its switch is on", async () => {
  const field = (el: RsHumiditySection) => el.shadowRoot!.querySelectorAll("rs-number-field");
  const off = await section({ humiditySensor: "sensor.h", editing: true });
  expect(field(off.el)).toHaveLength(0);
  const on = await section({ humiditySensor: "sensor.h", editing: true, humidityMax: 60 });
  expect(field(on.el)).toHaveLength(1);
});

test("the upper switch sends humidity_max, off sends null", async () => {
  const { rows, changes } = await section({
    humiditySensor: "sensor.h",
    editing: true,
    humidityMax: 60,
  });
  const upper = rows[0];
  upper.dispatchEvent(new CustomEvent("toggle-changed", { detail: false }));
  expect(changes).toEqual([{ key: "humidity_max", value: null }]);
});

test("a changed limit sends humidity_max", async () => {
  const { el, changes } = await section({
    humiditySensor: "sensor.h",
    editing: true,
    humidityMax: 60,
  });
  el.shadowRoot!.querySelector("rs-number-field")!.dispatchEvent(
    new CustomEvent("value-changed", { detail: { value: 65 } }),
  );
  expect(changes).toEqual([{ key: "humidity_max", value: 65 }]);
});
