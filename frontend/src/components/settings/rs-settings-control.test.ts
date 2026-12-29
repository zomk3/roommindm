// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsSettingsControl } from "./rs-settings-control";
import type { HomeAssistant } from "../../types";

afterEach(() => document.body.replaceChildren());

test("the close delay shows the stored value and sends only itself", async () => {
  const el = new RsSettingsControl();
  el.hass = { language: "en", states: {} } as unknown as HomeAssistant;
  el.windowCloseDelay = 120;
  const changes: unknown[] = [];
  el.addEventListener("setting-changed", (e) => changes.push((e as CustomEvent).detail));
  document.body.append(el);
  await el.updateComplete;
  const field = el.shadowRoot!.querySelector("rs-number-field[data-key=window-close-delay]")!;
  expect((field as unknown as { value: number }).value).toBe(120);
  field.dispatchEvent(new CustomEvent("value-changed", { detail: { value: 300 } }));
  expect(changes).toEqual([{ key: "windowCloseDelay", value: 300 }]);
});
