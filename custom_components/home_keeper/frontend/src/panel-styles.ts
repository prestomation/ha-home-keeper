/**
 * The panel's stylesheet — one `<style>` block, adopted whole by `_render` into the
 * shadow root. It is pure text with a single interpolation (`TASK_CARD_INLINE_CHIPS`,
 * declared here because the chip-overflow rules are written in terms of it), so it
 * lives in its own module rather than as 1,300 lines wedged between the panel's
 * imports and its class.
 */

import { LATER_DATES_STYLES } from './defer-dialogs';
import { DIALOG_CSS } from './dialogs';

/** How many descriptive chips a list row shows beside the task name before the rest
 *  collapse into a "+n". Two keeps the title line readable at any width; the hidden
 *  chips stay in the DOM (and on the task's detail page) rather than being dropped.
 *  Declared above STYLES because the stylesheet interpolates it. */
export const TASK_CARD_INLINE_CHIPS = 2;

export const STYLES = `
  /* ── Design tokens ─────────────────────────────────────────────────────────
     One vocabulary for every surface, so the panel reads as a single system
     rather than a pile of independently-styled sections.

     Every token resolves to a Home Assistant theme variable, or to a color-mix
     off one. Nothing here is a literal color: the design comp was drawn in HA's
     default *light* palette, and hard-coding those hexes would break dark mode
     and every custom theme. The soft/line variants exist because HA publishes a
     semantic color but no tint of it, and a 12%-over-surface mix reads the same
     way in both themes (in dark, the surface it mixes into is dark, so the tint
     darkens with it instead of glowing).

     --hk-tap is the WCAG 2.5.5 minimum touch target, used by the controls that
     shrink on desktop but must stay thumb-sized on a phone. */
  :host {
    --hk-accent: var(--primary-color);
    --hk-accent-fg: var(--text-primary-color, #fff);
    --hk-accent-soft: color-mix(in srgb, var(--primary-color) 12%, var(--card-background-color, #fff));
    --hk-accent-line: color-mix(in srgb, var(--primary-color) 45%, transparent);
    --hk-accent-ink: color-mix(in srgb, var(--primary-color) 58%, var(--primary-text-color));
    --hk-danger: var(--error-color, #db4437);
    --hk-danger-soft: color-mix(in srgb, var(--error-color, #db4437) 12%, var(--card-background-color, #fff));
    --hk-danger-ink: color-mix(in srgb, var(--error-color, #db4437) 58%, var(--primary-text-color));
    --hk-warn: var(--warning-color, #ffa600);
    --hk-warn-soft: color-mix(in srgb, var(--warning-color, #ffa600) 14%, var(--card-background-color, #fff));
    --hk-warn-ink: color-mix(in srgb, var(--warning-color, #ffa600) 58%, var(--primary-text-color));
    --hk-ok: var(--success-color, #43a047);
    --hk-ok-soft: color-mix(in srgb, var(--success-color, #43a047) 14%, var(--card-background-color, #fff));
    --hk-ok-ink: color-mix(in srgb, var(--success-color, #43a047) 58%, var(--primary-text-color));
    --hk-surface: var(--card-background-color, #fff);
    --hk-page: var(--secondary-background-color);
    --hk-line: var(--divider-color);
    --hk-line-soft: color-mix(in srgb, var(--divider-color) 55%, transparent);
    --hk-ink: var(--primary-text-color);
    --hk-ink-2: var(--secondary-text-color);
    --hk-r-card: 12px;
    --hk-r-row: 10px;
    --hk-r-btn: 8px;
    --hk-r-pill: 999px;
    --hk-tap: 44px;
    /* The fixed tracks a wide list row is built on — see the rails block below. They
       are the tuning knob: widen --hk-chip-col and fewer chips truncate, at the cost
       of the name column beside it. */
    --hk-name-col: 356px;
    --hk-chip-col: 224px;
    /* mdi:open-in-new, as a mask so it takes the chip's own ink in both themes. */
    --hk-ext-mark: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3m-2 16H5V5h7V3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7h-2v7Z'/%3E%3C/svg%3E");
    --hk-status-col: 148px;
    /* An appliance row buys no action column, so it spends the width on its chips
       and lets them wrap inside the track instead of clipping: the rail still lines
       up and nothing an appliance says about itself is lost. */
    --hk-chip-col-wide: 300px;
    --hk-shadow-card: 0 1px 3px rgba(0,0,0,.08);
    --hk-shadow-float: 0 4px 18px rgba(0,0,0,.16);
    /* The page behind the cards, for the task list bar that stays over it (#488). */
    --hk-bg: var(--primary-background-color);
    /* Behind a modal sheet: Home Assistant's own dialog scrim. */
    --hk-scrim: var(--mdc-dialog-scrim-color, rgba(0, 0, 0, 0.32));
    display: block;
  }

  /* An uppercase micro-label above a group of related controls. The comp uses
     this on every board — form sections, list group headers, callout captions —
     so it is one class rather than five near-identical rules. */
  .hk-eyebrow {
    font-size: 0.69rem; font-weight: 700; letter-spacing: 0.09em;
    text-transform: uppercase; color: var(--hk-ink-2);
  }
  .hk-eyebrow.accent { color: var(--hk-accent-ink); }

  /* Fields that only exist because of a choice made above them, indented behind a
     rule so the dependency is visible rather than implied by ordering. Used by the
     task form's recurrence fields and by Settings -> problem-sensor exclusions. */
  .hk-indent { display: flex; gap: 14px; }
  .hk-indent::before {
    content: ''; flex: none; width: 3px; border-radius: 2px;
    background: var(--hk-accent-line);
  }
  .hk-indent-body { flex: 1; min-width: 0; }
  .hk-indent-head { margin-bottom: 10px; display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
  .hk-indent-note { font-size: 0.78rem; color: var(--hk-ink-2); }

  .hk-toolbar {
    display: flex; align-items: center; gap: 12px; height: 56px;
    padding: 0 16px;
    background: var(--app-header-background-color, var(--primary-color));
    color: var(--app-header-text-color, var(--text-primary-color, #fff));
    --mdc-icon-button-size: 40px;
    box-shadow: var(--ha-card-box-shadow, 0 2px 2px rgba(0,0,0,.1));
  }
  .hk-toolbar-title { font-size: 1.25rem; font-weight: 400; flex: 1; }
  /* The shell is the page's max-width container so the drawer can be a flex sibling
     of the content column rather than an overlay on top of it.

     Wider than the old 920px: a filter row, a list and a 472px drawer side by side
     do not fit in 920. The Settings column caps itself lower (820px) because long
     prose is what it holds. */
  .hk-shell { display: flex; align-items: flex-start; max-width: 1200px; margin: 0 auto; }
  .hk-wrap { padding: 16px; flex: 1 1 auto; min-width: 0; }

  /* ── Edit drawer ───────────────────────────────────────────────────────────
     Sticky, not fixed: sticky is positioned by its own scroll container, so it
     survives whatever transformed or contained ancestor Home Assistant wraps a
     custom panel in — the same reason the confirm scrim is appended to the body
     rather than positioned from in here.

     An empty drawer takes no space at all, so a closed one cannot leave a gutter
     down the side of the list.

     The column and the sticky panel are two elements on purpose: the column
     stretches to the shell's full height so it reads as a column all the way down a
     long list, while the panel inside it is what sticks. Making the column itself
     sticky would size it to the viewport, leaving a bare gap beside everything
     below the fold. */
  /* A closed drawer is removed from the layout outright rather than collapsed to
     zero width: a zero-width box still carries a sticky, scrollable child, which is
     enough to take part in sizing the page. */
  .hk-drawer { display: none; }
  .hk-drawer[data-open] {
    display: block; flex: 0 0 auto; align-self: stretch;
    width: clamp(340px, 40vw, 472px);
    border-left: 1px solid var(--hk-line);
    background: var(--hk-surface);
    box-shadow: -8px 0 24px color-mix(in srgb, var(--hk-ink) 12%, transparent);
  }
  .hk-drawer-sticky {
    position: sticky; top: 0; max-height: 100vh;
    display: flex; flex-direction: column;
    overflow-y: auto; overscroll-behavior: contain;
  }
  .hk-drawer ha-card.hk-form-card {
    margin: 0; border: 0; border-radius: 0;
    --ha-card-box-shadow: none; --ha-card-border-width: 0;
    display: flex; flex-direction: column; min-height: 100%;
  }
  /* The drawer's own header stays put while the form scrolls under it, so Save is
     always one tap away however long the form is. */
  .hk-drawer-head {
    position: sticky; top: 0; z-index: 2;
    display: flex; align-items: center; gap: 10px;
    padding: 10px 14px; border-bottom: 1px solid var(--hk-line);
    background: var(--hk-surface);
  }
  .hk-drawer-close { flex: none; --mdc-icon-button-size: 40px; color: var(--hk-ink-2); }
  .hk-drawer-titles { flex: 1; min-width: 0; }
  .hk-drawer-title {
    font-size: 1rem; font-weight: 500; display: flex; align-items: center; gap: 6px;
  }
  .hk-drawer-sub {
    font-size: 0.78rem; color: var(--hk-ink-2); margin-top: 1px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .hk-drawer-head ha-button { flex: none; }
  /* Destructive and navigational actions, as far from Save as the drawer allows. */
  .hk-drawer-foot {
    margin-top: auto; display: flex; align-items: center; gap: 8px;
    padding: 10px 14px; border-top: 1px solid var(--hk-line);
    position: sticky; bottom: 0; z-index: 2; background: var(--hk-surface);
  }
  .hk-drawer-foot-spacer { flex: 1; }
  /* With the drawer open the list recedes, except the row being edited — which is
     the point of editing beside the list rather than on top of it.

     The recession is *only* visual. Everything stays clickable: with the old inline
     form open the whole list was live, so disabling it here would take away marking
     another task done, opening another row, and collapsing a group — a regression
     dressed up as a redesign. Clicking away discards an open form, but it did that
     before this change too, and quietly fixing it is not a restyle's job.

     The dimming is applied per element rather than to the whole column: opacity
     creates a stacking context, so a fully-opaque child of a faded parent is still
     faded — the edited row could never have been exempted that way.

     A detail page is exempt from all of it. There the drawer edits the one thing the
     page is about, and the page is the context for the edit — its history, its notes,
     its parts. Dimming it would be dimming the reason the form is open here. */
  .hk-shell-drawer .hk-wrap:not([data-detail]) > *:not(#hk-list),
  .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list > ha-alert,
  .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list .hk-group-head,
  .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list .hk-board-head,
  .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list ha-card:not(.hk-editing) {
    opacity: 0.72;
  }
  /* .hk-editing lights the row the drawer is editing while the rest of the list
     recedes. It is staged, not live: the class is only ever set when the drawer edits
     an existing object from a *list*, and today the only way into the drawer is
     .d-edit on an object's own page — so no list ever has a lit row, and neither this
     rule nor _mountDrawerForm's scrollIntoView fires. Kept deliberately: a row-level
     Edit affordance would make all of it live at once. Don't delete it as dead code
     without deciding against that first. */
  .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list ha-card.hk-editing {
    border: 2px solid var(--hk-accent);
    --ha-card-border-radius: var(--hk-r-row);
    box-shadow: 0 2px 12px color-mix(in srgb, var(--hk-accent) 28%, transparent);
  }
  /* An appliance is read beside its list, and the form is a third column the shell
     has no room for. The list steps aside for as long as the form is open — the same
     move it makes below 1000px, where there was never room for it either.

     Only where the drawer is a column: below 1150px it is a sheet over the whole
     page, so there is nothing to make room for, and this would hide the list for a
     narrow reader who closes the sheet. Stated as a min-width rather than undone in
     the sheet query, because "no third column to fit" is what the rule is about. */
  @media (min-width: 1151px) {
    .hk-shell-drawer .hk-wrap[data-detail="asset"] .hk-master,
    .hk-shell-drawer .hk-wrap[data-detail="asset"] .hk-master-controls { display: none; }
  }
  ha-tab-group { margin-bottom: 16px; }
  ha-card.hk-card { margin-bottom: 12px; position: relative; }
  /* Compact by default: a list is scanned, and the padding a card wore was the
     difference between eight rows on a screen and twelve. The row's grammar (name,
     meta, chips, status, action) is unchanged — only the air around it. */
  .hk-card-row {
    display: flex; align-items: center; gap: 12px; padding: 9px 12px;
  }
  .hk-card-row .grow { flex: 1; min-width: 0; }
  .hk-name {
    font-weight: 500; display: flex; align-items: center; gap: 8px;
    flex-wrap: wrap;
  }
  .hk-meta { color: var(--hk-ink-2); font-size: 0.82rem; margin-top: 1px; }
  /* A finished one-off is struck through and faded wherever it appears. Group by
     Status tucked it into a collapsed section, but every other grouping left it
     mid-list looking like work still to do — and which grouping you chose should not
     change what appears to be in your active list. Faded per element rather than on
     the row: opacity on the card would make a stacking context and drag the status
     pill and the chips down with it. */
  .hk-card.hk-task-done .hk-name { text-decoration: line-through; opacity: 0.62; }
  .hk-card.hk-task-done .hk-meta { opacity: 0.62; }
  .hk-card-actions { display: flex; align-items: center; gap: 4px; }
  /* Any action the panel greys out rather than hides — a completion-blocked Done on a
     synced problem sensor, a Duplicate on a task Home Keeper doesn't own. The inner
     ha-button is natively disabled (greyed), and the wrapping span stays clickable so
     a tap can explain why. */
  .done-blocked-wrap, .hk-blocked-wrap { cursor: pointer; display: inline-flex; }
  .done-blocked-wrap ha-button, .hk-blocked-wrap ha-button { pointer-events: none; }
  /* Soft-tinted rather than solid: an overdue row already carries a red rule down its
     left edge, and a solid red block beside it read as an alarm on every line. The
     dark-red-on-pale-red pairing keeps the contrast while letting the row's own
     primary action stay the loudest thing in it. */
  ha-assist-chip.hk-overdue {
    --ha-assist-chip-container-color: var(--hk-danger-soft);
    --ha-assist-chip-filled-container-color: var(--hk-danger-soft);
    --md-assist-chip-label-text-color: var(--hk-danger-ink);
    --ha-assist-chip-label-text-color: var(--hk-danger-ink);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  /* "Managed by X" and "Auto-synced" carry no rule at all: they take the stock
     outlined chip, the same as the device chip beside them. They were a solid fill
     the same weight as "Add task", which put the loudest thing in a task row on the
     one piece of it you cannot act on — the eye reached the integration's name before
     the task's. The integration's own icon carries the identity instead, which
     _managedChip already renders. Filled white-on-mid-tone also measured 3.08:1. */
  /* Soft container, ink label — the same pairing the overdue chip uses. White on
     amber measured 1.96:1 and white on grey 1.88:1: not marginal, unreadable. */
  ha-assist-chip.hk-orphaned {
    --ha-assist-chip-container-color: var(--hk-warn-soft);
    --ha-assist-chip-filled-container-color: var(--hk-warn-soft);
    --md-assist-chip-label-text-color: var(--hk-warn-ink);
    --ha-assist-chip-label-text-color: var(--hk-warn-ink);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  /* Shopping reads in the warn family too — the same soft/ink pairing, because a
     buy reminder is a nudge rather than a fault. It is deliberately *not* the
     danger red the overdue chip uses: telling the two apart at a glance is the
     whole reason this chip exists. */
  ha-assist-chip.hk-shopping {
    --ha-assist-chip-container-color: var(--hk-warn-soft);
    --ha-assist-chip-filled-container-color: var(--hk-warn-soft);
    --md-assist-chip-label-text-color: var(--hk-warn-ink);
    --ha-assist-chip-label-text-color: var(--hk-warn-ink);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  /* Off is not a fault and not a nudge, so the disabled chip stays out of the warn
     and danger families entirely: the page ground with muted ink, which is what the
     neutral rule further down already gives every uncoloured status chip. Only the
     label colour is set here, so the chip reads as switched off rather than as
     something needing attention. */
  ha-assist-chip.hk-disabled {
    --md-assist-chip-label-text-color: var(--hk-ink-2);
    --ha-assist-chip-label-text-color: var(--hk-ink-2);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  /* Counting is neutral news, so the counted chip reads in the accent family rather
     than the warn one the shopping chip uses: "17 of 25 wears" is progress, not a
     nudge and not a fault. It goes solid (ok, then warn at the target) only once the
     count is reached, which is the moment the replacement task actually arms. */
  ha-assist-chip.hk-counted {
    --ha-assist-chip-container-color: var(--hk-accent-soft);
    --ha-assist-chip-filled-container-color: var(--hk-accent-soft);
    --md-assist-chip-label-text-color: var(--hk-accent-ink);
    --ha-assist-chip-label-text-color: var(--hk-accent-ink);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  ha-assist-chip.hk-counted-full {
    --ha-assist-chip-container-color: var(--hk-warn-soft);
    --ha-assist-chip-filled-container-color: var(--hk-warn-soft);
    --md-assist-chip-label-text-color: var(--hk-warn-ink);
    --ha-assist-chip-label-text-color: var(--hk-warn-ink);
  }
  /* The meter on an appliance's part row: the same bar the detail page's usage task
     draws, at list scale.

     An explicit width and flex:none, exactly as .hk-meter.hk-part-meter above does,
     because this sits inside .hk-part-cell — a wrapping flex row. A block with no
     basis there shrinks to its content, and its only child sizes itself as a
     percentage of that, so the bar computed to zero width and rendered invisible
     while the chip beside it read correctly. (No backticks in here: this whole
     sheet is a template literal, and one would end it.) */
  .hk-use-meter {
    width: 120px;
    flex: none;
    height: 5px;
    border-radius: 999px;
    background: var(--hk-line);
    overflow: hidden;
  }
  .hk-use-meter > span {
    display: block;
    height: 100%;
    border-radius: 999px;
    background: var(--hk-accent);
  }
  .hk-use-meter.full > span { background: var(--hk-warn-ink); }
  ha-assist-chip.hk-archived {
    --ha-assist-chip-container-color: var(--hk-page);
    --ha-assist-chip-filled-container-color: var(--hk-page);
    --md-assist-chip-label-text-color: var(--hk-ink-2);
    --ha-assist-chip-label-text-color: var(--hk-ink-2);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
  }
  .hk-chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; }
  /* A list row's chips sit a size under the page's: the appliance list reads as
     compactly as the task list does. */
  .hk-card-row .hk-chips { margin-top: 4px; }
  .hk-card-row .hk-chips ha-assist-chip { --ha-assist-chip-container-height: 24px; --md-assist-chip-container-height: 24px; }
  .hk-task-chip-link { display: contents; }
  ha-assist-chip.hk-device-chip, ha-assist-chip.hk-part-chip { cursor: pointer; }
  /* A device chip has two destinations — the appliance page inside the panel, or the
     device's own Home Assistant page — and which one it is depends on the surface it
     sits on. The chips that *leave* the panel carry this mark, so a user knows before
     the click rather than after it. A wrapper, not a sibling element: wireLists
     recounts the "+n" label from the child count of .hk-chips-inline, so one chip has
     to stay one child of it. Not display:contents either — a box is what the mark is
     drawn on. */
  .hk-chip-ext { display: inline-flex; align-items: center; position: relative; }
  .hk-chip-ext::after {
    content: ''; flex: none; width: 11px; height: 11px;
    margin-left: 3px; background: var(--hk-ink-2); opacity: 0.75;
    -webkit-mask: var(--hk-ext-mark) center / contain no-repeat;
    mask: var(--hk-ext-mark) center / contain no-repeat;
  }
  .hk-managed-prompt {
    font-size: 0.85rem; color: var(--secondary-text-color);
    background: var(--secondary-background-color);
    border-radius: 6px; padding: 8px 12px; margin-top: 8px;
  }
  .hk-managed-info {
    font-size: 0.8rem; color: var(--secondary-text-color);
    margin-top: 4px; font-style: italic; align-self: center;
  }
  /* On a row it stands where a Done would, so it is held to a button's width and
     wraps rather than widening the action column past every other row's. */
  .hk-card-row .hk-managed-info { max-width: 96px; margin-top: 0; line-height: 1.25; }
  .hk-dev-img {
    width: 18px; height: 18px; object-fit: contain; border-radius: 3px;
    --mdc-icon-size: 18px;
  }
  /* Small inline glyph carried in an assist-chip's icon slot / inline labels. */
  .hk-chip-ic { width: 16px; height: 16px; --mdc-icon-size: 16px; color: inherit; }
  /* A completion-blocked task shows a muted "Clears automatically" caption in the
     card's action slot instead of a dead greyed-out button. */
  .hk-auto-clear {
    display: inline-flex; align-items: center; gap: 4px; padding: 0 8px;
    font-size: 0.85rem; font-style: italic; color: var(--secondary-text-color);
    cursor: help;
  }
  /* The orphan banner's action is a long label in a narrow slot, which flex was
     shrinking until "Remove orphaned tasks" wrapped onto three lines. The label
     can't be shortened (it is translated in 17 locales), so stop the shrink. */
  .hk-orphan-banner ha-button { min-width: max-content; flex: none; }
  /* The view-only banner above the appliance list (#444). The phone rules show the
     short text in place of the long one. */
  .hk-view-only-banner { display: block; margin-bottom: 16px; }
  .hk-view-only-short { display: none; }
  /* The card that replaces the Settings sections for a user who is not an admin. */
  .hk-admin-only { max-width: 640px; }
  .hk-admin-only .hk-settings-intro:last-child { margin-bottom: 0; }
  .hk-admin-only-ic { color: var(--hk-ink-2); --mdc-icon-size: 22px; }
  /* First-run orientation banner above the task list (dismissible, persisted). */
  .hk-intro {
    border: 1px solid var(--divider-color);
    border-radius: 12px; padding: 16px; margin-bottom: 16px;
    background: var(--card-background-color);
  }
  .hk-intro-head { display: flex; align-items: center; gap: 8px; }
  .hk-intro-head .hk-form-title { flex: 1; margin-bottom: 0; }
  .hk-store-host { color: var(--secondary-text-color); font-size: 0.85rem; margin-inline-start: 6px; }
  .hk-intro-body { color: var(--secondary-text-color); font-size: 0.9rem; margin: 8px 0; }
  .hk-intro ul { margin: 8px 0 12px; padding-inline-start: 20px; }
  .hk-intro li { color: var(--secondary-text-color); font-size: 0.9rem; margin: 4px 0; line-height: 1.4; }
  /* Spend totals above the task list (#460). 1 toggle button per total; they wrap,
     so a phone shows 2 or 3 to a row. The open total lists its records below. */
  .hk-spend {
    border: 1px solid var(--divider-color);
    border-radius: 12px; padding: 12px 16px; margin-bottom: 16px;
    background: var(--card-background-color);
  }
  .hk-spend-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; margin-bottom: 8px; }
  .hk-spend-heading { font-weight: 500; }
  .hk-spend-help { color: var(--secondary-text-color); font-size: 0.85rem; }
  .hk-spend-totals {
    display: grid; gap: 8px;
    grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  }
  .hk-spend-total {
    font: inherit; color: inherit; text-align: start; cursor: pointer;
    display: flex; flex-direction: column; gap: 2px; min-height: 44px;
    padding: 10px 12px; border-radius: 10px;
    border: 2px solid var(--divider-color);
    background: var(--card-background-color);
  }
  .hk-spend-total:hover { border-color: var(--primary-color); }
  .hk-spend-total.open { border-color: var(--primary-color); background: var(--secondary-background-color); }
  .hk-spend-total:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .hk-spend-label, .hk-spend-count { color: var(--secondary-text-color); font-size: 0.85rem; }
  .hk-spend-value { font-size: 1.3rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .hk-spend-records { margin-top: 12px; border-top: 1px solid var(--divider-color); padding-top: 8px; }
  .hk-spend-records-head { font-weight: 500; margin-bottom: 4px; }
  .hk-spend-list { list-style: none; margin: 0; padding: 0; }
  .hk-spend-row {
    display: grid; align-items: baseline; gap: 2px 12px; padding: 8px 0;
    grid-template-columns: 7.5em minmax(0, 1fr) auto auto;
    border-bottom: 1px solid var(--divider-color);
  }
  .hk-spend-row:last-child { border-bottom: none; }
  .hk-spend-date, .hk-spend-who { color: var(--secondary-text-color); font-size: 0.9rem; }
  .hk-spend-task { color: var(--primary-color); overflow-wrap: anywhere; }
  .hk-spend-tag {
    grid-column: 2; font-size: 0.75rem; color: var(--secondary-text-color);
  }
  .hk-spend-cost { text-align: end; font-variant-numeric: tabular-nums; font-weight: 500; }
  .hk-spend-empty { color: var(--secondary-text-color); font-size: 0.9rem; padding: 8px 0; }
  @media (max-width: 700px) {
    .hk-spend-totals { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .hk-spend-row { grid-template-columns: minmax(0, 1fr) auto; }
    .hk-spend-date { grid-column: 1; grid-row: 2; }
    .hk-spend-task { grid-column: 1; grid-row: 1; }
    .hk-spend-cost { grid-column: 2; grid-row: 1; }
    .hk-spend-who { grid-column: 2; grid-row: 2; text-align: end; }
    .hk-spend-tag { grid-column: 1; grid-row: 3; }
  }
  /* The compact strip above the task list (#488): the heading and the totals on 1
     line, each total a label and a value. The open total lists its records under it,
     at full width. A phone hides it and shows the spend button in the list bar. */
  .hk-spend-compact {
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; padding: 6px 8px 6px 14px;
  }
  .hk-spend-compact .hk-spend-totals { display: flex; flex-wrap: wrap; gap: 4px; }
  .hk-spend-compact .hk-spend-total {
    flex-direction: row; align-items: baseline; gap: 6px; min-height: 36px;
    padding: 6px 10px; border-width: 1px; border-color: transparent;
  }
  .hk-spend-compact .hk-spend-total:hover { border-color: var(--hk-line); }
  .hk-spend-compact .hk-spend-total.open { border-color: var(--hk-accent); }
  .hk-spend-compact .hk-spend-value { font-size: 0.95rem; }
  .hk-spend-compact .hk-spend-records { flex: 1 1 100%; margin-top: 4px; }

  /* The spend sheet (#488): the full strip, from the bottom of the screen, over a
     scrim. Only the spend button of a phone opens it. The panel makes the page under
     it inert and closes it on Escape. */
  .hk-spend-scrim { position: fixed; inset: 0; z-index: 7; background: var(--hk-scrim); }
  .hk-spend-sheet {
    position: fixed; inset-inline: 0; bottom: 0; z-index: 8;
    max-height: 85dvh; overflow-y: auto; overscroll-behavior: contain;
    padding: 6px 16px max(20px, env(safe-area-inset-bottom));
    border-radius: 22px 22px 0 0; border-top: 1px solid var(--hk-line);
    background: var(--hk-surface); color: var(--hk-ink);
    box-shadow: 0 -8px 32px color-mix(in srgb, var(--hk-ink) 26%, transparent);
  }
  .hk-spend-sheet:focus { outline: none; }
  .hk-spend-sheet::before {
    content: ''; display: block; width: 36px; height: 4px; border-radius: 2px;
    margin: 4px auto 6px; background: var(--hk-line);
  }
  .hk-spend-sheet-head { display: flex; align-items: center; gap: 8px; }
  .hk-spend-sheet-title { flex: 1; margin: 0; font-size: 1.1rem; font-weight: 500; }
  .hk-spend-sheet-close {
    appearance: none; border: 0; background: transparent; color: var(--hk-ink-2); cursor: pointer;
    width: var(--hk-tap); height: var(--hk-tap); border-radius: 50%;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .hk-spend-sheet-close:hover { background: var(--hk-page); }
  .hk-spend-sheet-close:focus-visible { outline: 2px solid var(--hk-accent); }
  .hk-spend-sheet .hk-spend { border: 0; padding: 0; margin: 0; background: transparent; }
  .hk-spend-sheet .hk-spend-heading { display: none; }

  /* Preset suggestions above the task list: the same card as the intro, with one
     tile per preset. Two tiles side by side where they fit, one per row on a phone. */
  .hk-preset-nudge {
    border: 1px solid var(--divider-color);
    border-radius: 12px; padding: 12px 12px 8px 16px; margin-bottom: 16px;
    background: var(--card-background-color);
  }
  .hk-preset-nudge-head { display: flex; align-items: center; gap: 8px; }
  .hk-preset-nudge-head .hk-form-title { flex: 1; margin-bottom: 0; }
  .hk-preset-nudge-body { color: var(--secondary-text-color); font-size: 0.9rem; margin: 4px 0 10px; }
  .hk-preset-nudge-list {
    list-style: none; margin: 0; padding: 0; display: grid; gap: 8px;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 300px), 1fr));
  }
  .hk-preset-nudge-row {
    display: flex; align-items: center; gap: 12px; min-width: 0;
    padding: 8px 8px 8px 12px; border: 1px solid var(--divider-color); border-radius: 10px;
  }
  .hk-preset-nudge-icon {
    flex: none; width: 36px; height: 36px; border-radius: 10px;
    display: inline-flex; align-items: center; justify-content: center;
    background: var(--hk-accent-soft); color: var(--hk-accent-ink);
  }
  .hk-preset-nudge-text { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .hk-preset-nudge-name { font-weight: 500; }
  .hk-preset-nudge-count { color: var(--secondary-text-color); font-size: 0.85rem; }
  .hk-preset-nudge-setup { flex: none; }
  .hk-preset-nudge-actions {
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 16px; margin-top: 6px;
    margin-inline-start: -8px;
  }
  .hk-preset-nudge-all {
    display: inline-flex; align-items: center; min-height: var(--hk-tap); padding: 0 8px;
    color: var(--secondary-text-color); font-size: 0.9rem; font-weight: 500;
    text-decoration: none;
  }
  .hk-preset-nudge-all:hover, .hk-preset-nudge-all:focus-visible {
    color: var(--primary-color); text-decoration: underline;
  }
  /* Collapsible advanced sections in the appliance editor (native <details>). */
  details.hk-collapsible { margin: 0; }
  details.hk-collapsible > summary {
    list-style: none; cursor: pointer; display: flex; align-items: center; gap: 6px;
  }
  details.hk-collapsible > summary::-webkit-details-marker { display: none; }
  details.hk-collapsible > summary .hk-section { margin-bottom: 0; flex: 1; }
  details.hk-collapsible > summary .hk-section-chevron { transition: transform 0.15s; }
  details.hk-collapsible[open] > summary .hk-section-chevron { transform: rotate(180deg); }
  .hk-form-card { margin-bottom: 16px; }
  .hk-form-inner { padding: 16px; }
  /* A heading between two runs of fields. ha-form renders its own rows and has no
     slot between them, so each section is its own form and these sit in the gaps. */
  .hk-form-section { margin: 20px 0 6px; }
  /* One active-season window: its number on the left, Remove on the right, and
     Add another season under the last one — a list the user edits, so the heading
     row carries the controls that change its length. */
  /* Each window is boxed so its Remove is visibly its own: with several windows in
     a row, an unboxed Remove reads as "remove a season" rather than "remove this
     one". */
  .hk-season-window {
    border: 1px solid var(--divider-color, #e0e0e0);
    border-radius: var(--hk-r-md, 12px);
    padding: 4px 12px 12px;
    margin: 10px 0;
  }
  .hk-season-window .hk-form-section:first-child { margin-top: 8px; }
  .hk-season-switch { display: block; margin-top: 14px; }
  .hk-season-head {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
  }
  .hk-season-head ha-button {
    --ha-button-height: 28px;
    --mdc-typography-button-font-size: 0.75rem;
  }
  .hk-season-add { margin-top: 6px; --mdc-typography-button-font-size: 0.8rem; }
  .hk-form-section:first-child { margin-top: 4px; }
  #hk-task-form .hk-indent { margin: 8px 0 4px; }
  #hk-task-form ha-form { display: block; }
  .hk-form-title {
    font-size: 1.1rem; font-weight: 500; margin-bottom: 8px;
    display: flex; align-items: center; gap: 6px;
  }
  .hk-form-help {
    color: var(--secondary-text-color); line-height: 0;
    --mdc-icon-size: 20px;
  }
  .hk-form-help:hover { color: var(--primary-color); }
  .hk-settings-intro {
    color: var(--hk-ink-2); font-size: 0.9rem;
    margin-bottom: 16px; line-height: 1.4;
  }
  /* What this section is currently set to, stated under its name so the page can be
     read without opening anything. */
  .hk-settings-value {
    color: var(--hk-ink); font-size: 0.88rem; margin: 2px 0 8px;
  }
  /* The Shopping list card's preview: the lines as the synced list will show them,
     drawn as a plain to-do list so it reads as "the other app", not as a form. */
  .hk-shopping-preview {
    margin-top: 12px; border: 1px solid var(--hk-line);
    border-radius: 8px; overflow: hidden;
  }
  .hk-shopping-preview-head {
    padding: 8px 12px; font-size: 0.78rem; font-weight: 500;
    letter-spacing: 0.04em; text-transform: uppercase; color: var(--hk-ink-2);
    background: var(--secondary-background-color);
    border-bottom: 1px solid var(--hk-line);
  }
  .hk-shopping-preview-row {
    display: flex; align-items: flex-start; gap: 12px; padding: 8px 12px;
    border-bottom: 1px solid var(--hk-line);
  }
  .hk-shopping-preview-row:last-child { border-bottom: 0; }
  .hk-shopping-preview-box {
    flex: none; width: 14px; height: 14px; margin-top: 3px;
    border: 2px solid var(--hk-ink-2); border-radius: 3px;
  }
  .hk-shopping-preview-title { font-size: 0.92rem; color: var(--hk-ink); }
  .hk-shopping-preview-desc { font-size: 0.8rem; color: var(--hk-ink-2); }

  /* ── Settings: anchor rail beside the sections ─────────────────────────────
     Settings is a long page, and the questions people bring to it ("is the mirror
     on? do I have notifications?") are answered by the rail rather than by
     scrolling. It sticks; the column beside it scrolls with the page. */
  .hk-settings-layout { display: flex; align-items: flex-start; gap: 28px; }
  .hk-settings-rail {
    flex: 0 0 228px; position: sticky; top: 8px;
    display: flex; flex-direction: column; gap: 2px;
    max-height: calc(100vh - 24px); overflow: auto;
  }
  /* Long prose reads badly at full width, so the sections cap out well short of the
     shell — the rail takes the space that frees up. */
  .hk-settings-col { flex: 1 1 auto; min-width: 0; max-width: 820px; }
  .hk-rail-link {
    appearance: none; border: 0; background: transparent; cursor: pointer;
    font: inherit; font-size: 0.85rem; color: var(--hk-ink);
    text-align: start; padding: 10px 13px; border-radius: var(--hk-r-btn);
    display: flex; align-items: center; gap: 8px; width: 100%;
  }
  .hk-rail-link:hover { background: var(--hk-page); }
  .hk-rail-link[aria-current] {
    background: var(--hk-accent-soft); color: var(--hk-accent-ink); font-weight: 500;
  }
  .hk-rail-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .hk-rail-dot { flex: none; width: 7px; height: 7px; border-radius: 50%; }
  .hk-rail-dot.on { background: var(--hk-ok); }
  .hk-rail-dot.warn { background: var(--hk-warn); }
  .hk-rail-count {
    flex: none; font-size: 0.75rem; color: var(--hk-ink-2);
    font-variant-numeric: tabular-nums;
  }
  .hk-rail-foot {
    margin-top: 10px; padding: 10px 13px 2px; border-top: 1px solid var(--hk-line);
    display: flex; flex-direction: column; gap: 4px;
    font-size: 0.75rem; color: var(--hk-ink-2);
  }
  .hk-rail-foot a { color: var(--hk-accent); text-decoration: none; }
  .hk-rail-foot a:hover { text-decoration: underline; }
  .hk-settings-card .hk-indent { margin-top: 4px; }

  /* ── Settings: the phone's section index ───────────────────────────────────
     A screen with no room for the rail beside six expanded sections has no room
     for the six sections either, so it gets the list first and opens one at a
     time. Both are always in the DOM; the media queries far below decide which
     one is showing, so nothing in the panel's JS has to know the viewport. */
  .hk-settings-index { display: none; flex-direction: column; width: 100%; }
  /* The rail and the index both close with the version, so the page-wide one below
     them would say it twice on the Settings tab. */
  .hk-wrap[data-view="settings"] > .ver { display: none; }
  .hk-index-card { overflow: hidden; }
  .hk-index-row {
    appearance: none; border: 0; border-bottom: 1px solid var(--hk-line-soft);
    background: transparent; cursor: pointer; font: inherit; color: var(--hk-ink);
    text-align: start; width: 100%; padding: 12px 14px;
    display: flex; align-items: center; gap: 12px; min-height: var(--hk-tap);
  }
  .hk-index-row:last-child { border-bottom: 0; }
  .hk-index-row:hover { background: var(--hk-accent-soft); }
  .hk-index-text { flex: 1 1 auto; min-width: 0; }
  .hk-index-name { display: block; font-size: 0.95rem; font-weight: 500; }
  .hk-index-sum { display: block; font-size: 0.8rem; color: var(--hk-ink-2); }
  /* A triangle rather than a glyph, matching the tree chevron the panel already
     draws, so the row needs no icon font and no new asset. */
  .hk-index-chev {
    flex: none; width: 0; height: 0;
    border-top: 4px solid transparent; border-bottom: 4px solid transparent;
    border-left: 5px solid var(--hk-ink-2);
  }
  /* The header over one open section: the way back, and which one this is. */
  .hk-settings-backbar {
    display: none; align-items: center; gap: 10px; margin-bottom: 10px;
  }
  .hk-settings-backtitle { font-size: 1.05rem; font-weight: 500; }
  /* Live "reads N -> due at M" primer under the sensor task fields. */
  .hk-form-hint {
    color: var(--secondary-text-color); font-size: 0.85rem; line-height: 1.4;
    margin-top: 8px; padding: 8px 12px;
    background: var(--secondary-background-color);
    border-radius: 8px;
    border-left: 3px solid var(--primary-color);
  }
  #hk-settings ha-form, #hk-settings-general ha-form { display: block; }
  /* Companions section (Settings tab). */
  .hk-companion-group {
    font-size: 0.8rem; font-weight: 600; color: var(--secondary-text-color);
    text-transform: uppercase; letter-spacing: 0.04em; margin: 20px 0 8px;
  }
  .hk-companion {
    display: flex; align-items: center; gap: 12px; padding: 12px 0;
    border-top: 1px solid var(--divider-color);
  }
  .hk-companion-ic { color: var(--state-icon-color, var(--primary-text-color)); flex: 0 0 auto; }
  .hk-companion-body { flex: 1 1 auto; min-width: 0; }
  /* The name and its status chips take as many lines as they need. An ha-assist-chip
     does not become smaller than its label, so on one line a long name pushed it out of
     the box and over the buttons beside it. This holds at every width: the Settings
     column is also narrow below 1000px. */
  .hk-companion-name {
    display: flex; align-items: center; gap: 8px; font-weight: 500;
    flex-wrap: wrap; row-gap: 4px; overflow-wrap: anywhere;
  }
  .hk-companion-desc {
    color: var(--secondary-text-color); font-size: 0.9rem; line-height: 1.4; margin-top: 2px;
  }
  .hk-companion-actions {
    display: flex; align-items: center; justify-content: flex-end; gap: 4px; flex: 0 0 auto;
    flex-wrap: wrap;
  }
  /* Import and export section (Settings tab). */
  .hk-transfer-group {
    font-size: 0.8rem; font-weight: 600; color: var(--secondary-text-color);
    text-transform: uppercase; letter-spacing: 0.04em; margin: 20px 0 8px;
    border-top: 1px solid var(--divider-color); padding-top: 16px;
  }
  /* Wraps rather than shrinks: below 700px the buttons take a row each and keep
     their full tap target instead of squeezing onto one line. */
  .hk-transfer-actions {
    display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 12px;
  }
  .hk-transfer-file {
    color: var(--secondary-text-color); font-size: 0.9rem;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0;
  }
  .hk-transfer-label { display: block; margin-top: 12px; font-size: 0.9rem; }
  #hk-transfer #transfer-text { display: block; margin-top: 4px; }
  .hk-transfer-helper {
    margin-top: 4px; color: var(--secondary-text-color); font-size: 0.8rem;
  }
  .hk-transfer-report { margin-top: 12px; }
  .hk-transfer-counts, .hk-transfer-problems {
    margin: 8px 0 0; padding-left: 20px; font-size: 0.9rem; line-height: 1.5;
  }
  .hk-transfer-problems { color: var(--secondary-text-color); }
  /* An error is why nothing happened; a warning is something the file said that
     Home Keeper did not read. Different weights, because they need different
     reactions. */
  .hk-transfer-problems li.error { color: var(--error-color); }
  .hk-transfer-problems code {
    font-size: 0.85em; background: var(--secondary-background-color);
    padding: 1px 4px; border-radius: 4px;
  }
  /* The export list: 1 checkbox row per source. The whole row is the label, so the
     tap target is the row, not the box. */
  .hk-transfer-checks { display: grid; gap: 2px; }
  .hk-transfer-check {
    display: grid; grid-template-columns: 22px minmax(0, 1fr); gap: 8px;
    align-items: start; padding: 6px 0; min-height: var(--hk-tap); box-sizing: border-box;
    cursor: pointer;
  }
  .hk-transfer-check input {
    width: 18px; height: 18px; margin: 2px 0 0; accent-color: var(--hk-accent);
  }
  .hk-transfer-check input:disabled { cursor: default; }
  .hk-transfer-check-text { display: grid; gap: 2px; min-width: 0; }
  .hk-transfer-check-name { font-weight: 500; overflow-wrap: anywhere; }
  .hk-transfer-check-sub { color: var(--hk-ink-2); font-size: 0.85rem; line-height: 1.4; }
  .hk-transfer-tag {
    display: inline-block; margin-left: 6px; padding: 1px 6px; border-radius: 6px;
    background: var(--hk-line-soft); color: var(--hk-ink-2);
    font-size: 0.75rem; font-weight: 400; vertical-align: 1px;
  }
  .hk-transfer-exported { margin-top: 8px; color: var(--hk-ink-2); font-size: 0.9rem; }
  /* The preview table. It scrolls inside its box, so a long part name cannot push
     the page sideways. */
  .hk-transfer-table { overflow-x: auto; margin-top: 8px; }
  table.hk-transfer-counts {
    width: 100%; border-collapse: collapse; font-size: 0.9rem;
    font-variant-numeric: tabular-nums; margin: 0; padding: 0;
  }
  .hk-transfer-counts th, .hk-transfer-counts td {
    text-align: left; padding: 6px; border-bottom: 1px solid var(--hk-line);
    vertical-align: top;
  }
  .hk-transfer-counts thead th { color: var(--hk-ink-2); font-weight: 500; font-size: 0.8rem; }
  .hk-transfer-counts tbody th { font-weight: 400; }
  .hk-transfer-counts .hk-num { text-align: right; white-space: nowrap; width: 1%; }
  .hk-transfer-notes .hk-transfer-problems { padding-left: 16px; margin: 0; }
  .hk-transfer-fact { color: var(--hk-ink-2); }
  .hk-transfer-optin {
    display: flex; gap: 8px; align-items: flex-start; margin-top: 12px; font-size: 0.9rem;
    cursor: pointer;
  }
  .hk-transfer-optin input {
    flex: none; width: 18px; height: 18px; margin: 1px 0 0; accent-color: var(--hk-accent);
  }
  /* Text with a long form and a short form. Below 700px the short text shows. */
  .hk-narrow-text { display: none; }
  @media (max-width: 700px) {
    .hk-wide-text { display: none; }
    .hk-narrow-text { display: inline; }
    /* A phone has no room for a Notes column: each row becomes a grid, and its
       notes take a line of their own below the counts. */
    .hk-transfer-counts thead th.hk-transfer-notes { display: none; }
    .hk-transfer-counts tr {
      display: grid; grid-template-columns: minmax(0, 1fr) 64px 64px;
      border-bottom: 1px solid var(--hk-line);
    }
    .hk-transfer-counts th, .hk-transfer-counts td { display: block; border-bottom: 0; }
    .hk-transfer-counts .hk-num { width: auto; }
    .hk-transfer-counts td.hk-transfer-notes { grid-column: 1 / -1; padding-top: 0; }
    .hk-transfer-counts td.hk-transfer-notes:empty { display: none; }
  }
  /* Individual collapsible profile/notification items. */
  .hk-item-card {
    border: 1px solid var(--divider-color); border-radius: 8px;
    margin-top: 12px; overflow: hidden;
  }
  .hk-item-header {
    display: flex; align-items: center; gap: 8px; cursor: pointer;
    background: none; border: none; padding: 10px 12px; width: 100%;
    color: inherit; font: inherit; text-align: left;
  }
  .hk-item-header:hover { background: var(--secondary-background-color); }
  .hk-item-badge { display: flex; flex: 0 0 auto; }
  /* The notification's icon, filled with its accent. Filled rather than a bare tinted
     glyph so every color the picker offers stays legible on the card. */
  .hk-notify-chip {
    display: grid; place-items: center;
    width: 26px; height: 26px; border-radius: 6px;
  }
  .hk-notify-chip ha-icon { --mdc-icon-size: 17px; display: block; }
  .hk-item-name { flex: 1; font-weight: 500; }
  .hk-item-body {
    padding: 0 12px 12px; display: flex; flex-direction: column; gap: 8px;
    border-top: 1px solid var(--divider-color);
  }
  .hk-item-body ha-form { display: block; }
  /* A profile's nested "Sync to a to-do list" group, and the chip on the collapsed
     profile row that names the list it syncs to. Deliberately not an .hk-item-card:
     a nested one would make every "how many rows?" selector ambiguous. */
  .hk-sync-group {
    border: 1px solid var(--divider-color); border-radius: 8px;
    margin-top: 4px; overflow: hidden;
  }
  .hk-sync-group > .hk-item-header .hk-item-name { font-weight: 400; }
  .hk-sync-group .hk-settings-intro,
  .hk-built-in .hk-settings-intro { margin: 12px 0 0; }
  .hk-sync-chip {
    display: inline-flex; align-items: center; gap: 4px; flex: 0 1 auto;
    max-width: 45%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
    font-size: 0.8rem; font-weight: 400; color: var(--secondary-text-color);
    background: var(--secondary-background-color);
    border-radius: 999px; padding: 1px 8px;
  }
  .hk-item-actions { display: flex; justify-content: flex-end; gap: 8px; }
  .hk-notify-add { margin-top: 12px; }
  /* What the chosen profile selects, stated under the profile picker, and the way to
     go and change it. Sized and coloured like an ha-form helper so it reads as one,
     and allowed to wrap on a phone rather than pushing the link off the row. */
  .hk-notify-scope {
    color: var(--hk-ink-2); font-size: 0.8rem; line-height: 1.4;
    margin: -8px 0 14px; padding-inline: 2px;
  }
  .hk-notify-scope:empty { display: none; }
  .hk-notify-trigger-docs {
    color: var(--hk-ink-2); font-size: 0.78rem; line-height: 1.4; margin-top: 4px;
  }
  /* A button that reads as a link. The Edit affordance navigates within the panel
     rather than following an href, so it has to be a button for the keyboard and for
     screen readers, and only looks like the anchor beside it. */
  .hk-linkish {
    background: none; border: 0; padding: 0; font: inherit; cursor: pointer;
    color: var(--hk-accent); text-decoration: underline;
  }
  .hk-linkish:focus-visible { outline: 2px solid var(--hk-accent); outline-offset: 2px; }
  /* Collapsible settings section headers (Profiles, Notifications). */
  .hk-section-header {
    display: flex; align-items: center; gap: 8px; cursor: pointer;
    background: none; border: none; padding: 0; width: 100%;
    color: inherit; font: inherit; text-align: left; margin-bottom: 8px;
  }
  .hk-section-header:hover { opacity: 0.8; }
  .hk-section-title { flex: 1; margin-bottom: 0; }
  .hk-section-count {
    font-size: 0.8rem; color: var(--secondary-text-color);
    background: var(--secondary-background-color);
    border-radius: 999px; padding: 1px 8px; flex: 0 0 auto;
  }
  /* Autosave status, beside the name of the card that saved. Quiet by default — it
     reports something the user did not ask about — and only colored when it needs
     acting on. It replaces a toast, so it must not take a line of its own or push the
     header around: no background, no border, and it never grows or shrinks. */
  .hk-save-status {
    display: none; font-size: 0.8rem; color: var(--secondary-text-color);
    font-weight: 400; flex: 0 0 auto; white-space: nowrap;
  }
  /* The element is always in the header so it can announce its own changes, but it
     takes no room until the card has actually saved: an empty flex item would still
     draw the parent's gap and shift every header that has never been saved. */
  .hk-save-status.on { display: inline; }
  .hk-save-status.failed { color: var(--error-color); font-weight: 500; }
  .hk-section-chevron {
    color: var(--secondary-text-color); flex: 0 0 auto;
    transition: transform 0.2s ease; transform: rotate(-90deg);
  }
  .hk-section-chevron.open { transform: rotate(0deg); }
  /* Soft container, ink label — the pairing the overdue and orphaned chips already
     use. White on the mid-tone success fill measured 3.30:1. The suggested chip moves
     with it: the two sit side by side in the Companions list, and fixing only one
     would read as the other being broken. */
  ha-assist-chip.hk-comp-connected {
    --ha-assist-chip-container-color: var(--hk-ok-soft);
    --ha-assist-chip-filled-container-color: var(--hk-ok-soft);
    --md-assist-chip-label-text-color: var(--hk-ok-ink);
    --ha-assist-chip-label-text-color: var(--hk-ok-ink);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  ha-assist-chip.hk-comp-suggested {
    --ha-assist-chip-container-color: var(--hk-warn-soft);
    --ha-assist-chip-filled-container-color: var(--hk-warn-soft);
    --md-assist-chip-label-text-color: var(--hk-warn-ink);
    --ha-assist-chip-label-text-color: var(--hk-warn-ink);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  /* A companion that owns a panel tab: the accent pair, like the other info chips. */
  ha-assist-chip.hk-comp-tab {
    --ha-assist-chip-container-color: var(--hk-accent-soft);
    --ha-assist-chip-filled-container-color: var(--hk-accent-soft);
    --md-assist-chip-label-text-color: var(--hk-accent-ink);
    --ha-assist-chip-label-text-color: var(--hk-accent-ink);
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-outline-color: transparent;
    font-weight: 500;
  }
  /* The switch sits next to its label, not at the far edge of the text column. */
  .hk-comp-tab-switch { margin-top: 4px; width: fit-content; max-width: 100%; }
  /* A companion tab: its element fills the content column. */
  .hk-tab-host { display: block; min-height: 120px; }
  .hk-tab-msg { display: flex; flex-direction: column; align-items: flex-start; gap: 12px; }
  .hk-bottomtab-label {
    max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .hk-section {
    font-size: 0.8rem; font-weight: 600; color: var(--secondary-text-color);
    text-transform: uppercase; letter-spacing: 0.04em; margin: 20px 0 8px;
  }
  /* A framed entry in the drawer's editors: a custom field, an inline document
     edit, and (as a details) a part. */
  .hk-entry, .hk-part {
    border: 1px solid var(--divider-color); border-radius: 8px;
    padding: 8px 12px 12px; margin-bottom: 10px;
  }
  .hk-entry-head { display: flex; align-items: center; justify-content: space-between; }
  .hk-entry-head .label { font-size: 0.85rem; color: var(--secondary-text-color); }
  /* A part in the editor is a folded row until it is the one being edited: its
     summary names it and says what a reader comes back for (stock, reorder point,
     interval), and only one part is open at a time, so the drawer never grows past
     one form. The same details/summary pattern as the section it sits in. */
  details.hk-part { padding: 0; overflow: hidden; }
  details.hk-part > summary.hk-part-head {
    list-style: none; cursor: pointer; display: flex; align-items: center; gap: 10px;
    padding: 8px 10px 8px 12px; min-height: var(--hk-tap);
  }
  details.hk-part > summary.hk-part-head::-webkit-details-marker { display: none; }
  details.hk-part[open] > summary.hk-part-head {
    border-bottom: 1px solid var(--divider-color); background: var(--hk-page);
  }
  .hk-part-acc-ic {
    flex: none; width: 30px; height: 30px; border-radius: 50%;
    display: inline-flex; align-items: center; justify-content: center;
    background: var(--secondary-background-color); color: var(--secondary-text-color);
    --mdc-icon-size: 18px;
  }
  details.hk-part.wear .hk-part-acc-ic {
    background: color-mix(in srgb, var(--primary-color) 16%, transparent);
    color: var(--primary-color);
  }
  .hk-part-acc-text {
    flex: 1; min-width: 0; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .hk-part-acc-name { font-weight: 500; overflow-wrap: anywhere; }
  .hk-part-acc-sum {
    flex: 1 1 100%; font-size: 0.8rem; color: var(--secondary-text-color);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  details.hk-part.wear .hk-part-badge {
    color: var(--primary-color);
    border-color: color-mix(in srgb, var(--primary-color) 50%, transparent);
  }
  details.hk-part > summary .hk-section-chevron { flex: none; }
  details.hk-part[open] > summary .hk-section-chevron { transform: rotate(180deg); }
  /* The move buttons lie over the summary of their part, to the left of its chevron, so
     the text of the summary leaves them room. */
  .hk-part-slot { position: relative; }
  .hk-part-move {
    position: absolute; z-index: 1; top: 1px; right: 40px;
    display: flex; align-items: center; height: 60px;
  }
  /* A closed row is only its summary, which is taller when a long name wraps. */
  .hk-part-slot:has(> details:not([open])) .hk-part-move { height: auto; bottom: 1px; }
  .hk-part-move ha-icon-button {
    --mdc-icon-button-size: 36px; --mdc-icon-size: 20px; color: var(--hk-ink-2);
  }
  .hk-part-slot .hk-part-acc-text { margin-right: 76px; }
  .hk-part-body { padding: 10px 12px 12px; }
  .hk-part-foot { display: flex; justify-content: flex-end; margin-top: 4px; }
  .hk-meta-seeds { display: flex; flex-wrap: wrap; gap: 8px; margin: 2px 0 4px; }
  .hk-meta-seeds ha-button { --mdc-typography-button-font-size: 0.8rem; }

  /* Documents editor — existing documents as clear cards, separated from the add area */
  .hk-doc-card {
    display: flex; align-items: center; gap: 12px;
    border: 1px solid var(--divider-color); border-radius: 8px;
    padding: 8px 8px 8px 12px; margin-bottom: 10px;
  }
  .hk-doc-ic {
    flex: none; width: 36px; height: 36px; border-radius: 50%;
    display: flex; align-items: center; justify-content: center;
    background: var(--secondary-background-color);
    color: var(--secondary-text-color); --mdc-icon-size: 20px;
  }
  .hk-doc-main { flex: 1; min-width: 0; }
  .hk-doc-name { font-weight: 500; word-break: break-word; }
  .hk-doc-sub {
    color: var(--secondary-text-color); font-size: 0.82rem; margin-top: 2px;
    word-break: break-word;
  }
  .hk-doc-actions { flex: none; display: flex; align-items: center; gap: 2px; }
  .hk-doc-edit { padding: 8px 12px 12px; }
  .hk-doc-edit-actions { display: flex; gap: 8px; margin-top: 4px; }
  .hk-doc-add {
    border: 1px dashed var(--divider-color); border-radius: 8px;
    padding: 4px 12px 12px; margin-top: 4px;
  }
  .hk-doc-add-title {
    font-size: 0.8rem; font-weight: 600; color: var(--secondary-text-color);
    margin: 10px 0 2px;
  }
  /* In-flight upload: progress bar, byte counter and a cancel button, rendered
     directly under the upload control that started it. The bar is plain DOM on
     theme variables — HA's own ha-progress-bar lives in a lazy-loaded chunk that
     isn't registered on a custom panel's page, so it would render as an invisible
     un-upgraded element. */
  .hk-upload { display: flex; flex-direction: column; gap: 6px; margin: 8px 0 4px; }
  .hk-upload-track {
    height: 4px; width: 100%; border-radius: 2px; overflow: hidden;
    background: var(--divider-color);
  }
  .hk-upload-fill {
    height: 100%; width: 0; border-radius: 2px;
    background: var(--primary-color); transition: width 120ms linear;
  }
  /* Indeterminate: a stripe that sweeps while we have no byte counts (before the
     first progress event, and while the server stores an already-sent file). */
  .hk-upload-track.indeterminate .hk-upload-fill {
    width: 30%; transition: none; animation: hk-upload-sweep 1.1s ease-in-out infinite;
  }
  @keyframes hk-upload-sweep {
    0% { transform: translateX(-100%); }
    100% { transform: translateX(433%); }
  }
  .hk-upload-label { font-size: 0.82rem; color: var(--secondary-text-color); }
  .hk-upload ha-button { align-self: flex-start; --mdc-typography-button-font-size: 0.8rem; }

  /* Parts list on the appliance detail page */
  .hk-parts { display: flex; flex-direction: column; }
  .hk-part-row {
    display: flex; align-items: flex-start; gap: 14px; padding: 14px 0;
    border-bottom: 1px solid var(--divider-color);
  }
  .hk-part-row:first-child { padding-top: 2px; }
  .hk-part-row:last-child { border-bottom: none; padding-bottom: 2px; }
  /* The part a task's part chip opened. It stays marked while the page is up, so the
     reader who looked away still finds it; the scroll that brought it on screen does
     not repeat. The padding moves the content off the accent bar. */
  .hk-part-row.hk-part-focus {
    background: var(--hk-accent-soft);
    box-shadow: inset 3px 0 0 var(--hk-accent);
    border-radius: 8px;
    padding: 12px 8px 12px 12px;
    animation: hk-part-focus-in 0.6s ease-out;
  }
  @keyframes hk-part-focus-in {
    from { background: color-mix(in srgb, var(--hk-accent) 30%, transparent); }
  }
  .hk-part-ic {
    flex: none; width: 40px; height: 40px; border-radius: 50%;
    display: flex; align-items: center; justify-content: center;
    background: var(--secondary-background-color);
    color: var(--secondary-text-color); --mdc-icon-size: 22px;
  }
  .hk-part-row.wear .hk-part-ic {
    background: color-mix(in srgb, var(--primary-color) 16%, transparent);
    color: var(--primary-color);
  }
  .hk-part-row .grow { flex: 1; min-width: 0; }
  .hk-part-name {
    font-weight: 500; display: flex; align-items: center; gap: 8px;
    flex-wrap: wrap; word-break: break-word;
  }
  .hk-part-name a { color: var(--primary-color); }
  .hk-part-badge {
    font-size: 0.68rem; font-weight: 600; text-transform: uppercase;
    letter-spacing: 0.04em; color: var(--secondary-text-color);
    border: 1px solid var(--divider-color); border-radius: 10px; padding: 1px 8px;
  }
  .hk-part-row.wear .hk-part-badge {
    color: var(--primary-color);
    border-color: color-mix(in srgb, var(--primary-color) 50%, transparent);
  }
  /* A part's attached-file paperclip. The negative block margin keeps the 44px touch
     target (WCAG 2.5.5) from stretching the part row around a 16px icon. */
  .hk-part-file {
    display: inline-flex; align-items: center; justify-content: center; cursor: pointer;
    color: var(--secondary-text-color);
    min-width: 44px; min-height: 44px; margin: -14px 0;
  }
  .hk-part-file ha-icon { --mdc-icon-size: 16px; }
  .hk-part-file:hover { color: var(--primary-color); }
  .hk-part-sub {
    color: var(--secondary-text-color); font-size: 0.85rem; margin-top: 2px;
    word-break: break-word;
  }
  /* Where the part is kept. The area of the appliance is quieter than a place of its
     own, and its title says what it is. */
  .hk-part-place {
    display: flex; align-items: flex-start; gap: 4px; margin-top: 2px;
    font-size: 0.85rem; overflow-wrap: anywhere;
  }
  .hk-part-place ha-icon { --mdc-icon-size: 16px; flex: none; color: var(--hk-ink-2); }
  .hk-part-place.inherited { color: var(--hk-ink-2); }
  /* The form of the dependent fields is below the hint of "Stock source". */
  .hk-part-body > ha-form ~ ha-form { display: block; margin-top: 16px; }
  .hk-part-share {
    display: flex; align-items: flex-start; gap: 4px; margin-top: 2px;
    font-size: 0.8rem; color: var(--hk-ink-2); overflow-wrap: anywhere;
  }
  .hk-part-share ha-icon { --mdc-icon-size: 16px; flex: none; }
  .hk-part-chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
  .hk-part-chips ha-assist-chip { --ha-assist-chip-container-height: 28px; --md-assist-chip-container-height: 28px; }
  /* Each part answers the same three questions — how often, when last, how many
     spares — so each gets its own cell and they always appear in that order. The
     comp draws this as a five-column table; in the real panel the appliance list
     sits beside the detail, leaving roughly 700px of pane, which is not enough for
     five columns without wrapping "Every 12 months" onto two lines. (Nor would a
     per-row grid line up: each row is its own grid container, so content-sized
     columns are sized per row.) Fixed order in a wrapping row keeps what the table
     was for — reading the same fact in the same place on every part. */
  .hk-part-cell { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; min-width: 0; }
  .hk-part-cell:empty { display: none; }
  /* How much of the reorder point is left. "1 of 2" is a number to work out, and a
     half-empty amber bar is a glance.

     Qualified with .hk-meter so these beat the generic meter rules further down the
     sheet: on their own they tie on specificity and lose to whichever comes last,
     which is how the spares bar was drawing in the accent color instead of saying
     anything about the stock level. */
  .hk-meter.hk-part-meter { margin: 0; width: 72px; height: 5px; flex: none; }
  .hk-meter.hk-part-meter > span { background: var(--hk-ok); }
  .hk-meter.hk-part-meter.low > span { background: var(--hk-warn); }
  .hk-part-notes { color: var(--secondary-text-color); margin-top: 6px; }
  /* The same block on a part an integration owns. It carries the owner's usage line
     ("Used by 4 devices · 7 installed — …"), which is a caption about the part
     rather than a note the user wrote, so it reads a step quieter than the counts
     above it. */
  .hk-part-notes.hk-part-usage { font-size: 0.85rem; opacity: 0.85; }
  /* The Parts tab's own way into the drawer, on the row it is about. */
  .hk-part-actions { flex: none; align-self: flex-start; margin: -8px -8px 0 0; }
  .hk-part-actions ha-icon-button { --mdc-icon-button-size: 40px; color: var(--hk-ink-2); }
  /* A section heading that carries the one action for what it heads. */
  .hk-section-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .hk-section-row ha-button {
    text-transform: none; letter-spacing: normal; --ha-button-height: 32px;
    --mdc-typography-button-font-size: 0.8rem;
  }
  /* The stock cell as a control: − / amount / unit / +. One pill, sized like the
     chips beside it; the low state takes the same soft-container/ink pairing the
     Low stock chip did, plus a word, so color is never the only signal. */
  .hk-stock {
    display: inline-flex; align-items: center; height: 30px;
    border: 1px solid var(--hk-line); border-radius: var(--hk-r-pill);
    background: var(--hk-surface); padding: 0 2px;
  }
  .hk-stock ha-icon-button { --mdc-icon-button-size: 28px; --mdc-icon-size: 18px; color: var(--hk-accent-ink); }
  .hk-stock-input {
    width: 4.5em; height: 100%; text-align: center; border: 0; background: transparent;
    font: inherit; font-weight: 500; color: inherit; outline: none;
    font-variant-numeric: tabular-nums; -moz-appearance: textfield; appearance: textfield;
  }
  .hk-stock-input::-webkit-inner-spin-button, .hk-stock-input::-webkit-outer-spin-button {
    -webkit-appearance: none; margin: 0;
  }
  .hk-stock-input:focus-visible { box-shadow: inset 0 -2px 0 var(--hk-accent); }
  .hk-stock-unit { font-size: 0.8rem; color: var(--hk-ink-2); padding-right: 2px; }
  .hk-stock.low {
    background: var(--hk-danger-soft); border-color: transparent; color: var(--hk-danger-ink);
  }
  .hk-stock.low ha-icon-button { color: var(--hk-danger-ink); }
  .hk-stock.low .hk-stock-unit { color: inherit; }
  .hk-stock-low {
    font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em;
    color: var(--hk-danger-ink); align-self: center;
  }
  /* A save runs or waits. The count is dimmed, and − and + stay live: a tap while a
     save runs is kept and goes in the next save (stock-stepper.ts). */
  .hk-stock[data-busy] .hk-stock-input { opacity: 0.6; }
  /* The rule the form currently describes, in one sentence, immediately above the
     submit button — the last thing read before committing. Louder than .hk-form-hint
     on purpose: the hint explains, this one states the outcome. */
  .hk-form-summary {
    margin-top: 16px; padding: 10px 12px;
    background: var(--secondary-background-color);
    border-radius: 8px;
    border-left: 3px solid var(--primary-color);
    font-size: 0.95rem; line-height: 1.4;
  }
  .hk-form-summary-label {
    display: block;
    color: var(--secondary-text-color);
    font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.06em;
    margin-bottom: 2px;
  }
  .hk-form-summary-value { color: var(--primary-text-color); font-weight: 500; }
  /* The part preview stacks a line per fact, so the value is a column rather than one
     sentence. The task form's own box holds a single line and is unaffected. */
  .hk-form-summary-value { display: flex; flex-direction: column; gap: 1px; }
  /* A generated task name is 2 names and a bracket pair ("Renew DWR coating (Rain
     jacket)") against a 360px phone, so it has to break mid-word. break-word rather
     than anywhere, for the reason given on .hk-name-text above. */
  .hk-form-summary-task { font-weight: 700; overflow-wrap: break-word; }
  .hk-form-summary-fact { font-weight: 400; }
  /* Space between the 2 tasks a counted wear item creates, so the facts under each
     one read as belonging to it. */
  .hk-form-summary-fact + .hk-form-summary-task { margin-top: 6px; }
  .hk-form-summary-detail span { display: block; }
  /* The live arithmetic under the headline (sensor tasks only): quieter, because it
     elaborates the rule rather than restating it. */
  .hk-form-summary-detail {
    display: block; margin-top: 6px;
    color: var(--secondary-text-color); font-size: 0.85rem; line-height: 1.4;
  }
  /* The next few dates of a fixed schedule, under the rule headline. */
  .hk-form-summary-next {
    display: block; margin-top: 6px;
    color: var(--secondary-text-color); font-size: 0.85rem; line-height: 1.4;
  }
  .hk-form-summary-next.hk-form-summary-error { color: var(--hk-danger-ink); }
  /* The day buttons of a weekly fixed schedule. Round and a full tap target each, so
     7 fit a phone row: 7 × 44 px plus the gaps is under the narrowest 320 px form. */
  .hk-rule-days { margin: 4px 0 12px; }
  .hk-rule-days-label {
    font-size: 0.8rem; color: var(--hk-ink-2); margin-bottom: 6px;
  }
  .hk-rule-day-row { display: flex; flex-wrap: wrap; gap: 6px; }
  .hk-day-btn {
    appearance: none; font: inherit; font-size: 0.85rem; font-weight: 600;
    min-width: var(--hk-tap); height: var(--hk-tap); padding: 0 6px;
    border-radius: var(--hk-r-pill); border: 1px solid var(--hk-line);
    background: var(--hk-surface); color: var(--hk-ink); cursor: pointer;
  }
  .hk-day-btn:hover { background: var(--hk-page); }
  .hk-day-btn[aria-pressed="true"] {
    background: var(--hk-accent); border-color: var(--hk-accent); color: var(--hk-accent-fg);
  }
  .hk-day-btn:focus-visible { outline: 2px solid var(--hk-accent); outline-offset: 2px; }
  /* A rule the buttons cannot show: they stay visible, so the user sees what they
     would edit, but read as unavailable. */
  .hk-day-btn:disabled { cursor: not-allowed; opacity: 0.45; }
  .hk-rule-note {
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px;
    margin-top: 8px; font-size: 0.85rem; color: var(--hk-ink-2);
  }
  .hk-loading { display: flex; justify-content: center; padding: 48px 0; }
  .ver { color: var(--secondary-text-color); font-size: 0.7rem; text-align: right; margin-top: 16px; }
  .hk-card-row .grow.clickable { cursor: pointer; }
  /* A list row is a flat bordered card, not a floating one — a page of shadows reads
     as noise. Status lives in the left rule, so the radius opens on that edge. */
  ha-card.hk-card {
    --ha-card-box-shadow: none;
    --ha-card-border-radius: var(--hk-r-row);
    margin-bottom: 6px;
  }
  /* The row's one action sits a size below the page's buttons: every row carries
     one, and a column of full-height pills was most of what made the list tall. */
  .hk-row-task .hk-card-actions ha-button { --ha-button-height: 32px; }
  /* Every row carries the status rail; only an overdue one colours it. It used to be
     a border that existed on overdue rows alone, and a border is layout: an overdue
     row's content began 2px right of every other row's, which put the fixed rails
     below on two x positions instead of one. Reserved on all rows, it costs nothing
     and the columns line up exactly. The rail is the line colour when it is idle, not
     transparent: a transparent left edge hid the outline on that side, and the rounded
     corners then looked cut off. */
  ha-card.hk-card { border-left: 3px solid var(--hk-line); }
  ha-card.hk-card.overdue {
    border-left-color: var(--hk-danger);
    --ha-card-border-radius: 0 var(--hk-r-row) var(--hk-r-row) 0;
  }

  /* -- Tiles and board -------------------------------------------------------
     Two denser layouts of the same list, picked in the Layout menu. Both drop
     the row's inline actions into the action sheet a press opens, so a card is
     one press target and says only what it is and how late it is. */
  .hk-tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  ha-card.hk-card.hk-tile {
    /* A grid item defaults to min-width:auto, which lets one long name push its
       column past its 1fr share. Zero is what keeps the 3 columns equal. */
    min-width: 0;
    margin-bottom: 0;
    padding: 11px 12px 10px;
    min-height: 88px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    border-left: 3px solid var(--hk-line);
    cursor: pointer;
    -webkit-user-select: none;
    user-select: none;
  }
  ha-card.hk-card.hk-tile.overdue { border-left-color: var(--hk-danger); }
  ha-card.hk-card.hk-tile.soon { border-left-color: var(--hk-warn); }
  /* 2 lines of name, then an ellipsis. A tile is a fixed height, and a name that
     grew the tile would break the grid's rows into a ragged edge. */
  .hk-tile .hk-name {
    font-weight: 500; line-height: 1.3;
    display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2;
    overflow: hidden;
  }
  .hk-tile .hk-status { margin-top: auto; }
  .hk-tile .hk-status ha-assist-chip {
    --ha-assist-chip-container-height: 24px; --md-assist-chip-container-height: 24px;
  }

  /* The board grows sideways rather than shrinking. Grouping by area or by device
     can make a dozen columns, and a column narrower than its floor holds nothing
     legible -- so the track has a minimum and the board scrolls. */
  .hk-board {
    display: grid; grid-auto-flow: column;
    grid-auto-columns: minmax(220px, 1fr);
    gap: 12px; align-items: start; overflow-x: auto;
  }
  /* A board with more columns to the right fades out at its edge (see
     wireBoardEdges), so the cut column does not look like the last one. */
  .hk-board.hk-more-end {
    -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 48px), transparent);
    mask-image: linear-gradient(to right, #000 calc(100% - 48px), transparent);
  }
  /* The same surfaces as Rows: a white card on the grey page. The column is only
     an outline around its cards. */
  .hk-board-col {
    background: transparent;
    border: 1px solid var(--hk-line);
    border-radius: var(--hk-r-row);
    padding: 10px;
  }
  .hk-board-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
  .hk-board-head .hk-group-rule { display: none; }
  .hk-board-col[data-bucket="overdue"] .hk-board-head .hk-group-title { color: var(--hk-danger-ink); }
  .hk-board-col[data-bucket="overdue"] .hk-board-head .hk-group-count {
    color: var(--hk-danger-ink); background: var(--hk-danger-soft);
  }
  .hk-board-col[data-bucket="shopping"] .hk-board-head .hk-group-title { color: var(--hk-warn-ink); }
  .hk-board-col[data-bucket="shopping"] .hk-board-head .hk-group-count {
    color: var(--hk-warn-ink); background: var(--hk-warn-soft);
  }
  .hk-board-body { display: flex; flex-direction: column; gap: 4px; }
  /* A board card is the densest the panel draws a task: a dot for urgency, the
     name, and a few characters of due text. */
  .hk-bcard {
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; width: 100%;
    min-height: 36px; padding: 6px 8px;
    font: inherit; color: var(--hk-ink);
    background: var(--hk-surface); border: 1px solid var(--hk-line);
    border-radius: var(--hk-r-row);
    cursor: pointer; text-align: start;
    -webkit-user-select: none; user-select: none;
  }
  .hk-bdot {
    flex: none; width: 8px; height: 8px; border-radius: var(--hk-r-pill);
    background: var(--hk-line);
  }
  .hk-bcard.overdue .hk-bdot { background: var(--hk-danger); }
  .hk-bcard.soon .hk-bdot { background: var(--hk-warn); }
  /* 2 lines of name before the ellipsis, as on a tile. One line cut the part of a
     name that tells 2 tasks apart ("Replace battery: Hall…"). */
  /* The name keeps at least 9em. When the status does not fit beside that, it
     wraps under the name, so a long status never cuts the part of a name that
     tells 2 tasks apart. A short figure such as "145d" stays on the name's line. */
  .hk-bname {
    flex: 1 1 0; min-width: 9em; overflow: hidden; font-weight: 500;
    display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2;
    line-height: 1.3;
  }
  /* The only status a card shows, so it is the card's size and not smaller. Red
     text on a late card, so urgency is not the dot's colour alone. */
  .hk-bdue {
    flex: none; margin-left: auto; color: var(--hk-ink-2); font-size: inherit;
    font-variant-numeric: tabular-nums; text-align: end;
  }
  .hk-bcard.overdue .hk-bdue { color: var(--hk-danger-ink); font-weight: 500; }
  /* A card opens a menu, so it answers a pointer the way a row does. */
  /* Not the left side of a tile: that is the urgency rail. */
  ha-card.hk-card.hk-tile:hover {
    border-top-color: var(--hk-ink-2); border-right-color: var(--hk-ink-2);
    border-bottom-color: var(--hk-ink-2);
  }
  .hk-bcard:hover { border-color: var(--hk-ink-2); }
  /* A press still down, before the hold resolves to "open the task". */
  /* A long touch is the hold that opens the task, so the phone must not select
     the text or show its own callout menu. */
  .hk-press { -webkit-touch-callout: none; user-select: none; -webkit-user-select: none; }
  .hk-press.hk-pressing { border-color: var(--hk-accent); }
  ha-card.hk-card.hk-tile.hk-pressing { border-color: var(--hk-accent); }
  /* A task row reads left to right: what it is, what qualifies it, how late it is,
     what to do about it.

     The chips sit beside the title but *outside* the row's clickable text block, not
     inside it. Nesting them in the opener put an interactive chip under the middle of
     a link that spans the row, so where a click landed depended on how long the task
     name happened to be. Keeping them a separate column means the text block is only
     ever the text, and a device chip is only ever the chip. */
  .hk-card-row.hk-row-task > .grow { flex: 0 1 auto; }
  .hk-row-spacer { flex: 1 1 auto; min-width: 8px; }
  /* break-word, never anywhere. The two wrap identically, but anywhere also shrinks
     the element's min-content width to a single character, so any track or flex item
     that can be squeezed takes the text down to one letter per line with it.
     break-word stops at the longest word instead. Pinned by task-name-wrap.spec.ts,
     together with the grid tracks further down. */
  .hk-name-text { min-width: 0; overflow-wrap: break-word; }
  .hk-chips.hk-chips-inline {
    margin-top: 0; gap: 6px; flex-wrap: nowrap; flex: 0 1 auto;
    align-items: center; min-width: 0; overflow: hidden;
  }
  /* A chip is a qualifier, not the point of the row: when the column is too narrow to
     hold one honestly it steps aside rather than overlapping the status pill. Its
     content is never lost — the task's detail page lists every chip. */
  /* Not hidden while the drawer is open: the drawer only exists above 1150px, where
     the list still has the width to carry a chip, and hiding them changed the list
     into a different list at the moment it was meant to hold still. */
  .hk-chips.hk-chips-inline ha-assist-chip { --ha-assist-chip-container-height: 24px; --md-assist-chip-container-height: 24px; }
  /* A chip narrower than its label used to wrap that label onto two or three lines,
     which spilled it straight out of the pill's outline — "Managed by Battery Notes"
     on a phone did exactly that. The container height is fixed, so the extra lines
     had nowhere to go and simply drew over the row.

     white-space is inherited, and ha-assist-chip leaves its label span unstyled and
     un-parted, so setting it on the host is what reaches the text. One line then gets
     clipped by the row's own overflow, at the card's edge, instead of escaping it. A
     truncated chip loses nothing: the detail page lists every chip in full. */
  .hk-chips.hk-chips-inline ha-assist-chip { white-space: nowrap; }
  /* Everything past the second chip is folded behind the "+n" beside it. The chips
     stay in the DOM: this is a density decision about one row, not a decision to
     withhold what the task is tagged with — the detail page still lists them all. */
  /* The "+n" control is itself a child of this row, so it has to be exempted or the
     rule folds away the very thing that unfolds it. */
  .hk-chips.hk-chips-inline > *:nth-child(n + ${TASK_CARD_INLINE_CHIPS + 1}):not(.hk-chip-more) {
    display: none;
  }
  /* Unfolded: the row wraps to hold them all rather than pushing the status pill off.
     The selector mirrors the hide rule above rather than being simpler than it — a
     plain child selector loses the specificity tie and the chips stay folded. */
  .hk-chips.hk-chips-inline.hk-chips-open { flex-wrap: wrap; }
  .hk-chips.hk-chips-inline.hk-chips-open > *:nth-child(n + ${TASK_CARD_INLINE_CHIPS + 1}) {
    display: inline-flex;
  }
  /* A row with a stock chip shows 1 chip only (#493). The strip does not
     shrink: the name column gives way, so the chip and its "+n" stay whole. The 2
     rules after it mirror the 2 above, and the unfold rule comes after the fold rule
     to win the tie. */
  .hk-chips.hk-chips-inline.hk-chips-lead { flex-shrink: 0; }
  .hk-chips.hk-chips-inline.hk-chips-lead > *:nth-child(n + 2):not(.hk-chip-more) {
    display: none;
  }
  .hk-chips.hk-chips-inline.hk-chips-lead.hk-chips-open > *:nth-child(n + 2) {
    display: inline-flex;
  }
  /* A control, not a caption — several of the chips it hides are clickable. */
  .hk-chip-more {
    flex: none; appearance: none; border: 1px solid var(--hk-line);
    background: var(--hk-surface); cursor: pointer; font: inherit;
    font-size: 0.78rem; font-weight: 500; color: var(--hk-ink-2);
    font-variant-numeric: tabular-nums;
    border-radius: var(--hk-r-pill); padding: 3px 9px; line-height: 1.4;
  }
  .hk-chip-more:hover { background: var(--hk-page); color: var(--hk-ink); }
  .hk-chip-more:focus-visible { outline: 2px solid var(--hk-accent); outline-offset: 2px; }
  /* The due/overdue pill sits at the end of the row, next to the action it argues
     for, rather than among the descriptive chips. */
  /* The appliance row grew a status column of its own, so both lists now say the same
     three things in the same order: what it is, what qualifies it, what it holds.
     Before this they were two different objects — one a flex line with a status pill,
     the other a three-line block. */
  .hk-card-row.hk-row-asset { flex-wrap: wrap; row-gap: 6px; }
  .hk-row-asset > .grow { flex: 0 1 auto; }
  .hk-row-asset .hk-chips { margin-top: 0; flex-wrap: wrap; min-width: 0; }
  /* A row with nothing in a track keeps no empty box there. */
  .hk-row-asset .hk-chips:empty, .hk-row-asset .hk-status:empty { display: none; }
  .hk-status { flex: none; display: flex; align-items: center; }
  /* No outline on a status pill. A tonal Done and an outlined "Monitored" sat side by
     side at the same height and radius, and the one with the border was the one you
     could not press — enclosure now means pressable, and status reads as text.
     Scoped away from the overdue and shopping chips, which carry a color of their
     own, so removing the outline does not also remove what the color was saying. */
  .hk-status ha-assist-chip { --ha-assist-chip-container-height: 26px; --md-assist-chip-container-height: 26px; }
  /* Same trick the "+n" control uses: a day count is read down the column, and
     proportional digits make two three-digit counts different widths. */
  .hk-status ha-assist-chip { font-variant-numeric: tabular-nums; white-space: nowrap; }
  .hk-status ha-assist-chip:not(.hk-overdue):not(.hk-shopping):not(.hk-counted) {
    --ha-assist-chip-outline-width: 0px;
    --md-assist-chip-outline-width: 0px;
    --ha-assist-chip-outline-color: transparent;
    --md-assist-chip-outline-color: transparent;
    --ha-assist-chip-container-color: var(--hk-page);
    --ha-assist-chip-filled-container-color: var(--hk-page);
  }
  /* Every tonal button, not just Done. HA's tonal label sits at 2.85:1 on its own
     fill — under the 4.5:1 for text and even the 3:1 for a control — so the label is
     restated from our own accent ink, which measures 6.02:1 on the same fill.
     ha-button exposes its inner button as part "base", and that is the only lever
     that reaches the label: every color custom property it reads is a fill token.
     Keyed off the weight rather than a class so a button cannot opt out of it by
     being written somewhere new. */
  [data-hk-weight="secondary"]::part(base) { color: var(--hk-accent-ink); }
  /* …and Done additionally gets the ring, so the row's one control is drawn as one. */
  .done-btn { --ha-button-border-radius: var(--hk-r-pill); }
  .done-btn::part(base) { box-shadow: inset 0 0 0 1px var(--hk-accent-line); }
  ha-card.hk-card.hk-tree-child {
    margin-left: calc(var(--hk-tree-depth, 0) * 32px);
    border-left: 3px solid color-mix(in srgb, var(--primary-color) calc(40% + var(--hk-tree-depth, 0) * 15%), transparent);
    background: color-mix(in srgb, var(--primary-color) calc(var(--hk-tree-depth, 0) * 4%), var(--card-background-color, #fff));
  }
  .hk-tree-group { margin: 0; }
  .hk-tree-group:not(.hk-tree-open) > .hk-tree-children { display: none; }
  .hk-chevron {
    position: absolute;
    top: 8px;
    right: 8px;
    display: flex; align-items: center; justify-content: center;
    width: 24px; height: 24px;
    border-radius: 6px;
    cursor: pointer;
    background: var(--secondary-background-color);
    z-index: 1;
    /* A <button>, so drop the browser's own box. */
    border: 0; padding: 0; margin: 0; font: inherit; color: inherit;
  }
  .hk-chevron:hover { background: var(--divider-color); }
  .hk-chevron:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .hk-chevron::after {
    content: '';
    display: inline-block;
    width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid var(--secondary-text-color);
    transition: transform 0.15s ease;
  }
  .hk-tree-group:not(.hk-tree-open) .hk-chevron::after {
    transform: rotate(-90deg);
  }

  /* ── Filter / group-by controls ───────────────────────────────────────────
     One row: the scope pills lead, the text filter sits with them, the
     refinements follow, and the single primary action closes it. It wraps rather
     than scrolls when the viewport can't hold it, so no control is ever
     unreachable. */
  .hk-controls {
    display: flex; align-items: center; gap: 12px 16px; flex-wrap: wrap;
    margin-bottom: 16px;
  }
  .hk-controls-spacer { flex: 1 1 auto; min-width: 0; }
  .hk-control { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .hk-menu-pair { display: flex; align-items: center; gap: inherit; min-width: 0; }
  .hk-seg-label {
    font-size: 0.8rem; font-weight: 600; color: var(--hk-ink-2);
    text-transform: uppercase; letter-spacing: 0.04em;
  }
  .hk-seg {
    display: inline-flex; border: 1px solid var(--hk-line);
    border-radius: var(--hk-r-pill); overflow: hidden; background: var(--hk-surface);
  }
  .hk-seg-btn {
    appearance: none; border: 0; background: transparent; cursor: pointer;
    font: inherit; font-size: 0.85rem; padding: 7px 15px;
    color: var(--hk-ink); white-space: nowrap;
    border-left: 1px solid var(--hk-line);
    display: inline-flex; align-items: center; gap: 7px;
  }
  .hk-seg-btn:first-child { border-left: 0; }
  /* The group is 1 pill: it clips its buttons to its round ends. A button is a square
     box, and the selected one has an inset ring, so the clip cut the ring at both ends
     and the pill looked open there. The end buttons take the round ends themselves, and
     the ring then follows the curve. The radius is scaled down to the height. */
  .hk-seg-btn:first-child { border-radius: var(--hk-r-pill) 0 0 var(--hk-r-pill); }
  .hk-seg-btn:last-child { border-radius: 0 var(--hk-r-pill) var(--hk-r-pill) 0; }
  .hk-seg-btn:first-child:last-child { border-radius: var(--hk-r-pill); }
  /* The count reads as a companion figure, not part of the label: lighter, and
     tinted to the button's own foreground so it stays legible when active. */
  .hk-seg-count { font-size: 0.78rem; opacity: 0.72; font-variant-numeric: tabular-nums; }
  /* A scope with nothing in it recedes rather than disappearing, so the row keeps its
     shape as tasks come and go and the count stays legible — "0" is the answer to a
     question worth asking. */
  .hk-seg-btn.hk-seg-empty { opacity: 0.5; }
  .hk-seg-btn.hk-seg-empty:hover { opacity: 0.75; }
  /* Label + value + caret, sized like the pills beside it. A refinement with more
     than a couple of options states its current value instead of showing them all. */
  .hk-menu { gap: 0; border: 1px solid var(--hk-line); border-radius: var(--hk-r-btn);
    background: var(--hk-surface); padding: 0 10px 0 12px; cursor: pointer; }
  .hk-menu .hk-seg-label { font-size: 0.72rem; letter-spacing: 0.05em; flex: none; }
  .hk-menu-select, .hk-profile-select {
    appearance: none; font: inherit; font-size: 0.85rem; font-weight: 500;
    padding: 8px 20px 8px 8px; border: 0; background: transparent;
    color: var(--hk-ink); cursor: pointer; max-width: 200px;
    text-overflow: ellipsis;
    background-image: linear-gradient(45deg, transparent 50%, var(--hk-ink-2) 50%),
                      linear-gradient(135deg, var(--hk-ink-2) 50%, transparent 50%);
    background-position: right 8px top 55%, right 3px top 55%;
    background-size: 5px 5px, 5px 5px;
    background-repeat: no-repeat;
  }
  .hk-menu-select:focus-visible, .hk-profile-select:focus-visible {
    outline: 2px solid var(--hk-accent); outline-offset: 2px; border-radius: 4px;
  }
  /* The text filter: the same chip as the dropdowns beside it, with a text field
     where their value sits and a clear button that appears once there is something
     to clear. The ring goes on the chip rather than the input, so the whole control
     lights up the way a focused dropdown does. */
  .hk-search { gap: 0; border: 1px solid var(--hk-line); border-radius: var(--hk-r-btn);
    background: var(--hk-surface); padding: 0 4px 0 12px; }
  .hk-search .hk-seg-label { font-size: 0.72rem; letter-spacing: 0.05em; flex: none; }
  .hk-search:focus-within { outline: 2px solid var(--hk-accent); outline-offset: 2px; }
  .hk-search-input {
    appearance: none; font: inherit; font-size: 0.85rem; font-weight: 500;
    padding: 8px; border: 0; background: transparent; color: var(--hk-ink);
    outline: none; min-width: 0; width: 16ch;
  }
  /* Blink and WebKit draw their own clear button on a search field. Firefox draws
     none, it cannot take the theme's colours, and it carries no name for a screen
     reader — so it is suppressed and the button beside it does all three. */
  .hk-search-input::-webkit-search-cancel-button { -webkit-appearance: none; display: none; }
  .hk-search-clear { --mdc-icon-button-size: 28px; --mdc-icon-size: 16px; color: var(--hk-ink-2); }
  /* Not redundant with the user agent's own [hidden] rule: the class above sets a
     display of its own, and the class wins. */
  .hk-search-clear[hidden] { display: none; }
  /* The closed control blends into its chip via a transparent background, but the
     popup list it opens is the browser's own UI surface — Chromium and Firefox both
     honor a color/background-color set on <option>, so without one the popup falls
     back to its OS default (grey text on white) even in a dark theme. */
  .hk-menu-select option, .hk-profile-select option {
    background-color: var(--hk-surface); color: var(--hk-ink);
  }
  .hk-seg-btn:hover { background: var(--hk-page); }
  /* White on the accent measures 3.26:1 — under the 4.5:1 a 12px label needs. The
     soft/ink pairing clears it, and the inset edge means selection is not carried by
     hue alone for anyone who cannot separate the two fills. */
  .hk-seg-btn.active {
    background: var(--hk-accent-soft);
    color: var(--hk-accent-ink); font-weight: 600;
    box-shadow: inset 0 0 0 1px var(--hk-accent);
  }
  /* The one primary action per surface. */
  .hk-add-btn { flex: none; }

  /* ── Task list bar (#488) ──────────────────────────────────────────────────
     Search, Filters, the spend button and Add in 1 bar that stays at the top while
     the list scrolls, and under it a chip for each active filter. Sticky, not
     fixed: the bar moves with the panel, under whatever Home Assistant draws above
     it. The sentinel above it tells the panel when it is pinned (\`data-stuck\`).
     The filter controls follow the bar, in the normal flow, so they scroll away
     with the list.

     On a wide screen the controls are always in view. The Filters button and the
     chips only show once the bar is pinned, and the spend button never shows: the
     compact strip above the list holds the totals. */
  .hk-listbar-sentinel { height: 1px; margin-bottom: -1px; }
  .hk-listbar {
    position: sticky; top: 0; z-index: 3;
    margin: 0 -16px; padding: 0 16px;
    background: var(--hk-bg);
  }
  .hk-listbar[data-stuck] {
    padding-top: 8px; border-bottom: 1px solid var(--hk-line);
    box-shadow: var(--hk-shadow-card);
  }
  .hk-listbar[data-stuck] + .hk-list-controls { margin-top: 12px; }
  .hk-listbar-row {
    display: flex; align-items: center; gap: 8px 12px; padding-bottom: 12px; min-width: 0;
  }
  .hk-listbar-row .hk-search { flex: 0 1 320px; min-width: 0; }
  .hk-listbar-row .hk-search-input { flex: 1 1 auto; width: auto; }
  .hk-listbar-row .hk-add-btn { margin-left: auto; }
  .hk-filters-btn, .hk-spend-btn {
    appearance: none; font: inherit; font-size: 0.85rem; font-weight: 500;
    display: inline-flex; align-items: center; gap: 6px; flex: none;
    min-height: 34px; padding: 0 12px; cursor: pointer;
    border: 1px solid var(--hk-line); border-radius: var(--hk-r-btn);
    background: var(--hk-surface); color: var(--hk-ink);
    --mdc-icon-size: 18px;
  }
  .hk-filters-btn ha-icon, .hk-spend-btn ha-icon { color: var(--hk-ink-2); }
  /* Only where a pointer can hover: a touch screen keeps :hover after a tap, and the
     button then reads as pressed. */
  @media (hover: hover) {
    .hk-filters-btn:hover, .hk-spend-btn:hover { background: var(--hk-page); }
  }
  .hk-filters-btn:focus-visible, .hk-spend-btn:focus-visible {
    outline: 2px solid var(--hk-accent); outline-offset: 2px;
  }
  .hk-filters-btn[aria-expanded="true"], .hk-spend-btn[aria-expanded="true"] {
    background: var(--hk-accent-soft); color: var(--hk-accent-ink); border-color: var(--hk-accent);
  }
  .hk-filters-btn[aria-expanded="true"] ha-icon,
  .hk-spend-btn[aria-expanded="true"] ha-icon { color: var(--hk-accent-ink); }
  .hk-filters-badge {
    min-width: 18px; height: 18px; padding: 0 5px; box-sizing: border-box; border-radius: 9px;
    background: var(--hk-accent); color: var(--hk-accent-fg);
    font-size: 0.72rem; font-weight: 700; font-variant-numeric: tabular-nums;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .hk-spend-btn-text { font-weight: 600; font-variant-numeric: tabular-nums; }
  .hk-active-filters {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; padding-bottom: 12px;
  }
  .hk-active-filters:empty { display: none; }
  .hk-filter-chip {
    display: inline-flex; align-items: center; max-width: 100%; min-width: 0; height: 30px;
    padding: 0 2px 0 12px; border-radius: var(--hk-r-pill); font-size: 0.82rem; font-weight: 600;
    background: var(--hk-accent-soft); color: var(--hk-accent-ink);
    box-shadow: inset 0 0 0 1px var(--hk-accent);
  }
  .hk-filter-chip-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .hk-filter-chip-clear {
    appearance: none; border: 0; background: transparent; color: inherit; cursor: pointer;
    position: relative; flex: none; width: 28px; height: 28px; border-radius: 50%;
    display: inline-flex; align-items: center; justify-content: center; --mdc-icon-size: 16px;
  }
  /* The circle is 28px. A transparent ring takes the hit area to --hk-tap. */
  .hk-filter-chip-clear::before {
    content: ''; position: absolute; inset: calc((28px - var(--hk-tap)) / 2);
  }
  .hk-filter-chip-clear:hover { background: color-mix(in srgb, var(--hk-accent) 18%, transparent); }
  .hk-filter-chip-clear:focus-visible, .hk-filter-clear-all:focus-visible {
    outline: 2px solid var(--hk-accent); outline-offset: 1px;
  }
  .hk-filter-clear-all {
    appearance: none; border: 0; background: transparent; cursor: pointer; font: inherit;
    font-size: 0.82rem; font-weight: 600; color: var(--hk-accent-ink);
    text-decoration: underline; padding: 6px 4px; min-height: 30px;
  }
  .hk-listbar:not([data-stuck]) .hk-filters-btn,
  .hk-listbar:not([data-stuck]) .hk-active-filters,
  .hk-spend-btn { display: none; }

  /* ── Collapsible group sections ───────────────────────────────────────────
     An eyebrow, its count, then a hairline that carries the eye to a chevron at
     the far end — so a long list reads as sections rather than one run of rows. */
  details.hk-group { margin-bottom: 12px; }
  details.hk-group > summary {
    list-style: none; cursor: pointer; display: flex; align-items: center;
    gap: 10px; padding: 8px 2px; user-select: none;
  }
  details.hk-group > summary::-webkit-details-marker { display: none; }
  details.hk-group > summary::before {
    content: ''; width: 0; height: 0; flex: none;
    border-left: 5px solid var(--hk-ink-2);
    border-top: 4px solid transparent; border-bottom: 4px solid transparent;
    transition: transform 0.15s ease; transform: rotate(0deg);
  }
  details.hk-group[open] > summary::before { transform: rotate(90deg); }
  .hk-group-title {
    font-size: 0.69rem; font-weight: 700; letter-spacing: 0.09em;
    text-transform: uppercase; color: var(--hk-ink-2);
  }
  .hk-group-count {
    font-size: 0.69rem; font-weight: 700; color: var(--hk-ink-2);
    background: var(--hk-page);
    border-radius: var(--hk-r-pill); padding: 2px 8px;
    font-variant-numeric: tabular-nums;
  }
  .hk-group-rule { flex: 1; height: 1px; background: var(--hk-line-soft); min-width: 12px; }
  .hk-group-toggle {
    flex: none; width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid var(--hk-ink-2);
    transition: transform 0.15s ease;
  }
  details.hk-group[open] > summary .hk-group-toggle { transform: rotate(180deg); }
  /* Overdue is the section people are looking for, so its header carries the same
     red as the rows beneath it. */
  /* The ink, not the raw hue: at 9.7px/700 the hue itself measured 4.11:1, and the
     count beside it already reads from the ink. */
  details.hk-group[data-bucket="overdue"] > summary .hk-group-title {
    color: var(--hk-danger-ink);
  }
  details.hk-group[data-bucket="overdue"] > summary .hk-group-count {
    color: var(--hk-danger-ink); background: var(--hk-danger-soft);
  }
  /* Shopping sits directly under Overdue, so it needs to look like a different
     kind of thing rather than a second helping of the same one. Same treatment,
     warn family — matching the chip on every row inside it. */
  details.hk-group[data-bucket="shopping"] > summary .hk-group-title {
    color: var(--hk-warn-ink);
  }
  details.hk-group[data-bucket="shopping"] > summary .hk-group-count {
    color: var(--hk-warn-ink); background: var(--hk-warn-soft);
  }

  /* ── Appliances: the list stays beside the appliance ───────────────────────
     An appliance is almost always read in comparison with its siblings ("which
     one had the overdue part?"), so drilling in keeps the list rather than
     replacing it. The pane scrolls independently of the detail beside it. */
  .hk-master-detail { display: flex; align-items: flex-start; gap: 20px; }
  .hk-master {
    flex: 0 0 268px; position: sticky; top: 8px;
    /* 8px for the sticky offset, and the room that the page keeps below the pane (the
       wrap's bottom padding and the version line). A taller pane is pushed up by its
       container at the end of the page, and its first rows then sit above the window. */
    max-height: calc(100vh - 56px); overflow: auto; overscroll-behavior: contain;
  }
  .hk-detail-pane { flex: 1 1 auto; min-width: 0; }
  /* In the pane the rows are a picker, not the page: tighter, and the selected one
     is marked the way the drawer marks the row it is editing. */
  .hk-master ha-card.hk-card { margin-bottom: 6px; }
  .hk-master .hk-card-row { padding: 10px 12px; gap: 8px; }
  .hk-master .hk-row-asset > .grow { flex: 1 1 100%; }
  .hk-master ha-card.hk-card.hk-selected {
    border-left: 3px solid var(--hk-accent);
    background: var(--hk-accent-soft);
    --ha-card-border-radius: 0 var(--hk-r-row) var(--hk-r-row) 0;
  }

  /* ── Appliance sub-tabs ────────────────────────────────────────────────────
     Seven stacked sections became a page you scrolled; as tabs, each is one click
     and one URL. The strip scrolls sideways rather than wrapping, so the tab you
     want is never on a second line. */
  .hk-subtabs {
    display: flex; gap: 2px; padding: 0 8px;
    border-top: 1px solid var(--hk-line);
    background: var(--hk-page);
    overflow-x: auto; scrollbar-width: none;
  }
  .hk-subtabs::-webkit-scrollbar { display: none; }
  .hk-subtab {
    appearance: none; border: 0; background: transparent; cursor: pointer;
    font: inherit; font-size: 0.85rem; color: var(--hk-ink-2);
    padding: 12px 14px 10px; white-space: nowrap;
    border-bottom: 2px solid transparent;
    display: inline-flex; align-items: center; gap: 7px;
  }
  .hk-subtab:hover { color: var(--hk-ink); }
  .hk-subtab.active {
    color: var(--hk-accent-ink); font-weight: 500;
    border-bottom-color: var(--hk-accent);
  }
  .hk-subtab-count {
    font-size: 0.7rem; font-weight: 700; border-radius: var(--hk-r-pill);
    padding: 1px 7px; background: var(--hk-page);
    background: color-mix(in srgb, var(--hk-ink) 8%, transparent);
    font-variant-numeric: tabular-nums;
  }
  .hk-subtab.active .hk-subtab-count {
    background: color-mix(in srgb, var(--hk-accent) 22%, transparent);
  }
  /* The header card owns the tab strip, so it loses its bottom padding to it. */
  ha-card.hk-asset-head { margin-bottom: 12px; }
  ha-card.hk-asset-head .hk-subtabs { margin-top: 4px; }
  /* The first section inside a tab body already sits under the strip, so it does
     not need the leading margin a stacked section carried. */
  .hk-subtab-body > .hk-section:first-child { margin-top: 0; }

  /* Detail page */
  .hk-detailbar { display: flex; align-items: center; margin-bottom: 12px; }
  .hk-detail-card { margin-bottom: 12px; }
  .hk-detail-inner { padding: 16px; }
  .hk-detail-title {
    font-size: 1.3rem; font-weight: 500; display: flex; align-items: center;
    gap: 8px; flex-wrap: wrap;
  }
  .hk-detail-card .hk-chips { margin-top: 10px; }
  .hk-detail-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 16px; }
  /* The Done split button — one pill carrying two hit targets. The caret sits inside
     Done's own outline rather than beside it, so the pair reads as a single control
     that opens rather than as a second button someone parked next to Done. Done still
     never changes meaning or costs an extra tap.

     The caret is an ha-button carrying Done's own weight, so Home Assistant paints
     both halves from the same rule. Naming a color here was the earlier mistake: the
     task page's Done is solid accent while a list row's is a pale tonal, so a wrapper
     painted with the primary color matched the first and clashed badly on the second,
     and would clash again under anyone else's theme.

     Both halves square off and the pill wrapper rounds the pair by clipping, because
     ha-button takes a single-value radius override and rejects a four-value one. The
     menu is a sibling of that clip rather than a child: it hangs below the button, and
     the overflow that rounds the corners would cut it off.

     The seam is drawn from currentColor, which inside a filled button is its label
     color — legible against the fill whichever weight the surface uses. */
  .hk-split { position: relative; display: inline-flex; }
  .hk-split-pill {
    display: inline-flex; align-items: stretch;
    border-radius: var(--hk-r-pill); overflow: hidden;
  }
  /* A *blocked* Done is not a bare ha-button: _blockedButton wraps it in a span that
     carries the click a disabled button will not report. The pill's rules were
     direct-child only, so that wrapper kept its own rounded ends and its own height
     and the pair read as two separate controls with a gap down the middle. Reach one
     level in, and let the wrapper stretch so both halves share an edge.
     (No backticks in this file: every rule lives inside a template literal.) */
  .hk-split-pill > .hk-blocked-wrap { display: inline-flex; align-items: stretch; }
  .hk-split-pill > ha-button,
  .hk-split-pill > .hk-blocked-wrap > ha-button { --ha-button-border-radius: 0; }
  .hk-split-pill > ha-button::part(base),
  .hk-split-pill > .hk-blocked-wrap > ha-button::part(base) { box-shadow: none; }
  ha-button.hk-split-caret { --mdc-icon-size: 20px; }
  ha-button.hk-split-caret::part(base) {
    min-width: 0; padding-left: 7px; padding-right: 7px;
    border-left: 1px solid color-mix(in srgb, currentColor 28%, transparent);
  }
  /* The display below beats the user-agent rule for the hidden attribute, which is
     a plain type-less one — so without this override the menu is laid out even while
     hidden, floating over the row beneath it and swallowing its clicks. */
  .hk-defer-menu[hidden] { display: none; }
  /* The menu is anchored to whichever edge of the split is *inside* the layout, not
     always the left one. A list row puts its actions hard against the right margin,
     so a left-anchored menu starts at the row's right edge and runs 220px past the
     viewport — on a phone that is a horizontally scrolling page and half a menu. The
     detail page's actions sit at the left, where left-anchoring is the correct one.
     The max-width is the backstop for a viewport narrower than the menu itself. */
  .hk-defer-menu {
    position: absolute; top: calc(100% + 6px); left: 0; z-index: 9;
    min-width: 220px; max-width: calc(100vw - 24px); padding: 6px;
    display: flex; flex-direction: column; gap: 2px;
    background: var(--card-background-color);
    border: 1px solid var(--divider-color); border-radius: 10px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.22);
  }
  .hk-card-actions .hk-defer-menu { left: auto; right: 0; }
  /* Open in the top layer (popover="manual"). The UA rules for a popover centre it
     with an inset, a margin and a border; placeMenu() sets the left and top. */
  .hk-defer-menu:popover-open {
    position: fixed; inset: auto; margin: 0; z-index: auto;
    width: max-content; height: auto; overflow: visible;
    color: var(--primary-text-color);
  }
  .hk-defer-menu button {
    display: flex; align-items: flex-start; gap: 10px; width: 100%;
    padding: 9px 10px; border: 0; border-radius: 6px;
    background: transparent; color: var(--primary-text-color);
    font: inherit; text-align: left; cursor: pointer;
  }
  .hk-defer-menu button:hover { background: var(--secondary-background-color); }
  .hk-defer-menu button:focus-visible {
    outline: 2px solid var(--primary-color); outline-offset: -2px;
  }
  .hk-defer-menu ha-icon { flex: none; color: var(--secondary-text-color); }
  .hk-defer-text { display: flex; flex-direction: column; min-width: 0; }
  /* The verbs are not self-explanatory — which is what #268 was about — so each
     carries one line saying what it does to the schedule. */
  .hk-defer-sub { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; }
  /* The resolved date under the snooze picker: the user reads the answer rather than
     doing the arithmetic. */
  .hk-snooze-hint {
    font-size: 13px; color: var(--secondary-text-color);
    padding: 4px 2px 0; line-height: 1.4;
  }
  ${LATER_DATES_STYLES}
  ${DIALOG_CSS}
  .hk-detail-row {
    display: flex; gap: 12px; padding: 6px 0; align-items: baseline;
    border-bottom: 1px solid var(--divider-color);
  }
  .hk-detail-row:last-child { border-bottom: none; }
  .hk-detail-row .k {
    flex: 0 0 40%; max-width: 220px; color: var(--secondary-text-color);
    font-size: 0.85rem;
  }
  .hk-detail-row .v { flex: 1; min-width: 0; word-break: break-word; }
  /* Usage-meter progress: how far through the service interval this task is. */
  .hk-meter {
    height: 6px; border-radius: 3px; margin: 10px 0 4px;
    background: var(--divider-color); overflow: hidden;
  }
  .hk-meter > span {
    display: block; height: 100%; border-radius: 3px;
    background: var(--primary-color);
  }
  .hk-meter-note { color: var(--secondary-text-color); font-size: 0.85rem; }
  /* Anything linked from a detail row must *look* clickable — an anchor whose href is
     filled in asynchronously (a signed file URL) gets no default affordance, which is
     what made document links read as dead text (issue #164). */
  /* An id is a uuid: monospace so it can be read and checked character by character,
     and allowed to wrap rather than widen the card on a phone. */
  .hk-id-row .v { display: flex; align-items: center; gap: 4px; }
  .hk-id-row code {
    font-family: var(--code-font-family, monospace); font-size: 0.8rem;
    color: var(--secondary-text-color); overflow-wrap: anywhere;
  }
  .hk-id-row ha-icon-button {
    --mdc-icon-button-size: 32px; --mdc-icon-size: 18px;
    color: var(--secondary-text-color); flex: 0 0 auto;
  }
  /* The compact form, for the part and document rows. */
  .hk-id-inline { display: flex; align-items: center; gap: 2px; margin-top: 2px; }
  .hk-id-inline code {
    font-family: var(--code-font-family, monospace); font-size: 0.72rem;
    color: var(--secondary-text-color); opacity: 0.85; overflow-wrap: anywhere;
  }
  .hk-id-inline ha-icon-button {
    --mdc-icon-button-size: 24px; --mdc-icon-size: 14px;
    color: var(--secondary-text-color); flex: 0 0 auto;
  }
  .hk-detail-row .v a { color: var(--primary-color); cursor: pointer; }
  .hk-detail-row .v a:hover { text-decoration: underline; }
  /* Documents (manuals/warranties/receipts) sit in their own card, one row each. Both
     kinds — external link and uploaded file — render identically, with a comfortable
     touch target (>=44px, WCAG 2.5.5) so they're tappable on a phone. */
  .hk-doc-row .v a.hk-doc-file {
    display: inline-flex; align-items: center; gap: 6px;
    min-height: 44px; padding: 2px 0;
  }
  /* The glyphs inside a link are decoration — never a separate hit target that could
     swallow the tap meant for the anchor. */
  .hk-doc-file ha-icon, .hk-part-file ha-icon, .hk-doc-open ha-svg-icon {
    pointer-events: none;
  }
  .hk-doc-file .hk-doc-ext {
    --mdc-icon-size: 15px; flex: none; color: var(--secondary-text-color);
  }
  .hk-doc-file:hover .hk-doc-ext { color: var(--primary-color); }
  /* The editor's "Open" action is an anchor (a native navigation), sized and colored
     to sit flush with the ha-icon-buttons — Edit, Remove — beside it. */
  .hk-doc-open {
    display: inline-flex; align-items: center; justify-content: center;
    width: 48px; height: 48px; flex: none; border-radius: 50%;
    color: var(--secondary-text-color); --mdc-icon-size: 24px;
  }
  .hk-doc-open:hover { color: var(--primary-color); }
  .hk-muted { color: var(--secondary-text-color); }
  .hk-note-input {
    width: 100%; box-sizing: border-box; resize: vertical; min-height: 72px;
    padding: 8px; border-radius: 8px; font: inherit; color: var(--primary-text-color);
    background: var(--card-background-color);
    border: 1px solid var(--divider-color);
  }
  .hk-note-input:focus { outline: none; border-color: var(--primary-color); }

  /* The Steps tab (#658): the progress with its Edit button, 1 row for each step, and
     the editor. A row is a label, so a tap on the text checks the box too. */
  .hk-steps-head { display: flex; align-items: center; gap: 16px; }
  .hk-steps-progress { flex: 1; min-width: 0; }
  .hk-steps-count { font-weight: 500; font-variant-numeric: tabular-nums; }
  .hk-steps-head ha-button { flex: none; }
  .hk-steps-empty { margin: 0; color: var(--hk-ink-2); }
  .hk-steps-list, .hk-steps-rows { list-style: none; margin: 0; padding: 0; }
  .hk-steps-list { margin-top: 8px; }
  .hk-steps-list > li + li { border-top: 1px solid var(--hk-line-soft); }
  .hk-step {
    display: flex; align-items: center; gap: 12px; cursor: pointer;
    min-height: var(--hk-tap); padding: 4px 0; box-sizing: border-box;
  }
  .hk-step > input {
    flex: none; width: 20px; height: 20px; margin: 0; accent-color: var(--hk-accent);
  }
  .hk-step > span { min-width: 0; overflow-wrap: anywhere; }
  .hk-step-done > span { color: var(--hk-ink-2); text-decoration: line-through; }
  .hk-steps-editor-actions { display: flex; justify-content: flex-end; gap: 8px; }
  .hk-step-add, .hk-step-row {
    display: flex; align-items: center;
    --mdc-icon-button-size: var(--hk-tap); --ha-icon-button-size: var(--hk-tap);
  }
  .hk-step-add { margin-top: 12px; }
  .hk-step-row { margin-top: 8px; }
  .hk-steps-list > .hk-step-indented { padding-inline-start: 32px; }
  .hk-step-row.hk-step-indented { margin-inline-start: 28px; }
  .hk-step-add ha-icon-button, .hk-step-row ha-icon-button { flex: none; }
  .hk-step-remove { color: var(--hk-danger-ink); }
  .hk-step-input {
    flex: 1; min-width: 0; box-sizing: border-box; height: var(--hk-tap); padding: 0 12px;
    border: 1px solid var(--hk-line); border-radius: var(--hk-r-btn);
    background: var(--hk-surface); color: var(--hk-ink); font: inherit;
  }
  .hk-step-input:focus { outline: none; border-color: var(--hk-accent); }
  .hk-steps-hint { margin: 6px 0 0; color: var(--hk-ink-2); font-size: 0.85rem; }
  .hk-steps-error { margin-top: 8px; color: var(--hk-danger-ink); }
  .hk-steps-error:empty { display: none; }

  /* Markdown-rendered free text (notes, per-completion notes). ha-markdown brings
     its own theme-aware styles for links/code/pre; we only trim the outer margins so
     a note sits flush in its card, and cap heading sizes so a stray "# " in a note
     can't tower over the surrounding UI. .hk-md-plain is the escaped-text fallback
     used when ha-markdown could not be registered (see markdown.ts). */
  .hk-md { min-width: 0; word-break: break-word; }
  .hk-md-plain { white-space: pre-wrap; }
  .hk-md h1, .hk-md h2, .hk-md h3,
  .hk-md h4, .hk-md h5, .hk-md h6 { font-size: 1.05rem; margin: 12px 0 4px; }
  .hk-md > :first-child, .hk-md ha-markdown-element > :first-child { margin-top: 0; }
  .hk-md > :last-child, .hk-md ha-markdown-element > :last-child { margin-bottom: 0; }
  .hk-md ul, .hk-md ol { padding-inline-start: 24px; }
  .hk-md table { border-collapse: collapse; }
  .hk-md th, .hk-md td { border: 1px solid var(--divider-color); padding: 4px 8px; }
  /* Secondary-text density for notes shown as a subtitle (history rows, part rows). */
  .hk-md-compact { font-size: 0.9rem; }
  .hk-md-compact p, .hk-md-compact ul, .hk-md-compact ol { margin: 2px 0; }
  .hk-md-compact h1, .hk-md-compact h2, .hk-md-compact h3,
  .hk-md-compact h4, .hk-md-compact h5, .hk-md-compact h6 {
    font-size: 0.95rem; margin: 6px 0 2px;
  }
  /* Live preview under a notes editor — same visual language as .hk-form-hint. */
  .hk-md-preview {
    margin-top: 8px; padding: 8px 12px; border-radius: 8px;
    background: var(--secondary-background-color);
    border-left: 3px solid var(--primary-color);
  }
  .hk-md-preview-caption {
    font-size: 0.75rem; font-weight: 600; text-transform: uppercase;
    letter-spacing: 0.04em; color: var(--secondary-text-color); margin-bottom: 4px;
  }
  .hk-rel {
    display: flex; align-items: center; gap: 12px; padding: 8px 0;
    border-bottom: 1px solid var(--divider-color); cursor: pointer;
  }
  .hk-rel:last-child { border-bottom: none; }
  .hk-rel .grow { flex: 1; min-width: 0; }
  .hk-rel .hk-name { font-weight: 500; }

  .hk-hist-group { margin-bottom: 18px; }
  .hk-hist-group:last-child { margin-bottom: 0; }
  .hk-hist-head {
    display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap;
    font-weight: 500; margin-bottom: 6px;
  }
  .hk-hist-sub { color: var(--secondary-text-color); font-size: 0.85rem; font-weight: 400; }
  .hk-hist-archived {
    font-size: 0.7rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em;
    color: var(--secondary-text-color); border: 1px solid var(--divider-color);
    border-radius: 10px; padding: 1px 8px;
  }
  /* The four figures a metered task's history opens with: how much use each past
     service interval ran. Stacked label over value, not inline, because four of them
     wrap on a phone and an inline "Shortest 13,700 km" splits across the wrap. */
  .hk-hist-usage {
    display: flex; flex-wrap: wrap; gap: 4px 18px;
    margin-bottom: 10px; padding-bottom: 10px;
    border-bottom: 1px solid var(--divider-color);
  }
  .hk-hist-usage > div { display: flex; flex-direction: column; }
  .hk-hist-usage .v { font-size: 0.95rem; font-variant-numeric: tabular-nums; }
  ul.hk-hist-list { list-style: none; margin: 0; padding: 0; }
  ul.hk-hist-list li {
    padding: 2px 0; border-bottom: 1px solid var(--divider-color);
  }
  ul.hk-hist-list li:last-child { border-bottom: none; }
  .hk-hist-row { display: flex; align-items: center; gap: 12px; }
  ul.hk-hist-list .date { flex: 1; min-width: 0; }
  ul.hk-hist-list .when { color: var(--secondary-text-color); font-size: 0.85rem; white-space: nowrap; }
  .hk-hist-actions { display: flex; align-items: center; }
  ha-icon-button.hk-hist-del, ha-icon-button.hk-hist-edit, ha-icon-button.hk-hist-move,
  ha-icon-button.hk-hist-skip-del, ha-icon-button.hk-hist-skip-edit,
  ha-icon-button.hk-hist-skip-move {
    --mdc-icon-button-size: 36px; color: var(--secondary-text-color);
  }
  /* A skipped occurrence is a record of *not* doing the thing, so its row sits back
     from the completions around it: the date is muted and the chip names what it is.
     Without the chip the two kinds of row look identical, which misreads the list. */
  .hk-hist-is-skip .date { color: var(--secondary-text-color); }
  .hk-hist-skip-chip {
    font-size: 11px; font-weight: 500; line-height: 1; white-space: nowrap;
    padding: 3px 8px; border-radius: 10px;
    background: var(--secondary-background-color); color: var(--secondary-text-color);
  }
  /* The destructive one of the three reads as destructive on approach rather than at
     rest: three red trashcans down a history list is an alarm, and the row is a
     record, not a control panel. */
  ha-icon-button.hk-hist-del:hover, ha-icon-button.hk-hist-del:focus-visible,
  ha-icon-button.hk-hist-skip-del:hover, ha-icon-button.hk-hist-skip-del:focus-visible {
    color: var(--hk-danger-ink);
  }
  .hk-hist-meta {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px;
    margin: 0 0 6px 2px;
  }
  .hk-hist-chips { color: var(--secondary-text-color); font-size: 0.85rem; }
  /* The usage since the previous completion. It sits among the muted chips, so it
     takes the accent ink to separate the derived figure from the recorded one. */
  .hk-hist-delta { color: var(--hk-accent-ink); font-weight: 500; }
  /* Notes render as Markdown (a block), so give one its own full-width line under
     the cost/who chips rather than letting it share the flex row. */
  .hk-hist-note { font-size: 0.9rem; flex: 1 1 100%; min-width: 0; }
  .hk-hist-photo {
    height: 56px; width: 56px; object-fit: cover; border-radius: 8px;
    border: 1px solid var(--divider-color);
  }
  /* Completion-details dialog */
  .hk-completion-body { display: flex; flex-direction: column; gap: 12px; min-width: 320px; }

  /* The action sheet a tile or a board card opens: one full-width row per verb.
     This is a menu, not a form, so the rows are the whole surface. */
  .hk-sheet { display: flex; flex-direction: column; gap: 2px; min-width: 280px; }
  .hk-sheet-summary {
    display: flex; flex-direction: column; gap: 6px;
    padding: 0 12px 12px; margin-bottom: 6px; border-bottom: 1px solid var(--hk-line);
  }
  .hk-sheet-summary .hk-chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .hk-sheet-row {
    display: flex; align-items: center; gap: 14px; width: 100%;
    font: inherit; font-size: 0.95rem; color: var(--hk-ink);
    background: transparent; border: none; border-radius: var(--hk-r-btn);
    padding: 12px 10px; cursor: pointer; text-align: start; min-height: var(--hk-tap);
  }
  .hk-sheet-row:hover, .hk-sheet-row:focus-visible { background: var(--hk-page); }
  .hk-sheet-row ha-icon { color: var(--hk-ink-2); flex: none; }
  /* Blocked, not disabled: the row still takes a press, and answers it with the
     reason the task cannot be completed here. */
  .hk-sheet-row.hk-sheet-blocked { color: var(--hk-ink-2); }
  .hk-completion-photo-label { font-weight: 500; font-size: 0.9rem; }
  /* Task photos (#399). Every image is the 256px thumbnail; a tap opens the original.
     An image waiting for its signed URL shows the tinted box, not a broken icon. */
  .hk-head-with-cover { display: flex; gap: 16px; align-items: flex-start; }
  .hk-head-main { flex: 1; min-width: 0; }
  .hk-task-cover {
    flex: none; display: block; width: 168px; aspect-ratio: 4 / 3; border-radius: 8px;
    overflow: hidden; border: 1px solid var(--divider-color); background: var(--hk-accent-soft);
  }
  .hk-task-cover-img, .hk-photo-img, .hk-row-cover, .hk-completion-cover-img {
    display: block; width: 100%; height: 100%; object-fit: cover;
  }
  .hk-photos-card .hk-detail-inner { padding-block: 12px; }
  .hk-photo-hint { margin: 0 0 10px; color: var(--secondary-text-color); }
  .hk-photo-strip { display: flex; gap: 8px; flex-wrap: wrap; align-items: flex-start; }
  /* A tile is the photo with its buttons in a row under it, not on it: on a 96px
     photo, two buttons on top hide most of what the photo is for. */
  .hk-photo { position: relative; width: 96px; display: flex; flex-direction: column; gap: 2px; }
  .hk-photo-link {
    display: block; width: 96px; aspect-ratio: 1; border-radius: 8px; overflow: hidden;
    border: 1px solid var(--divider-color); background: var(--hk-accent-soft);
  }
  .hk-photo-badge {
    position: absolute; left: 4px; top: 4px; padding: 1px 6px; border-radius: 4px;
    font-size: 0.7rem; color: #fff; background: rgba(0, 0, 0, 0.6); pointer-events: none;
  }
  .hk-photo-actions { display: flex; justify-content: center; gap: 4px; }
  .hk-photo-actions ha-icon-button {
    --mdc-icon-button-size: 36px; --ha-icon-button-size: 36px; --mdc-icon-size: 20px;
    color: var(--secondary-text-color);
  }
  .hk-photo-add {
    width: 96px; height: 96px; align-self: flex-start; display: grid; place-content: center; justify-items: center;
    gap: 4px; border: 1.5px dashed var(--divider-color); border-radius: 8px; background: none;
    color: var(--secondary-text-color); font: inherit; font-size: 0.8rem; cursor: pointer;
  }
  .hk-photo-add:hover, .hk-photo-add:focus-visible { border-color: var(--primary-color); color: var(--primary-color); }
  .hk-photo-add[disabled] { cursor: default; opacity: 0.6; }
  .hk-photo-upload-status:not(:empty) { margin-top: 10px; }
  .hk-staged-help { margin: 10px 0 0; }
  .hk-form-photos-head .hk-section-count { margin-inline-start: 6px; }
  .hk-grow-with-cover { display: flex; gap: 10px; align-items: center; }
  .hk-grow-text { flex: 1; min-width: 0; }
  .hk-row-cover {
    flex: none; width: 40px; height: 40px; border-radius: 6px;
    border: 1px solid var(--divider-color); background: var(--hk-accent-soft);
  }
  /* The cover and the last completion photo, side by side, each with its label. */
  .hk-head-photos { flex: none; display: flex; gap: 8px; }
  .hk-head-photo { position: relative; }
  .hk-head-photos .hk-task-cover { width: 140px; }
  /* A done one-off row shows its completion photo, marked with a check. */
  .hk-row-after { position: relative; flex: none; display: block; width: 40px; height: 40px; }
  .hk-row-after .hk-row-cover { width: 40px; height: 40px; box-sizing: border-box; border-radius: 6px; }
  .hk-row-after-check {
    position: absolute; right: -4px; bottom: -4px; width: 18px; height: 18px;
    display: grid; place-content: center; border-radius: 50%;
    background: var(--success-color, #2e7d32); color: #fff;
    border: 2px solid var(--card-background-color); --mdc-icon-size: 12px;
  }
  .hk-completion-cover {
    display: flex; gap: 10px; align-items: center; padding: 8px; border-radius: 8px;
    background: var(--hk-accent-soft); color: var(--hk-accent-ink); font-size: 0.85rem;
  }
  .hk-completion-cover-link {
    flex: none; display: block; width: 56px; height: 56px; border-radius: 6px; overflow: hidden;
  }

  /* ── Phone-width tab bar ───────────────────────────────────────────────────
     Hidden by default and swapped in for ha-tab-group below the phone breakpoint,
     so exactly one navigation control exists at any width. */
  .hk-bottombar { display: none; }
  .hk-bottomtab {
    appearance: none; border: 0; background: transparent; cursor: pointer;
    font: inherit; font-size: 0.72rem; color: var(--hk-ink-2);
    flex: 1; padding: 8px 4px 0; min-height: var(--hk-tap);
    display: flex; flex-direction: column; align-items: center; gap: 7px;
  }
  .hk-bottomtab.active { color: var(--hk-accent); font-weight: 500; }
  .hk-bottomtab-mark {
    width: 26px; height: 4px; border-radius: 2px; background: transparent;
  }
  .hk-bottomtab.active .hk-bottomtab-mark { background: var(--hk-accent); }

  /* Someone who has asked their system for less motion gets none of ours. The upload
     sweep in particular is an unbounded animation that runs for the whole transfer. */
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
      transition-duration: 0.01ms !important;
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      scroll-behavior: auto !important;
    }
  }

  /* ── Responsive ────────────────────────────────────────────────────────────
     Viewport media queries, not container queries: container-type would make
     :host a containing block for fixed descendants, which is exactly what the
     bottom bar and the drawer must not be anchored to. Home Assistant collapses
     its own sidebar below ~870px, so the phone rules can run full-bleed. */
  /* No room for a rail beside the sections, and none for six expanded sections
     either. So Settings becomes two screens: an index of the six, and one section
     at a time with a back arrow — the same master/detail move an appliance makes,
     and deep-linked the same way.

     All three parts are in the DOM at every width; only these rules decide which
     shows. The layout carries a data-section attribute when the URL names one, and
     the card it names carries .hk-sec-current, so this is decidable in CSS without
     any JS reading the viewport. */
  @media (max-width: 1000px) {
    .hk-settings-layout { flex-direction: column; align-items: stretch; gap: 12px; }
    .hk-settings-rail { display: none; }
    .hk-settings-index { display: flex; }
    .hk-settings-col { max-width: none; width: 100%; }
    /* The index is the screen while no section is open. */
    .hk-settings-layout:not([data-section]) .hk-settings-col { display: none; }
    /* One section is the screen while one is. */
    .hk-settings-layout[data-section] .hk-settings-index { display: none; }
    .hk-settings-layout[data-section] .hk-settings-backbar { display: flex; }
    .hk-settings-layout[data-section] .hk-settings-col ha-card:not(.hk-sec-current) {
      display: none;
    }
    /* Both copies of the version live in the rail and the index, and with a section
       open neither is on screen — so the page-wide one is the only one left. */
    .hk-settings-layout[data-section] ~ .ver { display: block; }
  }

  /* No room for the list beside the appliance — the appliance takes the column and
     the back button in its bar is the way back to the list. */
  /* Same reasoning as the drawer below: the query measures the viewport, the panel
     gets the viewport minus HA's sidebar. Under 1000px a 268px pane plus a detail is
     two columns too many. The controls go with the pane they filter. */
  @media (max-width: 1000px) {
    .hk-master-detail { display: block; }
    .hk-master { display: none; }
    .hk-master-controls { display: none; }
    .hk-detail-pane { min-width: 0; }
    /* The sub-tabs no longer have a 700px pane to sit in, so let them scroll rather
       than clip Related and History off the edge with no cue that they exist. */
    .hk-subtabs {
      flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none;
      -webkit-overflow-scrolling: touch;
      mask-image: linear-gradient(to right, #000 calc(100% - 24px), transparent);
    }
    .hk-subtabs::-webkit-scrollbar { display: none; }
    .hk-subtab { flex: none; }
  }

  @media (max-width: 700px) {
    ha-tab-group { display: none; }
    /* 7 day buttons share the row evenly, so none wraps onto a line of its own. */
    .hk-rule-day-row { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
    .hk-day-btn { min-width: 0; padding: 0; }
    .hk-view-only-long { display: none; }
    .hk-view-only-short { display: inline; }
    /* A phone has no room beside the name, so the task cover goes full width above
       it (#399), and the photo strip scrolls sideways rather than wrapping. */
    .hk-head-with-cover { flex-direction: column; gap: 12px; }
    .hk-task-cover { width: 100%; aspect-ratio: 16 / 9; }
    .hk-head-photos { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); width: 100%; }
    .hk-head-photo:only-child { grid-column: 1 / -1; }
    .hk-head-photos .hk-task-cover { width: 100%; aspect-ratio: 4 / 3; }
    .hk-photo-strip { flex-wrap: nowrap; overflow-x: auto; padding-bottom: 4px; }
    .hk-photo, .hk-photo-add { flex: none; }
    /* Two full-size tap targets (2 x --hk-tap) still fit across a 96px tile. */
    .hk-photo-actions ha-icon-button {
      --mdc-icon-button-size: var(--hk-tap); --ha-icon-button-size: var(--hk-tap);
    }
    /* The tree toggle keeps its 24px look, but a transparent ring takes the tap
       target to --hk-tap (X11-4). */
    .hk-chevron::before {
      content: ''; position: absolute;
      inset: calc((24px - var(--hk-tap)) / 2);
    }
    /* Four figures do not fit across a 390px card. Left to wrap on their own widths
       they come out 3 and 1, which reads as one figure left over; a half-width floor
       makes it 2 and 2, so the strip stays a block rather than a ragged line. */
    .hk-hist-usage { gap: 6px 12px; }
    .hk-hist-usage > div { flex: 1 1 calc(50% - 12px); min-width: calc(50% - 12px); }
    .hk-bottombar {
      display: flex;
      position: fixed; inset-inline: 0; bottom: 0; z-index: 4;
      background: var(--hk-surface);
      border-top: 1px solid var(--hk-line);
      padding-bottom: max(8px, env(safe-area-inset-bottom));
    }
    /* Clear the bar, plus the floating Add button that sits above it. */
    .hk-wrap { padding: 12px 12px 132px; }
    /* The controls wrap onto as many rows as they need — nothing scrolls sideways,
       because a control parked off the edge of a phone screen is a control nobody
       finds. The joined segment can't wrap (it is one pill with hairlines between
       the buttons), so at this width it comes apart into separate chips, which can.
       That also survives a locale whose labels are half again as long as English. */
    .hk-controls { gap: 10px 8px; }
    /* A segment gets a row to itself and wraps within it; the dropdowns are narrow
       enough to share the row under it. */
    .hk-control:not(.hk-menu) { flex: 1 1 100%; min-width: 0; }
    .hk-menu { flex: 0 1 auto; min-width: 0; }
    .hk-seg {
      flex-wrap: wrap; gap: 8px;
      border: 0; border-radius: 0; background: transparent; overflow: visible;
    }
    .hk-seg-btn {
      border: 1px solid var(--hk-line); border-radius: var(--hk-r-pill);
      background: var(--hk-surface); padding: 9px 14px;
      min-height: var(--hk-tap); box-sizing: border-box;
    }
    /* The filter chips and the group-by dropdown are the two things a thumb reaches
       for most on a phone list, and both sat under the tap target this file defines. */
    .hk-menu { min-height: var(--hk-tap); }
    .hk-menu-select, .hk-profile-select { min-height: calc(var(--hk-tap) - 2px); }
    /* The rule above gives the search chip a row of its own, so the field takes the
       width instead of the 16ch it holds beside the pills on a desktop. */
    .hk-search { min-height: var(--hk-tap); }
    .hk-search-input {
      flex: 1 1 auto; width: auto; min-height: calc(var(--hk-tap) - 2px);
      /* 16px exactly. A WKWebView zooms the whole page when the field taking focus
         is smaller than that, and the Home Assistant companion app is a WKWebView. */
      font-size: 16px;
    }
    .hk-add-btn { --ha-button-height: var(--hk-tap); }
    /* The stock stepper and the note editor get the same 2 phone rules (X11-7): a
       thumb-size +/- target, and 16px text so that focus does not zoom the
       companion app. The pill grows to hold the larger buttons. */
    .hk-stock { height: var(--hk-tap); }
    .hk-part-move ha-icon-button { --mdc-icon-button-size: var(--hk-tap); }
    .hk-part-slot .hk-part-acc-text { margin-right: 92px; }
    .hk-stock ha-icon-button { --mdc-icon-button-size: var(--hk-tap); }
    .hk-stock-input, .hk-note-input, .hk-step-input { font-size: 16px; }
    /* 4 buttons beside the text leave too little room for it, so they go below. */
    .hk-step-row { flex-wrap: wrap; justify-content: flex-end; }
    .hk-step-row .hk-step-input { flex: 1 0 100%; }
    /* Restore only the width the joined-segment rule zeroes out. Matching that rule's
       first-child specificity here would also tie with the .active rule and, as the
       later rule, repaint the active chip's background white under white text. */
    .hk-seg-btn:first-child { border-left-width: 1px; }
    .hk-seg-btn:first-child, .hk-seg-btn:last-child { border-radius: var(--hk-r-pill); }
    .hk-seg-btn.active { border-color: var(--hk-accent); }
    .hk-controls-spacer { display: none; }
    /* Add becomes a floating action button clear of the tab bar. */
    .hk-add-btn {
      position: fixed; right: 16px; bottom: calc(72px + env(safe-area-inset-bottom));
      z-index: 5;
      --ha-button-border-radius: 14px;
      box-shadow: var(--hk-shadow-float);
      border-radius: 14px;
    }
    /* A phone row is a two-column grid: what the task is on the left (title, meta,
       how late it is, then its chips), and its one action on the right, centred on
       the whole row. Stacking everything full-width, as this did, put Done on a
       fourth line and made every row a card you scrolled through; the grid keeps a
       row to three lines for most tasks and puts the button where a thumb is. */
    .hk-card-row.hk-row-task {
      display: grid; grid-template-columns: minmax(0, 1fr) auto;
      grid-template-areas: "grow actions" "status actions" "chips actions";
      gap: 4px 10px; align-items: center; padding: 10px 8px 10px 12px;
    }
    .hk-card-row.hk-row-task > .grow { grid-area: grow; }
    .hk-status { grid-area: status; justify-self: start; }
    .hk-chips.hk-chips-inline { grid-area: chips; flex-wrap: wrap; }
    /* A row with nothing to qualify it keeps no empty line for the chips. */
    .hk-chips.hk-chips-inline:empty { display: none; }
    .hk-card-actions { grid-area: actions; align-self: center; }
    /* Thumb-sized again on a phone, where the desktop's 32px would be a miss. */
    .hk-row-task .hk-card-actions ha-button { --ha-button-height: 40px; }
    /* The spacer pushes Done to the right end of a *single-line* row; a grid has
       its own columns for that. */
    .hk-row-spacer { display: none; }
    /* Appliance rows keep the wrapping flex layout: they have no action, and at this
       width there is no room for a track beside the name. */
    .hk-card-row:not(.hk-row-task) { display: flex; flex-wrap: wrap; row-gap: 6px; }
    .hk-row-asset > .grow { flex: 1 1 100%; }
    .hk-row-asset .hk-chips, .hk-row-asset .hk-status { flex: 0 1 auto; }
    /* A companion row becomes a two-column grid on a phone: the icon beside what the
       companion is, and the buttons on a line of their own below. Side by side, the
       buttons keep their full width and the body gives up all of its own — but an
       ha-assist-chip does not become smaller than its label, so the status and preset
       chips came out of the body box and covered Edit, and Delete went past the right
       edge with no way to scroll to it. A full-width action row also makes the buttons
       large enough for a thumb, which they were not while they shared 390px with a
       name. This applies to every companion row: a suggested companion has three
       buttons, so it overflowed first. */
    .hk-companion {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      grid-template-areas: "ic body" "actions actions";
      column-gap: 12px; row-gap: 8px;
      align-items: start;
    }
    /* The flex declarations these three carry in the base rule above are inert here —
       a grid parent ignores them — but they stay, because the same classes lay the row
       out as a flex line above 700px. Do not read them as live rules for this block. */
    .hk-companion-ic { grid-area: ic; }
    .hk-companion-body { grid-area: body; }
    /* The action row is a grid area, so it has a width to wrap against. The flex-wrap
       this rule always carried could not do anything while the row was one flex line. */
    .hk-companion-actions { grid-area: actions; justify-content: flex-end; gap: 8px; }
    /* Thumb-sized again on a phone, the same as the task row above. */
    .hk-companion-actions ha-button { --ha-button-height: var(--hk-tap); }
  }

  /* ── Wide: both lists lay their parts on fixed rails ───────────────────────
     A row is a grid of fixed tracks rather than a shrink-to-fit flex line, so a chip
     starts at the same x whatever the name beside it says. Shrink-to-fit put the chip
     cluster wherever the task name happened to end — 121px of drift over the seeded
     list — and a column of ragged starts is what made a long list hard to scan.

     The tracks are anchored from the *left*, with the slack falling after the last
     one, and this is the whole reason the rails hold. A row's action column is sized
     by what is in it: Done and a caret on most rows, a caret alone where there is
     nothing to mark done, a caption where the task clears itself. Pack the tracks
     against the right and that 178px of variation moves every rail with it, which is
     the ragged list again by another route.

     Gated at the same 1150px the drawer uses, and for the same reason: a media query
     measures the viewport while the panel gets the viewport minus Home Assistant's
     ~256px sidebar. Under that the row has no width to spend on tracks and keeps the
     flex line it has always had. */
  @media (min-width: 1151px) {
    .hk-card-row.hk-row-task {
      display: grid;
      /* The name track carries a floor and the chip track absorbs the squeeze.
         Both tracks used to be the other way round, a zero-floor name track and a
         fixed chip track, which held only while the panel had the whole window. Open the drawer and the panel is ~515px against 728px of tracks, so
         every pixel of the shortfall came off the one track that could give: the
         name fell to 17px and its text stacked one letter per line.
         The chips are the right column to lose: the rule below already says a chip
         steps aside when the column cannot hold it honestly, and the detail page
         lists every chip. The name is the point of the row. */
      grid-template-columns:
        minmax(6rem, var(--hk-name-col)) minmax(0, var(--hk-chip-col))
        var(--hk-status-col) auto;
    }
    /* The grid has its own columns, so the spacer has no work left. It stays in the
       DOM — it is what pushes Done right on the flex line below this width, and the
       phone rules already expect to find it. */
    .hk-card-row.hk-row-task > .hk-row-spacer { display: none; }
    /* Left-aligned in its own track rather than right-anchored: a pill is read by
       where it starts, and "8 days overdue" beside "128 days overdue" only ever
       agreed on where it ended. */
    .hk-row-task .hk-status { justify-self: start; }
    /* The meta line is a summary, so it takes one line and ends in an ellipsis rather
       than wrapping. Wrapping made a row's height depend on how long its recurrence
       sentence happened to be, which is the ragged list again in the other axis; the
       task's page carries the whole line. */
    .hk-row-task .hk-meta {
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    /* A chip too wide for the track fades out instead of being cut through. It used
       to clip at the card's edge, where a hard cut reads as the end of the row; mid-row
       the same cut reads as a broken chip. Nothing is lost either way — the task's
       page lists every chip in full. */
    .hk-chips.hk-chips-inline:not(.hk-chips-open) {
      -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 18px), transparent);
      mask-image: linear-gradient(to right, #000 calc(100% - 18px), transparent);
    }
    /* The appliance row takes the same rails. It carries no Done, so it spends that
       width on a wider chip track and wraps inside it rather than truncating: the
       rail still lines up and nothing an appliance says about itself is lost. */
    .hk-card-row.hk-row-asset {
      display: grid;
      grid-template-columns:
        minmax(0, var(--hk-name-col)) var(--hk-chip-col-wide) var(--hk-status-col);
      align-items: center;
    }
    /* ...except in the 268px picker pane, which cannot hold three tracks. There the
       row goes back to a stack, where the chips still start at the card's left
       padding — the alignment the rails were bought for, at a width with no room for
       them. */
    .hk-master .hk-card-row.hk-row-asset { display: flex; }
    /* The whole row still opens the appliance. Splitting the row into tracks left the
       opener holding only the first one, so a click on the right two thirds of a row
       — most of it — did nothing, where before the row was one clickable block. The
       opener stretches back over the card instead.

       The chip and count tracks let their empty space fall through to it and lift only
       what is actually a target, so a device chip keeps its own destination while the
       air around it opens the appliance. Raising the whole track would hand most of
       the row back to a container with no handler on it. */
    .hk-row-asset > .grow.detail-open::after {
      content: ''; position: absolute; inset: 0;
    }
    .hk-row-asset .hk-chips, .hk-row-asset .hk-status { pointer-events: none; }
    .hk-row-asset .hk-chips > *, .hk-row-asset .hk-status > *, .hk-chevron {
      pointer-events: auto; position: relative; z-index: 1;
    }
    .hk-chevron { position: absolute; }
  }

  /* ── Narrow: the drawer becomes a bottom sheet ─────────────────────────────
     Below this width there is no room for a column beside the list, so the drawer
     covers it instead. Fixed rather than sticky here because a sheet is anchored to
     the viewport, not to the document it is covering — and unlike the desktop
     drawer it is a full overlay, so a containing-block surprise would be obvious
     rather than subtle.

     The threshold is 1150px, not the 900px the other narrow rules use, because a
     media query measures the *viewport* while the panel gets the viewport minus
     Home Assistant's ~256px sidebar. At a 1000px window the shell is ~744px and a
     clamp(340px, 40vw, 472px) drawer claims 400px of it — wider than the list left
     beside it, which then breaks task names one character per line. Anything under
     1150px has no room for two columns, whatever the viewport says. */
  @media (max-width: 1150px) {
    .hk-drawer[data-open] {
      position: fixed; inset-inline: 0; bottom: 0; top: auto; z-index: 6;
      width: auto; min-width: 0; max-height: 92dvh;
      display: flex; flex-direction: column;
      border-left: 0; border-top: 1px solid var(--hk-line);
      border-radius: 22px 22px 0 0;
      box-shadow: 0 -8px 32px color-mix(in srgb, var(--hk-ink) 26%, transparent);
      padding-top: 10px;
    }
    /* The grab handle that says "this sheet moves". Decorative — the header's
       close button is the actual affordance. */
    .hk-drawer[data-open]::before {
      content: ''; flex: none; align-self: center;
      width: 36px; height: 4px; border-radius: 2px; margin-bottom: 6px;
      background: var(--hk-line);
    }
    /* The sheet is already anchored to the viewport, so its inner panel scrolls
       within it rather than sticking to anything. */
    .hk-drawer[data-open] .hk-drawer-sticky {
      position: static; max-height: none; flex: 1 1 auto; min-height: 0;
    }
    .hk-drawer ha-card.hk-form-card { min-height: 0; }
    /* Tiles go to 2 columns: a phone is 390px wide, and a third column leaves a
       name 2 characters per line. */
    .hk-tiles { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    /* The board becomes one column at a time, swiped. The negative margin lets a
       column start at the screen edge, so the last one is reachable from under
       the floating Add button. */
    .hk-board {
      grid-auto-columns: 78vw;
      scroll-snap-type: x mandatory;
      scroll-padding-inline: 12px;
      margin: 0 -12px;
      padding: 0 12px 8px;
    }
    .hk-board-col { scroll-snap-align: start; }
    /* Every card is a finger target on a phone, whatever its content measures. */
    .hk-press { min-height: var(--hk-tap); }
    /* The list behind a full-width sheet is covered, not consulted — so it keeps
       its normal contrast rather than being dimmed under an opaque surface. */
    .hk-shell-drawer .hk-wrap:not([data-detail]) > *:not(#hk-list),
    .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list > ha-alert,
    .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list .hk-group-head,
    .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list .hk-board-head,
    .hk-shell-drawer .hk-wrap:not([data-detail]) #hk-list ha-card:not(.hk-editing) {
      opacity: 1;
    }
  }
  /* Declarative companions: the subsection at the foot of the Companions card, the
     preset picker's cards, and the add/edit dialog's sections and live preview. */
  .hk-companion-group-decl { margin-top: 20px; }
  .hk-decl-actions { display: flex; gap: 8px; flex-wrap: wrap; margin: 8px 0 4px; }
  .hk-decl-empty { color: var(--secondary-text-color); font-style: italic; padding: 8px 0; }
  /* A declarative companion row: the integration logo on a soft tile, with a badge in
     the corner for the kind of duty, and 1 meta line under the name. */
  .hk-decl-tile {
    position: relative; width: 40px; height: 40px; border-radius: var(--hk-r-row);
    background: var(--hk-page); display: grid; place-items: center;
  }
  .hk-decl-logo { width: 28px; height: 28px; object-fit: contain; --mdc-icon-size: 24px; }
  .hk-decl-shape {
    position: absolute; right: -4px; bottom: -4px; width: 20px; height: 20px;
    border-radius: var(--hk-r-pill); background: var(--hk-surface);
    border: 1px solid var(--hk-line); display: grid; place-items: center;
    color: var(--hk-ink-2); --mdc-icon-size: 13px;
  }
  .hk-decl-meta {
    display: flex; flex-wrap: wrap; column-gap: 6px; row-gap: 2px; margin-top: 2px;
    color: var(--hk-ink-2); font-size: 0.85rem;
  }
  /* The dot goes after a part, so a line that wraps ends with it and never starts with it. */
  .hk-decl-meta > span:not(:last-child)::after { content: "·"; margin-left: 6px; }
  .hk-decl-custom {
    display: inline-flex; align-items: center; height: 24px; padding: 0 10px;
    border: 1px dashed var(--hk-line); border-radius: var(--hk-r-btn);
    color: var(--hk-ink-2); font-size: 0.8rem; font-weight: 400;
  }
  .hk-decl-preset-list { display: grid; gap: 10px; min-width: min(420px, 80vw); }
  .hk-decl-preset-card {
    display: flex; align-items: center; gap: 12px; padding: 12px; text-align: left;
    border: 1px solid var(--divider-color); border-radius: 12px; cursor: pointer;
    background: var(--card-background-color); color: var(--primary-text-color);
    font: inherit;
  }
  .hk-decl-preset-card:hover:not(:disabled) { background: var(--secondary-background-color); }
  .hk-decl-preset-card:disabled { opacity: 0.55; cursor: not-allowed; }
  .hk-decl-preset-card ha-icon { flex: 0 0 auto; }
  .hk-decl-preset-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .hk-decl-preset-name { font-weight: 500; }
  .hk-decl-preset-count {
    margin-left: 8px; font-weight: 400; font-size: 0.8rem;
    color: var(--secondary-text-color); white-space: nowrap;
  }
  .hk-decl-preset-desc { color: var(--secondary-text-color); font-size: 0.9rem; }
  .hk-decl-preset-req { color: var(--warning-color); font-size: 0.85rem; }
  /* "From <companion>" on a preset that a companion registered. No border, so it
     reads as a label and not as a control. */
  .hk-preset-from {
    display: inline-block; margin-inline-start: 6px; padding: 0 8px; border-radius: 10px;
    font-size: 0.75rem; font-weight: 500; line-height: 1.5; white-space: nowrap;
    vertical-align: middle; background: var(--hk-accent-soft); color: var(--hk-accent-ink);
  }
  .hk-decl-preset-search {
    display: flex; align-items: center; gap: 8px; padding: 0 12px; margin-bottom: 12px;
    background: var(--input-fill-color, var(--secondary-background-color));
    border-bottom: 1px solid var(--secondary-text-color); border-radius: 4px 4px 0 0;
    color: var(--secondary-text-color);
  }
  .hk-decl-preset-search:focus-within { border-bottom: 2px solid var(--primary-color); }
  .hk-decl-preset-q {
    appearance: none; flex: 1; min-width: 0; border: 0; background: transparent;
    font: inherit; font-size: 1rem; padding: 12px 0; color: var(--primary-text-color);
    outline: none;
  }
  .hk-decl-preset-q::-webkit-search-cancel-button { -webkit-appearance: none; display: none; }
  .hk-decl-preset-groups { display: flex; flex-direction: column; gap: 10px; }
  .hk-decl-preset-group {
    font-size: 0.75rem; font-weight: 500; letter-spacing: 0.06em; text-transform: uppercase;
    color: var(--secondary-text-color); margin-top: 6px;
  }
  .hk-decl-preset-tasks { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
  .hk-decl-preset-task {
    font-size: 0.75rem; padding: 1px 8px; border-radius: 10px;
    background: var(--secondary-background-color); color: var(--primary-text-color);
  }
  .hk-decl-preset-empty { color: var(--secondary-text-color); padding: 8px 0; }
  .hk-decl-preset-all { align-self: flex-start; }
  /* The one-time preset suggestion dialog. A row is a <label> around a native
     checkbox, so a tap anywhere on the row toggles it. No min-width, for the
     reason given at .hk-decl-dialog-body below. */
  .hk-preset-dialog-body { margin: 0 0 12px; color: var(--secondary-text-color); }
  .hk-preset-dialog-list { display: grid; gap: 8px; }
  .hk-preset-pick {
    display: flex; align-items: center; gap: 12px; padding: 12px; min-height: 44px;
    border: 1px solid var(--divider-color); border-radius: 12px; cursor: pointer;
    box-sizing: border-box;
  }
  .hk-preset-pick:has(input:checked) {
    border-color: var(--hk-accent-line); background: var(--hk-accent-soft);
  }
  .hk-preset-pick input {
    flex: none; width: 20px; height: 20px; margin: 0; accent-color: var(--primary-color);
  }
  .hk-preset-pick ha-icon { flex: none; color: var(--hk-accent-ink); }
  .hk-preset-pick-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .hk-preset-pick-name { font-weight: 500; }
  .hk-preset-pick-desc { color: var(--secondary-text-color); font-size: 0.9rem; }
  .hk-preset-pick-count { color: var(--hk-accent-ink); font-size: 0.85rem; font-weight: 500; }
  /* The QR label dialog (panel-labels.ts). The code keeps its own white ground in
     a dark theme: a phone reads dark on light only. No min-width, for the reason
     given at .hk-decl-dialog-body below. */
  .hk-label-body { display: flex; flex-direction: column; gap: 14px; width: 100%; box-sizing: border-box; }
  .hk-label-body [hidden] { display: none !important; }
  .hk-label-preview {
    display: flex; align-items: center; gap: 14px; padding: 12px;
    border: 1px dashed var(--hk-line); border-radius: var(--hk-r-card);
  }
  .hk-label-qr { flex: none; width: 120px; height: 120px; }
  .hk-label-qr svg { display: block; width: 100%; height: 100%; }
  .hk-label-text {
    min-width: 0; display: flex; flex-direction: column; gap: 2px; color: var(--hk-ink-2);
    overflow-wrap: anywhere;
  }
  .hk-label-text .hk-label-l1 { color: var(--hk-ink); font-weight: 500; font-size: 1.05rem; }
  /* The preview follows the layout of the print (qr-labels.labelFitMode). */
  .hk-label-preview[data-fit="below"] { flex-direction: column; text-align: center; }
  .hk-label-preview[data-fit="code"] { justify-content: center; }
  .hk-label-preview[data-fit="code"] .hk-label-text { display: none; }
  .hk-label-field { display: flex; flex-direction: column; gap: 6px; font-size: 0.9rem; color: var(--hk-ink-2); }
  .hk-label-field input, .hk-label-field select {
    min-height: var(--hk-tap); box-sizing: border-box; padding: 0 10px; font: inherit; font-size: 16px;
    color: var(--hk-ink); background: var(--hk-surface);
    border: 1px solid var(--hk-line); border-radius: var(--hk-r-btn);
  }
  .hk-label-link-row { display: flex; gap: 8px; align-items: center; }
  .hk-label-link { flex: 1 1 auto; min-width: 0; font-family: var(--code-font-family, monospace); }
  .hk-label-list-head { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
  .hk-label-list-head .hk-eyebrow { flex: 1 1 auto; }
  .hk-label-list {
    display: grid; gap: 6px; max-height: 260px; overflow-y: auto; padding: 2px;
  }
  .hk-label-pick, .hk-label-check {
    display: flex; align-items: center; gap: 12px; min-height: var(--hk-tap); cursor: pointer;
    box-sizing: border-box;
  }
  .hk-label-pick {
    padding: 0 12px; border: 1px solid var(--hk-line); border-radius: var(--hk-r-row);
  }
  .hk-label-pick:has(input:checked) { border-color: var(--hk-accent-line); background: var(--hk-accent-soft); }
  .hk-label-pick input, .hk-label-check input {
    flex: none; width: 20px; height: 20px; margin: 0; accent-color: var(--hk-accent);
  }
  .hk-label-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .hk-label-lines {
    border: 0; margin: 0; padding: 0; display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 12px;
  }
  .hk-label-lines legend { padding: 0; margin-bottom: 4px; }
  .hk-label-hint { margin: 0; font-size: 0.85rem; color: var(--hk-ink-2); }
  /* A phone dialog is too narrow for the sheet name beside the skip field. */
  @media (max-width: 700px) {
    .hk-label-grid { grid-template-columns: minmax(0, 1fr); }
  }
  /* No min-width: an ha-dialog is a fixed width (580px at its default "medium"),
     so a body wider than that dialog's content box does not widen the dialog — it
     overruns it. A 560px floor put every row 28px past the right padding edge, and
     the switches on the Enabled and Auto-clear rows were clipped by the dialog's
     own border. Fill the box instead. */
  .hk-decl-dialog-body { width: 100%; box-sizing: border-box; gap: 8px; }
  .hk-decl-dialog-body ha-form { display: block; }
  .hk-decl-section-title {
    font-size: 0.75rem; font-weight: 600; color: var(--secondary-text-color);
    text-transform: uppercase; letter-spacing: 0.04em; margin-top: 8px;
  }
  .hk-decl-preview {
    padding: 12px; border: 1px dashed var(--divider-color); border-radius: 12px;
    background: var(--secondary-background-color); font-size: 0.85rem;
    max-height: 260px; overflow-y: auto; margin-top: 8px;
  }
  .hk-decl-preview-header { font-weight: 500; margin-bottom: 6px; }
  .hk-decl-preview-row {
    padding: 6px 0; border-bottom: 1px solid var(--divider-color);
    display: flex; align-items: center; gap: 8px;
  }
  .hk-decl-preview-text { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .hk-decl-preview-row:last-child { border-bottom: none; }
  /* A template trigger's rows carry a verdict chip between the text and the Exclude
     button. The chip does not shrink or wrap, so on a phone the task name wraps under
     itself in the flexible text block and the chip stays in view. */
  .hk-decl-chip {
    flex: none;
    font-size: 0.72rem; font-weight: 500; border-radius: var(--hk-r-pill);
    padding: 2px 10px; white-space: nowrap;
  }
  .hk-decl-chip.due { background: var(--hk-accent-soft); color: var(--hk-accent-ink); }
  .hk-decl-chip.quiet {
    background: color-mix(in srgb, var(--hk-ink) 8%, transparent); color: var(--hk-ink-2);
  }
  .hk-decl-chip.bad { background: var(--hk-danger-soft); color: var(--hk-danger-ink); }
  .hk-decl-preview-name { font-weight: 500; }
  .hk-decl-preview-eid {
    color: var(--secondary-text-color); font-family: monospace; font-size: 0.8rem;
  }
  .hk-decl-preview-empty { color: var(--secondary-text-color); font-style: italic; }
  /* Exclude / Include on a preview row (#373). A plain button, so it is a real tab
     stop; the text hides on a phone and the icon keeps a 44px tap target. */
  .hk-decl-toggle {
    flex: none; display: inline-flex; align-items: center; gap: 4px;
    border: 0; background: transparent; color: var(--secondary-text-color);
    font: inherit; font-size: 0.8rem; cursor: pointer;
    border-radius: 999px; padding: 4px 10px; min-height: 32px;
    --mdc-icon-size: 18px;
  }
  .hk-decl-toggle:hover { background: var(--divider-color); color: var(--primary-text-color); }
  .hk-decl-toggle:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
  .hk-decl-include { color: var(--hk-accent-ink); }
  .hk-decl-excluded {
    margin-top: 8px; padding-top: 6px; border-top: 1px solid var(--divider-color);
  }
  .hk-decl-excluded-head { font-weight: 500; color: var(--secondary-text-color); }
  .hk-decl-excluded-row .hk-decl-preview-eid { text-decoration: line-through; }
  /* The More filters row: one button, title over a summary of what is set. */
  .hk-decl-more {
    display: flex; align-items: center; gap: 8px; width: 100%;
    margin-top: 4px; padding: 10px 2px; text-align: start;
    border: 0; border-block: 1px solid var(--divider-color);
    background: transparent; color: var(--primary-text-color);
    font: inherit; cursor: pointer;
  }
  .hk-decl-more:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .hk-decl-more-text { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .hk-decl-more-title { font-weight: 500; }
  .hk-decl-more-summary { font-size: 0.8rem; color: var(--secondary-text-color); }
  .hk-decl-more-chevron { color: var(--secondary-text-color); transition: transform 0.15s; }
  .hk-decl-more[aria-expanded='true'] .hk-decl-more-chevron { transform: rotate(180deg); }
  .hk-decl-more-body { padding-top: 4px; }
  .hk-decl-more-body .hk-indent { margin-top: 12px; }
  .hk-decl-keys { display: flex; flex-direction: column; gap: 6px; }
  .hk-decl-key-row {
    display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto;
    gap: 8px; align-items: center;
  }
  .hk-decl-key-head {
    font-size: 0.78rem; color: var(--secondary-text-color);
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 48px;
  }
  .hk-decl-key-input {
    appearance: none; font: inherit; min-width: 0; box-sizing: border-box;
    padding: 10px 12px; border: 0; border-bottom: 1px solid var(--secondary-text-color);
    border-radius: 4px 4px 0 0; background: var(--input-fill-color, var(--secondary-background-color));
    color: var(--primary-text-color); outline: none;
  }
  .hk-decl-key-input:focus-visible { border-bottom: 2px solid var(--primary-color); padding-bottom: 9px; }
  .hk-decl-key { font-family: var(--code-font-family, monospace); font-size: 0.85rem; }
  .hk-decl-key-remove { color: var(--secondary-text-color); }
  .hk-decl-key-add { align-self: flex-start; }
  .hk-decl-keys-rows { display: flex; flex-direction: column; gap: 6px; }
  .hk-decl-keylist {
    display: flex; flex-direction: column; gap: 8px; margin-top: 6px; padding: 10px 12px;
    border: 1px solid var(--divider-color); border-radius: 12px;
  }
  /* Not redundant with the user agent's own [hidden] rule: the class above sets a
     display of its own, and the class wins. */
  .hk-decl-keylist[hidden] { display: none; }
  .hk-decl-keylist-head { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: baseline; justify-content: space-between; }
  .hk-decl-keylist-title { font-weight: 500; }
  .hk-decl-keylist-note { font-size: 0.8rem; color: var(--secondary-text-color); }
  .hk-decl-keylist-q {
    appearance: none; font: inherit; min-width: 0; padding: 7px 12px; border-radius: 18px;
    border: 1px solid var(--divider-color); background: var(--card-background-color);
    color: var(--primary-text-color); outline: none;
  }
  .hk-decl-keylist-q:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
  .hk-decl-keylist-options {
    display: flex; flex-direction: column; max-height: 280px; overflow-y: auto;
    border-top: 1px solid var(--divider-color);
  }
  .hk-decl-keyopt {
    display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 10px; align-items: center;
    width: 100%; padding: 8px 4px; border: 0; border-bottom: 1px solid var(--divider-color);
    background: none; color: inherit; font: inherit; text-align: left; cursor: pointer;
  }
  .hk-decl-keyopt:hover, .hk-decl-keyopt[aria-pressed='true'] { background: var(--secondary-background-color); }
  .hk-decl-keyopt:focus-visible { outline: 2px solid var(--primary-color); outline-offset: -2px; }
  .hk-decl-keyopt ha-icon { color: var(--primary-color); }
  .hk-decl-keyopt-text { display: flex; flex-direction: column; min-width: 0; }
  .hk-decl-keyopt-key { font-family: var(--code-font-family, monospace); font-size: 0.84rem; overflow-wrap: anywhere; }
  .hk-decl-keyopt-ex { font-size: 0.8rem; color: var(--secondary-text-color); overflow-wrap: anywhere; }
  .hk-decl-keyopt-count { font-size: 0.75rem; color: var(--secondary-text-color); white-space: nowrap; }
  /* The preset summary at the top of the companion form. */
  .hk-preset-summary {
    display: flex; flex-direction: column; gap: 8px; padding: 12px 14px; margin-bottom: 8px;
    border: 1px solid var(--hk-accent-line); border-radius: 12px; background: var(--hk-accent-soft);
  }
  .hk-preset-summary-head { display: flex; align-items: center; gap: 10px; }
  .hk-preset-summary-icon {
    flex: none; width: 36px; height: 36px; border-radius: 10px;
    display: inline-flex; align-items: center; justify-content: center;
    background: var(--hk-surface); color: var(--hk-accent-ink);
  }
  .hk-preset-summary-title { display: flex; flex-direction: column; min-width: 0; }
  .hk-preset-summary-kicker {
    font-size: 0.7rem; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
    color: var(--hk-accent-ink);
  }
  .hk-preset-summary-name { font-weight: 500; overflow-wrap: anywhere; }
  .hk-preset-summary-desc { margin: 0; line-height: 1.45; }
  .hk-preset-summary-tasks { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
  .hk-preset-summary-label { font-size: 0.8rem; color: var(--secondary-text-color); margin-right: 4px; }
  .hk-preset-summary-tasks .hk-decl-preset-task { background: var(--hk-surface); }
  .hk-preset-summary-changed {
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px;
    border-top: 1px solid var(--hk-accent-line); padding-top: 8px;
  }
  .hk-preset-summary-changed[hidden] { display: none; }
  .hk-preset-summary-chip {
    font-size: 0.8rem; font-weight: 500; padding: 2px 10px; border-radius: 999px;
    background: var(--hk-warn-soft); color: var(--hk-warn-ink);
    border: 1px solid color-mix(in srgb, var(--hk-warn) 45%, transparent);
  }
  .hk-preset-summary-reset {
    margin-left: auto; min-height: var(--hk-tap, 44px); padding: 0 8px; border: 0; border-radius: 8px;
    background: none; color: var(--hk-accent-ink); font: inherit; font-weight: 500; cursor: pointer;
  }
  .hk-preset-summary-reset:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
  .hk-preset-summary-note { flex-basis: 100%; font-size: 0.8rem; color: var(--secondary-text-color); }
  .hk-decl-reading {
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin-top: 4px;
    font-size: 0.8rem; color: var(--secondary-text-color);
  }
  .hk-decl-reading-bar {
    flex: 0 0 80px; height: 6px; border-radius: 3px; overflow: hidden;
    background: var(--hk-line);
  }
  .hk-decl-reading-bar > span { display: block; height: 100%; background: var(--hk-accent); }
  .hk-decl-preview-key {
    display: inline-block; margin-top: 2px; font-family: var(--code-font-family, monospace); font-size: 0.72rem;
    padding: 0 6px; border-radius: 8px; background: var(--card-background-color);
    color: var(--secondary-text-color);
  }
  @media (prefers-reduced-motion: reduce) {
    .hk-decl-more-chevron { transition: none; }
  }
  @media (max-width: 700px) {
    .hk-decl-toggle { min-width: 44px; min-height: 44px; justify-content: center; padding: 0; }
    .hk-decl-toggle-text { display: none; }
    /* 16px exactly, so the companion app's WKWebView does not zoom on focus. The key
       and its name stack, since two boxes side by side leave each too narrow to read. */
    .hk-decl-key-input, .hk-decl-preset-q, .hk-decl-keylist-q { font-size: 16px; }
    .hk-decl-keylist-options { max-height: none; }
    .hk-decl-keyopt { min-height: 44px; }
    .hk-decl-key-row { grid-template-columns: minmax(0, 1fr) auto; }
    .hk-decl-key-row .hk-decl-key-name { grid-column: 1; grid-row: 2; }
    .hk-decl-key-row .hk-decl-key-remove { grid-column: 2; grid-row: 1 / span 2; }
    .hk-decl-key-row + .hk-decl-key-row { border-top: 1px solid var(--divider-color); padding-top: 8px; }
    .hk-decl-key-head { display: none; }
  }

  /* The task list bar on a phone (#488). Last in the sheet, because it overrides the
     phone rules of the control row above: Search shares its row with 2 buttons
     instead of taking a row of its own. The Filters button and the chips always
     show, the filter controls show only when they are open, and the spend button
     takes the place of the strip. */
  @media (max-width: 700px) {
    .hk-listbar { margin: 0 -12px; padding: 0 12px; }
    .hk-listbar-row { gap: 8px; }
    .hk-listbar-row .hk-search { flex: 1 1 auto; }
    .hk-listbar .hk-listbar-row .hk-filters-btn,
    .hk-listbar-row .hk-spend-btn { display: inline-flex; min-height: var(--hk-tap); }
    .hk-listbar > .hk-active-filters:not(:empty) { display: flex; }
    .hk-list-controls:not([data-open]) { display: none; }
    #hk-list .hk-spend-compact { display: none; }
  }

  /* The Parts mode of the Appliances tab ('panel-parts.ts'). One markup: a table of
     6 columns on a wide screen, and a card for each part on a phone. */
  .hk-pt-filters { margin-bottom: 12px; }
  .hk-pt-card { display: block; overflow: hidden; }
  .hk-pt-head, .hk-pt-row {
    display: grid; align-items: center; gap: 4px 12px; padding: 10px 16px;
    grid-template-columns: minmax(0, 2.2fr) 7.5rem 14rem 6rem 9rem minmax(0, 1.3fr);
  }
  .hk-pt-head {
    font-size: 0.69rem; font-weight: 700; letter-spacing: 0.09em; text-transform: uppercase;
    color: var(--hk-ink-2); border-bottom: 1px solid var(--hk-line);
  }
  .hk-pt-group-title {
    margin: 0; padding: 8px 16px; background: var(--hk-page);
    border-bottom: 1px solid var(--hk-line);
  }
  .hk-pt-row { border-bottom: 1px solid var(--hk-line-soft); min-width: 0; }
  .hk-pt-group:last-child .hk-pt-row:last-child { border-bottom: 0; }
  .hk-pt-row.low { box-shadow: inset 3px 0 0 var(--hk-danger); }
  .hk-pt-cell { min-width: 0; display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
  .hk-pt-part { display: block; }
  .hk-pt-title { font-weight: 600; overflow-wrap: anywhere; }
  .hk-pt-name { color: var(--hk-accent-ink); text-decoration: none; }
  .hk-pt-name:hover { text-decoration: underline; }
  .hk-pt-sub { font-size: 0.8rem; color: var(--hk-ink-2); overflow-wrap: anywhere; }
  .hk-pt-by-appliance .hk-pt-asset { display: none; }
  .hk-pt-none { color: var(--hk-ink-2); }
  .hk-pt-stock { flex-direction: column; align-items: flex-start; gap: 6px; }
  .hk-pt-buy {
    color: var(--hk-accent-ink); font-size: 0.85rem; font-weight: 600;
    min-height: 24px; display: inline-flex; align-items: center;
  }
  .hk-pt-row .hk-pt-next { font-size: 0.88rem; color: var(--hk-ink-2); }
  .hk-mode .hk-seg-btn { min-width: 6.5rem; justify-content: center; }
  @media (max-width: 700px) {
    .hk-pt-head { display: none; }
    .hk-pt-card { background: transparent; box-shadow: none; border: 0; overflow: visible; }
    .hk-pt-group-title { background: transparent; border: 0; padding: 12px 2px 4px; }
    .hk-pt-row {
      grid-template-columns: minmax(0, 1fr) auto;
      grid-template-areas: "part stock" "type status" "reorder next";
      background: var(--hk-surface); border: 1px solid var(--hk-line);
      border-radius: var(--hk-r-row); margin-bottom: 8px; padding: 12px;
    }
    .hk-pt-part { grid-area: part; }
    .hk-pt-stock { grid-area: stock; align-items: stretch; }
    .hk-pt-type { grid-area: type; }
    .hk-pt-status { grid-area: status; justify-content: flex-end; }
    .hk-pt-reorder { grid-area: reorder; font-size: 0.85rem; color: var(--hk-ink-2); }
    .hk-pt-next { grid-area: next; justify-content: flex-end; text-align: right; }
    .hk-pt-reorder::before { content: attr(data-label) ": "; }
    .hk-pt-by-appliance .hk-pt-asset { display: block; }
    .hk-meter.hk-part-meter.hk-pt-meter { width: 100%; }
    .hk-pt-buy { min-height: var(--hk-tap); }
    .hk-pt-filters .hk-seg { flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; }
    .hk-pt-filters .hk-seg-btn { flex: none; }
    .hk-parts-controls .hk-menu { flex: 1 1 0; }
    .hk-parts-controls .hk-menu-select { width: 100%; max-width: none; }
    .hk-mode .hk-seg { display: flex; width: 100%; flex-wrap: nowrap; gap: 0; border: 1px solid var(--hk-line); border-radius: var(--hk-r-pill); overflow: hidden; background: var(--hk-surface); }
    .hk-mode .hk-seg-btn { flex: 1 1 0; border: 0; border-left: 1px solid var(--hk-line); border-radius: 0; }
    .hk-mode .hk-seg-btn:first-child { border-left: 0; border-radius: var(--hk-r-pill) 0 0 var(--hk-r-pill); }
    .hk-mode .hk-seg-btn:last-child { border-radius: 0 var(--hk-r-pill) var(--hk-r-pill) 0; }
    .hk-mode .hk-seg-btn.active { background: var(--hk-accent-soft); color: var(--hk-accent-ink); }
  }
`;
