import type { EffectiveMap, EffectiveSource } from "../types";
import { localize, type TranslationKey } from "./localize";

const HINT_KEYS: Partial<Record<EffectiveSource, TranslationKey>> = {
  global: "provenance.global",
  default: "provenance.default",
  eco: "provenance.eco",
};

/**
 * Small secondary text for a setting the room does not set itself ("Inherited from settings:
 * Medium"). Empty for the room's own value and when the backend sent no `effective` (older backend).
 */
export function provenanceHint(
  effective: EffectiveMap | undefined,
  key: string,
  valueText: string,
  language: string,
): string {
  const source = effective?.[key]?.source;
  const hintKey = source ? HINT_KEYS[source] : undefined;
  return hintKey ? localize(hintKey, language, { value: valueText }) : "";
}

/** Effective value of `key` from the backend, `fallback` while the backend sent none. */
export function effectiveValue<T>(
  effective: EffectiveMap | undefined,
  key: string,
  fallback: T,
): T {
  const entry = effective?.[key];
  return entry && entry.value != null ? (entry.value as T) : fallback;
}
