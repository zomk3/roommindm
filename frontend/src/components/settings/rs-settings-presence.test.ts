// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSettingsPresence } from "./rs-settings-presence";
import type { HomeAssistant } from "../../types";

afterEach(() => document.body.replaceChildren());

async function panel(mode: "keep" | "pause" | "end") {
  const el = new RsSettingsPresence();
  el.hass = { language: "en", states: {} } as unknown as HomeAssistant;
  el.presenceEnabled = true;
  el.presenceOverride = mode;
  const changes: { key: string; value: unknown }[] = [];
  el.addEventListener("setting-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  const segmented = [...el.shadowRoot!.querySelectorAll("rs-segmented")].find((s) =>
    (s as unknown as { options: { value: string }[] }).options.some((o) => o.value === "pause"),
  )!;
  return { segmented, changes };
}

test("shows the stored mode", async () => {
  const { segmented } = await panel("end");
  expect((segmented as unknown as { value: string }).value).toBe("end");
});

test("choosing a mode sends only presenceOverride", async () => {
  const { segmented, changes } = await panel("keep");
  segmented.dispatchEvent(new CustomEvent("value-changed", { detail: { value: "pause" } }));
  expect(changes).toEqual([{ key: "presenceOverride", value: "pause" }]);
});

test("choosing the current mode sends nothing", async () => {
  const { segmented, changes } = await panel("pause");
  segmented.dispatchEvent(new CustomEvent("value-changed", { detail: { value: "pause" } }));
  expect(changes).toEqual([]);
});
