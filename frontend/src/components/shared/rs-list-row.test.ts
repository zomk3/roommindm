// @vitest-environment happy-dom
import { afterEach, expect, test } from "vitest";
import { RsListRow } from "./rs-list-row";

afterEach(() => document.body.replaceChildren());

test("a switch row names its switch for screen readers, also inside the switch's own input", async () => {
  const row = new RsListRow();
  row.switch = true;
  row.heading = "Climate control";
  document.body.append(row);
  await row.updateComplete;
  const sw = row.shadowRoot!.querySelector("ha-switch")!;
  expect(sw.getAttribute("aria-label")).toBe("Climate control");
  // ha-switch (Web Awesome) labels its inner checkbox from the slotted text
  const slotted = sw.querySelector("span.sr-only");
  expect(slotted?.textContent).toBe("Climate control");
  // ...and visually hidden: the row shows the heading already
  expect(RsListRow.elementStyles.map(String).join("\n")).toContain(".sr-only");
});
