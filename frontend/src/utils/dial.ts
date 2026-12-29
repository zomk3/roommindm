/** Geometry of the thermostat card's round dial: a 270° arc, open at the bottom. */

export const DIAL_START = 135;
export const DIAL_SWEEP = 270;
export const DIAL_CENTER = 150;
export const DIAL_RADIUS = 122;

const clamp = (v: number, min: number, max: number) => Math.min(Math.max(v, min), max);

/** SVG angle (degrees clockwise from the positive x axis) of a value. */
export function valueToAngle(value: number, min: number, max: number): number {
  return DIAL_START + ((clamp(value, min, max) - min) / (max - min)) * DIAL_SWEEP;
}

/** Value under a pointer at `dx`/`dy` from the dial's center. */
export function angleToValue(
  dx: number,
  dy: number,
  min: number,
  max: number,
  step: number,
): number {
  let rel = ((Math.atan2(dy, dx) * 180) / Math.PI - DIAL_START + 720) % 360;
  if (rel > DIAL_SWEEP) rel = rel > DIAL_SWEEP + (360 - DIAL_SWEEP) / 2 ? 0 : DIAL_SWEEP;
  const raw = min + (rel / DIAL_SWEEP) * (max - min);
  return clamp(Math.round(raw / step) * step, min, max);
}

export function dialPoint(angle: number): { x: number; y: number } {
  const rad = (angle * Math.PI) / 180;
  return {
    x: DIAL_CENTER + DIAL_RADIUS * Math.cos(rad),
    y: DIAL_CENTER + DIAL_RADIUS * Math.sin(rad),
  };
}

export function arcPath(from: number, to: number): string {
  const a = dialPoint(from);
  const b = dialPoint(to);
  const large = to - from > 180 ? 1 : 0;
  return `M ${a.x.toFixed(2)} ${a.y.toFixed(2)} A ${DIAL_RADIUS} ${DIAL_RADIUS} 0 ${large} 1 ${b.x.toFixed(2)} ${b.y.toFixed(2)}`;
}
