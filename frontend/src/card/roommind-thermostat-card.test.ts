// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RoomMindThermostatCard } from "./roommind-thermostat-card";

const room = {
  area_id: "office",
  devices: [{ entity_id: "climate.trv", type: "trv" }],
  climate_mode: "heat_only",
  climate_control_enabled: true,
  schedules: [],
  live: {
    mode: "heating",
    current_temp: 19,
    current_humidity: 46,
    heat_target: 21,
    cool_target: null,
    target_temp: 21,
    window_open: true,
    override_active: false,
  },
};

const allSections = {
  show_humidity: true,
  show_presets: true,
  show_modes: true,
  show_hints: true,
  show_duration: true,
  show_info: true,
  show_history: true,
  show_temperatures: true,
  show_covers: true,
};

async function mount(
  states: Record<string, unknown> = {},
  live: Record<string, unknown> = {},
  config: Record<string, unknown> = {},
) {
  const callWS = vi.fn(async (msg: { type: string }) =>
    msg.type === "roommind/rooms/list"
      ? {
          rooms: { office: { ...room, covers: ["cover.blind"], live: { ...room.live, ...live } } },
          climate_control_active: true,
        }
      : {},
  );
  const callService = vi.fn(async () => ({}));
  if (!customElements.get("home-assistant")) {
    customElements.define("home-assistant", class extends HTMLElement {});
  }
  await import("./roommind-thermostat-card");
  await customElements.whenDefined("roommind-thermostat-card");
  const { refreshRooms } = await import("./rooms-feed");
  const card = document.createElement("roommind-thermostat-card") as RoomMindThermostatCard;
  card.setConfig({
    type: "custom:roommind-thermostat-card",
    area: "office",
    ...allSections,
    ...config,
  });
  card.hass = {
    language: "en",
    states,
    areas: { office: { area_id: "office", name: "Office" } },
    entities: {},
    config: { unit_system: { temperature: "°C" } },
    callWS,
    callService,
  } as unknown as RoomMindThermostatCard["hass"];
  document.body.appendChild(card);
  // the feed is shared by all cards and may still hold the previous test's rooms
  await refreshRooms(true);
  await vi.waitFor(() => expect(card.shadowRoot?.querySelector("svg")).toBeTruthy());
  return { card, callWS, callService, root: card.shadowRoot! };
}

describe("roommind-thermostat-card", () => {
  afterEach(() => (document.body.innerHTML = ""));

  it("shows target, readings and the open window", async () => {
    const { root } = await mount();
    expect(root.querySelector(".big")?.textContent?.replace(/\s/g, "")).toBe("21°C.0");
    expect(root.querySelector(".reading.temp")?.textContent).toContain("19");
    expect(root.querySelector(".reading.humidity")?.textContent).toContain("46");
    expect(root.querySelector('.badges [icon="mdi:window-open-variant"]')).toBeTruthy();
  });

  it("saves a raised target as a hold until the next schedule change", async () => {
    const { card, root, callWS } = await mount();
    root.querySelector<HTMLButtonElement>(".round.plus")!.click();
    root.querySelector<HTMLButtonElement>(".round.plus")!.click();
    card.remove(); // flushes the pending change
    const sets = callWS.mock.calls.filter(([m]) => m.type === "roommind/override/set");
    expect(sets).toHaveLength(1);
    expect(sets[0][0]).toEqual({
      type: "roommind/override/set",
      area_id: "office",
      override_type: "custom",
      end: "next_change",
      heat: 22,
    });
  });

  it("shows only the dial until a section is switched on", async () => {
    const off = Object.fromEntries(Object.keys(allSections).map((k) => [k, false]));
    const { root } = await mount({}, {}, off);
    for (const selector of [".duration", ".tiles", ".hints", ".readings", "details", ".covers"]) {
      expect(root.querySelector(selector), selector).toBeNull();
    }
    expect(root.querySelector(".round.plus")).toBeTruthy();
  });

  it("compact shows the dial, readings and +/- whatever else is switched on", async () => {
    const { card, root } = await mount({}, {}, { compact: true, show_humidity: false });
    for (const selector of [".duration", ".reason", ".tiles", ".hints", "details", ".covers"]) {
      expect(root.querySelector(selector), selector).toBeNull();
    }
    expect(root.querySelector(".reading.humidity")).toBeTruthy();
    expect(root.querySelector(".round.plus")).toBeTruthy();
    expect(card.getCardSize()).toBe(6);
  });

  it("lists every room hint and the reason for the target", async () => {
    const { root } = await mount({}, { battery: [{ name: "TRV", state: "low", level: 8 }] });
    const hints = root.querySelector(".hints")!.textContent!;
    expect(hints).toContain("TRV");
    expect(hints).toContain("Window");
    expect(root.querySelector(".reason")?.textContent).toContain("schedule");
  });

  it("applies the chosen duration to comfort and to a dialed target", async () => {
    const { card, root, callWS } = await mount();
    root.querySelector<HTMLButtonElement>('.duration [data-hours="2"]')!.click();
    await card.updateComplete;
    root.querySelector<HTMLButtonElement>(".tile.comfort")!.click();
    await vi.waitFor(() =>
      expect(callWS).toHaveBeenCalledWith(
        expect.objectContaining({ override_type: "boost", duration: 2 }),
      ),
    );
  });

  it("holds the current target as custom from the quick choice row", async () => {
    const { root, callWS } = await mount();
    root.querySelector<HTMLButtonElement>(".presets .tile.custom")!.click();
    await vi.waitFor(() =>
      expect(callWS).toHaveBeenCalledWith({
        type: "roommind/override/set",
        area_id: "office",
        override_type: "custom",
        end: "next_change",
        heat: 21,
      }),
    );
  });

  it("saves an edited comfort temperature", async () => {
    const { card, root, callWS } = await mount();
    root.querySelector<HTMLButtonElement>('[data-key="comfortHeat"] .up')!.click();
    card.remove();
    expect(callWS).toHaveBeenCalledWith(
      expect.objectContaining({ type: "roommind/rooms/save", comfort_heat: 21.5 }),
    );
  });

  it("shows the cover and resumes its automation", async () => {
    const { root, callWS } = await mount({}, { blind_position: 40, cover_auto_paused: true });
    expect(root.querySelector(".covers")?.textContent).toContain("40");
    root.querySelector<HTMLButtonElement>(".resume")!.click();
    expect(callWS).toHaveBeenCalledWith({
      type: "roommind/covers/clear_override",
      area_id: "office",
    });
  });

  it("offers the global switches only when asked to", async () => {
    const states = { "switch.roommind_vacation": { state: "off", attributes: {} } };
    expect((await mount(states)).root.querySelector(".global")).toBeNull();
    document.body.innerHTML = "";
    const { root, callService } = await mount(states, {}, { show_global: true });
    root.querySelector<HTMLButtonElement>(".global button")!.click();
    expect(callService).toHaveBeenCalledWith("switch", "turn_on", {
      entity_id: "switch.roommind_vacation",
    });
  });

  it("switches the room off through its climate entity", async () => {
    const { root, callService } = await mount({
      "climate.roommind_office": { state: "heat", attributes: { temperature: 21 } },
    });
    root.querySelector<HTMLButtonElement>(".tile.power")!.click();
    expect(callService).toHaveBeenCalledWith("climate", "turn_off", {
      entity_id: "climate.roommind_office",
    });
  });
});
