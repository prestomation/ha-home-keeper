---
title: Frontend rules
summary: Rules for the panel and the card - routing, markup, styles, layout, accessibility and HA elements.
---

# Frontend rules

How the panel and the card work is in [frontend](../../docs/design/frontend.md).

## Routing

- **The URL is the source of truth.** Every page maps to a URL under `/home-keeper`. The
  `set route` setter is the only place that changes `_view` or `_detail`. Never set them
  directly to navigate.
- Navigate with `_navigate(location, replace?)`. Opening a detail pushes. Switching a tab,
  closing a detail or deleting an object replaces.
- Keep `parseRoute` and `buildPath` pure in `utils.ts`. An unknown path falls back to the
  task list. A detail URL for a deleted object shows the gone notice.
- **Build every panel link with `buildPath`**, also in the card. It encodes each segment, so an
  id with any text, `..` or `parts` comes back from the URL the same.
- **A companion tab owns the URLs below `/home-keeper/<id>`.** A first segment with the
  shape of a tab id waits for the tab list, then falls back to the task list. A move inside
  the open tab only sets the element's `route`, with no redraw. A tab moves only through
  `host.navigate`, which calls `_navigate`. A new panel page takes its first segment from
  `FUTURE_TAB_IDS`. To add another segment, first add it to `RESERVED_TAB_IDS` in
  `utils.ts` and `panel_tabs.py` in a release before the page. The entry of a tab can
  move (tab bar, menu, launcher), because the contract fixes only the URL.
- **A new URL segment keeps old URLs working.** Appliance devices store
  `/appliances/<id>` in `configuration_url`. `buildPath` leaves the default tab out.
- Forms are not deep-linked. Opening the edit drawer does not change the URL, except an
  edit on another view (`_navigate` plus `_pendingEdit`). Mount the drawer in `_hydrate`
  before the task-detail early return.
- `utils.navigateTo` leaves the panel. A control that leaves carries the
  `.hk-chip-ext` mark.
- A device chip on a task opens the appliance page in the panel. On an appliance it opens
  the device page. `assetForTask` in `utils.ts` is the 1 ranking for a task's appliance.
  The card's device chip does the same. For a non-admin, a chip that opens a `/config`
  page is not a link, because Home Assistant does not let that user open it.

## Markup and text

- Escape all user content with `escapeHTML` before it goes into `innerHTML`.
- The frontend has no runtime dependencies. The Rollup config has no `node-resolve` plugin.
- A third-party module that the panel needs is vendored into `src/` with its license
  header and a note on the changes, as `qrcodegen.ts` is. Do not edit a vendored file.

### Markdown

- Every notes field renders as Markdown through `markdown.ts` (`markdownBlock`,
  `wireMarkdown`) and HA's `ha-markdown`. Never bundle a parser.
- `ha-markdown` loads lazily. Always keep the escaped-text fallback working.
- **Never render the page because a Home Assistant component arrived late.** It upgrades in
  place. A render removes the focus and the work of the user. For the same reason, a load
  never replaces an overlay that opened while it ran: render through `_renderAfterLoad`.
- Store Markdown source, never HTML. Debounce a preview and update it in place.

## Styles

- **Every rule reads a `--hk-*` token. No rule writes a literal color.** Each token
  resolves to a Home Assistant theme variable or a `color-mix()` of one.
- **Set a button's weight with `btnAttrs()` or `setBtnWeight()`** (`utils.ts`). Never write
  `ha-button` attributes by hand, and never use `raised` or `destructive`: `ha-button`
  reads only `appearance`, `variant` and `size`. 1 primary action per surface. Cancel is
  `tertiary`. `danger-primary` is only for a surface whose whole job is a delete.
- Pair each `*-soft` token with a `*-ink` token for its label. Check a color pair against
  rendered pixels in both themes.
- Status chips have no outline. The row's action has the ring.
- **A control keeps its whole outline.** A bordered or ringed child of a box with
  `overflow: hidden` and a radius takes the same round corner, or the clip cuts its outline.
  A border never has a transparent side, except a 1-side seam. `tests/e2e/outline-audit.ts`
  finds both on each view at desktop and phone width. A cut made on purpose has `data-hk-cut`.
- Style inside an HA element through its `::part`, keyed on `data-hk-weight`.
- Reuse `.hk-eyebrow` and `.hk-indent`. Do not restate their rules.
- Both list rows use the same fixed tracks (`--hk-chip-col`, `--hk-status-col`). A chip
  strip holds 1 element per chip.
- **The chip that leads a task row's strip is never cut off.** The order is the count of
  steps, the tag chip of a task that needs a scan, then the stock chip. The rest wait behind
  "+n". A task that takes several parts shows 1 "N parts" chip. The task page shows 1 per part.

## Layout

- **Only CSS picks the layout.** Breakpoints are viewport `@media` queries. Nothing in
  `_render()` or `_hydrate()` reads the viewport. A route can render differently by width.
- **Never put `container-type` on `:host`.** It anchors fixed children to the content.
- Prefer `position: sticky` for panes. Use `fixed` only for a true viewport overlay.
- Breakpoints: 1150px (drawer becomes a bottom sheet), 1000px (Settings index, appliance
  pane steps aside), 700px (phone). A breakpoint about panel width adds about 250px for
  the HA sidebar.
- Never dim a container whose child must stay bright. Fade the elements one by one.
- Dimming is not disabling. Use `inert` where the drawer covers the list.
- **A bar that pins on scroll gets its state from an `IntersectionObserver`** on a sentinel
  above it, set as an attribute in place. Never render on scroll (`_observeBar`).
- **A folded filter stays visible.** Each active filter of the task list shows as a chip
  with a clear button while its control is folded (`list-bar.activeListChips`).

## Accessibility

- `_render()` restores focus through `_focusKey()` and `_restoreFocus()`. Give every
  control a stable `data-*` attribute.
- Focus an HA element through `_focus()`, never `el.focus()`.
- **Open and close a dialog, form, sheet or menu through `_openOverlay` and `_closeOverlay`**
  (`overlay-state.ts`). Never add an `open` flag. `_busy()` is the 1 busy rule. Pass the opener
  when a click opens it, because a click does not focus a button in every browser. A document
  Escape handler acts only for the top overlay (`_onTop`).
- State shown by color has a text equivalent.
- Do not declare a widget role that you have not implemented. Navigation between URLs is
  buttons with `aria-current="page"`.
- `tests/e2e/tests/a11y.spec.ts` pins these rules.

## Task actions

- **`utils.isMonitoredDormant` is the 1 rule for "no Done".** The task page, the list and
  the card read it. Do not write the rule again on a surface.
- A dormant usage meter and a counted wear item's replacement task keep Done, because an
  early completion is real work.
- `card-filter.statusBucket` is a section rule and does not read that predicate.
- `sourceOwnedTask` lists the tasks that a reconciler owns wholly. They offer no Edit or
  Duplicate. A source-owned caption names its source.
- A declarative-companion task is managed. Edit shows only the unlocked fields, and the
  page adds **Edit companion**.
- Home Keeper is never the target of an "Edit in X" link. Check the domain against
  `utils.HK_DOMAIN` first.

## Forms

- **1 `ha-form` per section**, seeded with `pickFormData(data, section.fields)`. A change
  handler checks that a field is present before it reads it.
- A field that another field reveals lives in a dependent `ha-form` whose `schema` is set
  in place. Never call `_render()` from a `value-changed` handler.
- A collapsible is a native `details` with the panel's summary parts. Keep open state in
  panel state.
- Keep `hk-task-form` on the wrapper `<div>`. A test dispatches `value-changed` at the
  section that owns the field.
- A failed action shows inline next to its control and in a `_toast(...)`.
- **An edit form sends only what the user changed.** Keep the record as it was at the opening and
  send `form-changes.changesToSend`. Never send a whole record or list: a completion, a service or
  a second user can change it while the form is open. Dependent fields go in `FIELD_GROUPS`.
- **Guard each write button with `guardWrite`**, so a double press sends 1 request. A
  control that saves on each tap merges the taps into 1 save (`stock-stepper.ts`).
- **A busy dialog waits for a call with a time limit** (`utils.withTimeout`), so a call that
  never answers does not keep it busy.
- An autosave debounce runs its pending save when the panel leaves the page (`pagehide`).
- A backend limit that the panel checks is mirrored in `limits.ts` and guarded by
  `tests/unit/test_upload_limit_parity.py`. The backend stays the authority.

## Destructive actions

- **An action that loses data or is hard to reverse asks first, through `confirmDestructive`**
  (`panel-dialogs.ts`). The card uses the same dialog through `mountConfirm`. An action that is
  easy to reverse (archive, snooze, a stock step) asks nothing. There is no undo toast.
- Put the item's name in the title and the action word in `confirmLabel` ("Delete task").
  Give a `body` only when it says what is lost, with real counts. The default is "This cannot
  be undone." The dialog is an `alertdialog`: Cancel holds the keyboard, and Escape and a tap
  outside cancel. Style it with `--hk-confirm-*` tokens, never inline.
- `destructive-scan-parity.test.js` fails on a call of a delete, remove or replace function
  outside `confirmDestructive`. An exception needs an `ALLOW` entry with a reason.
  It also fails on a `home_keeper/delete_*` command outside `api.ts`: call the helper.

## Documents and files

- `AssetDocument` is a union on `kind`. Every surface uses the `documents.ts` helpers.
  Never write `doc.kind === 'file' ? … : …` at a call site.
- **Open a file with a real `<a href>` that is signed before the tap**
  (`SignedUrlCache`). Never call `window.open` after an `await`: iOS blocks it. Give the
  tap target at least 44px.

## Modules

- `panel.ts` holds the element. Each region is a flat `panel-*.ts` module that exports
  free functions over `PanelHost` (`panel-host.ts`). No classes, mixins or shims.
- `PanelHost` is the coupling surface. Prefer an argument to a new member.
- New modules stay flat in `src/`. Several gates read `src/*.ts` without recursion.
- Pure logic that earns direct tests goes in an on-surface module (`utils`, `forms`,
  `documents`, `card-filter`), not in a `panel-*.ts` module.

## Preferences

- **A choice about this screen is per-browser**: localStorage through the `LS_*` keys in
  `panel-types.ts`. **A choice about the person is per-user**: HA frontend user data under
  `home_keeper_<pref>`.
- A user-data key and its values are a one-way door. Store a choice that can grow as a
  string, never a boolean, and read an unknown value as the default.
- A `localStorage` key that is not there leaves the choice of this visit as it is. A browser
  that refuses writes must not lose a choice on a return to the panel.

## Home Assistant elements

- **Use only HA elements that a custom panel page registers.** The rest is plain DOM and theme
  variables. `tests/e2e/tests/ha-components.spec.ts` checks each `ha-*` tag in `src/`.
- **An element that Home Assistant does not load on each page gets a loader** in
  `ha-components.ts`. A page of Home Assistant that has it today can lose it tomorrow (#746).
- **Probe a real element before you design against it.** `observedAttributes` tells you
  what it still reads. Assert on rendered pixels, not markup, where HA draws.
- Build an `ha-dialog` with `makeDialog` from `dialogs.ts`. Do not write a new one. The
  confirmation is a body-level scrim (`confirm-dialog.ts`), not an `ha-dialog`.
- **Never tear down the panel or the card resource on unload.** Most unloads are half of a
  reload. Remove them in `async_remove_entry`, and the panel also for a disabled entry.
- **The card loads by 1 path per install.** A Lovelace resource in storage mode.
  `add_extra_js_url` only in YAML mode or when the resource write fails. Never both.
  `card_resource.py` plans the change, and `card.py` applies it.
