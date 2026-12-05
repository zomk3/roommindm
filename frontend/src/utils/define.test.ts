// @vitest-environment happy-dom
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
