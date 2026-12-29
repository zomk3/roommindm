// @vitest-environment happy-dom
import { describe, expect, it, vi } from "vitest";
import { RoomMindThermostatCardEditor, editorSchema } from "./thermostat-editor";

const names = (compact: boolean) => editorSchema(compact, "en").map((f) => f.name);

describe("thermostat card editor", () => {
  it("leaves out the section switches while compact is on", () => {
    expect(names(true)).toEqual(["area", "name", "compact"]);
  });

  it("groups the section switches in one flat expandable", () => {
    const group = editorSchema(false, "en")[3] as {
      type: string;
      flatten: boolean;
      title: string;
      schema: { name: string }[];
    };
    // flat: the switches stay top-level keys of the card config
    expect(group).toMatchObject({ type: "expandable", flatten: true, title: "Content" });
    expect(group.schema.map((f) => f.name)).toEqual(
      expect.arrayContaining(["show_humidity", "show_covers", "show_global"]),
    );
  });

  it("hands every change on to the dashboard, keeping the stored switches", async () => {
    customElements.define("test-editor", RoomMindThermostatCardEditor);
    const editor = document.createElement("test-editor") as RoomMindThermostatCardEditor;
    editor.hass = { language: "en" } as RoomMindThermostatCardEditor["hass"];
    const config = { type: "custom:roommind-thermostat-card", area: "a", show_modes: true };
    editor.setConfig(config);
    const changed = vi.fn();
    editor.addEventListener("config-changed", (e) => changed((e as CustomEvent).detail.config));
    document.body.appendChild(editor);
    await editor.updateComplete;
    editor
      .shadowRoot!.querySelector("ha-form")!
      .dispatchEvent(
        new CustomEvent("value-changed", { detail: { value: { ...config, compact: true } } }),
      );
    expect(changed).toHaveBeenCalledWith({ ...config, compact: true });
  });
});
