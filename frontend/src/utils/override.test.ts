import { describe, expect, it } from "vitest";
import type { RoomConfig } from "../types";
import { OVERRIDE_PERMANENT_H, overrideSetMessage, quickMessage } from "./override";

const room = { area_id: "kitchen", climate_mode: "auto" } as RoomConfig;

describe("quickMessage", () => {
  it("clears for the schedule choice", () => {
    expect(quickMessage(room, "schedule")).toEqual({
      type: "roommind/override/clear",
      area_id: "kitchen",
    });
  });

  it("sends end next_change without a duration", () => {
    const msg = quickMessage(room, "comfort");
    expect(msg).toMatchObject({ override_type: "boost", end: "next_change" });
    expect(msg).not.toHaveProperty("duration");
    expect(quickMessage(room, "eco")).toMatchObject({ override_type: "eco" });
  });
});

describe("overrideSetMessage", () => {
  const custom = { heat: 21, cool: 24 };

  it("keeps fixed hours as duration", () => {
    const msg = overrideSetMessage("a", "boost", 2, "auto", custom);
    expect(msg.duration).toBe(2);
    expect(msg).not.toHaveProperty("end");
  });

  it("sends 0 for permanent", () => {
    expect(overrideSetMessage("a", "boost", OVERRIDE_PERMANENT_H, "auto", custom).duration).toBe(0);
  });

  it("sends custom targets by climate mode", () => {
    const heat = overrideSetMessage("a", "custom", 1, "heat_only", custom);
    expect(heat).toMatchObject({ heat: 21 });
    expect(heat).not.toHaveProperty("cool");
  });
});
