/**
 * rs-badge – Small pill badge (e.g. "Beta") for page headers. A `hint` opens in the shared
 * tooltip (the badge becomes a focusable button).
 */
import { LitElement, html, css } from "lit";
import { property } from "lit/decorators.js";
import { customElement } from "../../utils/define";
import "./rs-tooltip";

@customElement("rs-badge")
export class RsBadge extends LitElement {
  @property({ type: String }) public label = "";
  @property({ type: String }) public hint = "";

  static styles = css`
    :host {
      display: inline-block;
    }

    .badge {
      font-size: var(--ha-font-size-xs, 10px);
      font-weight: 600;
      color: var(--rs-accent-text, var(--primary-color));
      background: color-mix(in srgb, var(--primary-color) 12%, transparent);
      padding: 2px 6px;
      border-radius: 4px;
      letter-spacing: 0.5px;
      text-transform: uppercase;
      cursor: default;
    }

    button.badge {
      border: none;
      font-family: inherit;
      line-height: inherit;
      cursor: help;
      position: relative;
    }

    /* Hit area of at least 24 px high (WCAG 2.5.8) without growing the pill */
    button.badge::before {
      content: "";
      position: absolute;
      inset: -5px 0;
    }

    button.badge:focus-visible {
      outline: 2px solid var(--primary-color);
      outline-offset: 1px;
    }
  `;

  render() {
    if (!this.hint) return html`<span class="badge">${this.label}</span>`;
    return html`<rs-tooltip .text=${this.hint}>
      <button type="button" class="badge" aria-label=${`${this.label}: ${this.hint}`}>
        ${this.label}
      </button>
    </rs-tooltip>`;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "rs-badge": RsBadge;
  }
}
