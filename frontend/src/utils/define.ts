/**
 * customElement – drop-in for Lit's `@customElement` decorator that skips a tag name already
 * in the registry instead of throwing.
 *
 * After an update, Home Assistant loads the new panel bundle (new `?v=` URL) into a tab that
 * still holds the old one. Lit's decorator then throws "the name … has already been used with
 * this registry" at the first element and the rest of the bundle does not run. Keeping the
 * first definition lets the bundle finish; a reload brings in the new classes.
 */
export const customElement =
  (tagName: string) =>
  (target: CustomElementConstructor): void => {
    if (!customElements.get(tagName)) customElements.define(tagName, target);
  };
