// @vitest-environment happy-dom
/// <reference types="vite/client" />
import { expect, test } from "vitest";
import { customElement } from "./define";

test("defines a new tag name", () => {
  class First extends HTMLElement {}
  customElement("rs-define-test-new")(First);
  expect(customElements.get("rs-define-test-new")).toBe(First);
});

test("a second bundle defining the same tag keeps the first class and does not throw", () => {
  class Old extends HTMLElement {}
  class New extends HTMLElement {}
  customElement("rs-define-test-twice")(Old);
  expect(() => customElement("rs-define-test-twice")(New)).not.toThrow();
  expect(customElements.get("rs-define-test-twice")).toBe(Old);
});

test("no component takes Lit's unguarded @customElement", () => {
  const sources = import.meta.glob("../**/*.ts", { query: "?raw", import: "default", eager: true });
  const unguarded = Object.entries(sources as Record<string, string>)
    .filter(([, code]) => /import\s*\{[^}]*\bcustomElement\b[^}]*\}\s*from\s*"lit/.test(code))
    .map(([path]) => path);
  expect(Object.keys(sources).length).toBeGreaterThan(50);
  expect(unguarded).toEqual([]);
});
