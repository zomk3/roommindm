// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsMoldProtection } from "./rs-mold-protection";
import type { HomeAssistant } from "../types";

afterEach(() => document.body.replaceChildren());

async function card(props: Partial<RsMoldProtection>) {
  const el = new RsMoldProtection();
  el.hass = { language: "en", states: {} } as unknown as HomeAssistant;
  Object.assign(el, props);
  const changes: { key: string; value: unknown }[] = [];
  el.addEventListener("sensor-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  const rows = [...el.shadowRoot!.querySelectorAll("rs-list-row")] as unknown as {
    heading: string;
    checked?: boolean;
    value?: string;
    secondary?: string;
    dispatchEvent: (e: Event) => boolean;
  }[];
  const roomRow = rows.find((r) => r.heading === "Mold protection in this room");
  return { el, rows, roomRow, changes };
}

test("the room switch needs a humidity sensor and a global mold switch", async () => {
  expect((await card({ humiditySensor: "", moldDetectionEnabled: true })).roomRow).toBeUndefined();
  expect(
    (await card({ humiditySensor: "sensor.h", moldDetectionEnabled: false })).roomRow,
  ).toBeUndefined();
  expect(
    (await card({ humiditySensor: "sensor.h", moldPreventionEnabled: true })).roomRow,
  ).toBeDefined();
});

test("view mode shows off for a room that opted out", async () => {
  const { roomRow } = await card({
    humiditySensor: "sensor.h",
    moldDetectionEnabled: true,
    moldEnabled: false,
  });
  expect(roomRow!.value).toBe("off");
  expect(roomRow!.secondary).toBe("Mold protection off in this room");
});

test("changing the room switch sends mold_enabled", async () => {
  const { roomRow, changes } = await card({
    humiditySensor: "sensor.h",
    moldDetectionEnabled: true,
    editing: true,
    moldEnabled: true,
  });
  roomRow!.dispatchEvent(new CustomEvent("toggle-changed", { detail: false }));
  expect(changes).toEqual([{ key: "mold_enabled", value: false }]);
});

test("the intensity shows only while the room is on and prevention is on", async () => {
  const base = { humiditySensor: "sensor.h", editing: true };
  const segmented = (el: RsMoldProtection) => el.shadowRoot!.querySelector("rs-segmented");
  const on = await card({ ...base, moldPreventionEnabled: true, moldEnabled: true });
  expect(segmented(on.el)).not.toBeNull();
  const off = await card({ ...base, moldPreventionEnabled: true, moldEnabled: false });
  expect(segmented(off.el)).toBeNull();
  const noPrevention = await card({ ...base, moldDetectionEnabled: true, moldEnabled: true });
  expect(segmented(noPrevention.el)).toBeNull();
});
