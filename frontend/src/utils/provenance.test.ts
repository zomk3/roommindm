import { describe, expect, test } from "vitest";
import type { EffectiveMap } from "../types";
import { effectiveValue, provenanceHint } from "./provenance";

const eff: EffectiveMap = {
  a: { value: "medium", source: "global" },
  b: { value: 60, source: "default" },
  c: { value: 18, source: "eco" },
  d: { value: 30, source: "room" },
};

describe("provenanceHint", () => {
  test("names the source of an inherited value", () => {
    expect(provenanceHint(eff, "a", "Medium", "en")).toBe("Inherited from settings: Medium");
    expect(provenanceHint(eff, "b", "60 min", "en")).toBe("Default: 60 min");
    expect(provenanceHint(eff, "c", "18 °C", "en")).toBe("Follows eco: 18 °C");
  });

  test("is translated", () => {
    expect(provenanceHint(eff, "a", "Mittel", "de")).toContain("Mittel");
    expect(provenanceHint(eff, "a", "Mittel", "de")).not.toBe(
      provenanceHint(eff, "a", "Mittel", "en"),
    );
  });

  test("is empty for the room's own value, unknown keys and an older backend", () => {
    expect(provenanceHint(eff, "d", "30", "en")).toBe("");
    expect(provenanceHint(eff, "zzz", "x", "en")).toBe("");
    expect(provenanceHint(undefined, "a", "x", "en")).toBe("");
  });
});

describe("effectiveValue", () => {
  test("uses the backend value, else the fallback", () => {
    expect(effectiveValue(eff, "b", 1)).toBe(60);
    expect(effectiveValue(eff, "zzz", 1)).toBe(1);
    expect(effectiveValue(undefined, "b", 1)).toBe(1);
  });
});
