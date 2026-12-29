import { describe, expect, it } from "vitest";
import { DIAL_SWEEP, angleToValue, arcPath, valueToAngle } from "./dial";

describe("dial", () => {
  it("maps the range onto the sweep", () => {
    expect(valueToAngle(5, 5, 35)).toBe(135);
    expect(valueToAngle(35, 5, 35)).toBe(135 + DIAL_SWEEP);
    expect(valueToAngle(99, 5, 35)).toBe(135 + DIAL_SWEEP);
  });

  it("reads a pointer position back, snapped to the step", () => {
    // straight up is the middle of the sweep
    expect(angleToValue(0, -1, 5, 35, 0.5)).toBe(20);
    expect(angleToValue(-1, 0, 5, 35, 0.5)).toBe(10);
  });

  it("clamps a pointer in the bottom gap to the nearer end", () => {
    expect(angleToValue(-0.1, 1, 5, 35, 0.5)).toBe(5);
    expect(angleToValue(0.1, 1, 5, 35, 0.5)).toBe(35);
  });

  it("uses the large arc only beyond half a turn", () => {
    expect(arcPath(135, 225)).toContain(" 0 0 1 ");
    expect(arcPath(135, 405)).toContain(" 0 1 1 ");
  });
});
