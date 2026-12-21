# Tender Desk design spec (iTES-aligned)

Reference: iTES (https://ites.vanshraja.me/), the authority-side app. Tender Desk is the bidder side of the
same idea: VGIL looks at many incoming tenders and decides which to bid for. The two apps should feel like
siblings: same type, canvas, cards, chips and table treatment.

## Direction

Calm, plain and readable. One blue accent. White cards on a light grey canvas. Status colour (green, amber,
red) only where it means something, at most one status pill per row. Every screen opens with one sentence
saying what it shows and how it relates to the tender. Detail lives behind a row expand (chevron on the
right) or in the source drawer, never in the first glance.

## Tokens (src/styles/tokens.css, do not edit, use the variables)

- Type: `Sen` for everything (loaded from Google Fonts in index.html), `JetBrains Mono` only for tender
  references and numeric codes. Scale: `--fs-caption` 12, `--fs-meta` 13, `--fs-body` 14, `--fs-row` 15,
  `--fs-card` 16, `--fs-section` 18, `--fs-page` 22. **Nothing that a reviewer reads is below 13 px; body
  copy is 14 px.** Uppercase labels are 12 px, weight 700, letter-spacing .05–.07em, colour `--faint` or
  `--muted`.
- Colour: `--canvas #f6f7f9`, `--surface #fff`, `--line #e2e8f0`, `--heading #0b1220`, `--body #334155`,
  `--muted #64748b`, `--faint #94a3b8`, `--brand #2563eb` (+ `--brand-soft`). Status: `--ok*`, `--warn*`,
  `--bad*`. `--amend*` (violet) is used only for "Amended" markers, nothing else.
- Spacing: `--sp-1..8` = 4, 8, 12, 16, 20, 24, 32. Gap between cards 20. Card padding 20 (heads 16×20).
- Radius: cards 14 (`--r-lg`), buttons/inputs 10, chips pill, source chips 6.
- Shadow: `--shadow-card` on cards only.

## Shared components (src/styles/base-components.css, do not edit)

- `.card` > `.card-head` (h3 16px/700 + `.card-sub` 13px muted + `.card-actions`) > `.card-body`.
- Brief card (iTES hero): white card with a 4 px blue left border, small uppercase blue eyebrow,
  18–20 px bold title, 14–15 px plain-English summary.
- Key-details list (iTES "Key details"): `.kv` rows, label left 13px/700 muted, value right 14px heading,
  hairline between rows, 12px vertical padding.
- Tables: header 12px uppercase `--faint` on white, cells 14px with 14×16 padding, hairline rows, no zebra.
  Row title 15px/700 heading. Row code (PQ-1, TQ-2, sl. no.) 13px brand coloured, mono.
  Important text never truncated with ellipsis in a table cell; long text wraps, or is clamped to 2
  lines with the full text in the expanded row.
- Expandable rows: chevron at the far right (rotates on open), expanded area on `--subtle` background,
  indented to the title column.
- Source chips `.src-chip` ("RFP p.12", "A1 p.1"): soft blue pill, 12px/700, opens the drawer.
- Status pills `.chip.tone-ok|warn|bad|info|amend|muted`: 24px tall, 12px/700. Max one per row.
- Buttons `.btn`, `.btn.primary`, `.btn.small` (32px), `.btn.ghost`. Filter pills `.pill-toggle`
  (selected = dark filled, like iTES "All"). `.segmented` for 2–5 way switches.
- Inputs/search 38px tall, 10px radius.

## Information architecture

Sidebar = app-level only: Active pipeline, Discarded, Add/import, then the tender list. Never per-tender
sections.

Inside a tender: a header (authority eyebrow, short title, method chip, bid stage pill, Report PDF/Print)
and one row of horizontal tabs that must fit 1000–1440 px with no sideways scroll:

| Tab | Route key | Contents |
|---|---|---|
| Overview | `overview` | Brief card (headline deadline/EMD/method + link to Dates & fees), "Where this bid stands" stepper, key details, how bids are evaluated |
| Dates & fees | `dates` | All dates (with the opening-date verify note), fees & securities with sources, submission & participation |
| Eligibility | `eligibility` | Bid-stage eligibility with "Can we qualify?" marking; filter to other stages |
| Technical | `technical` | Marks table (tree), optional self-scores |
| Amendments | `amendments` | What changed: original → amended → applies now, by document and page |
| Conditions | `conditions` | Other stage requirements & contract terms |
| Documents | `documents` (old `review`, `reports` land here) | Document legend (codes → files), points to check in the tender (review items/ambiguities), downloads |
| Bid decision | `decision` | Bid / No-bid with reason + blockers, audit log |

Tab style: text tabs, 14px/700, muted; active = brand colour with a 2px brand underline (iTES brief tabs);
small count pill after the label only where the count helps (Eligibility, Amendments). No dots.

## Rules every screen follows

1. Screen intro: one 14px muted sentence (`Lead`) saying what this is, in relation to the tender.
2. Max content width `--content-max` (1240px), centred, 24px side padding (16 at ≤1100px).
3. No user-facing "Incomplete extraction" warnings or validation badges. Show what the data has, as is;
   never invent text to cover gaps.
4. Keep every `data-item="pq:…"`, `data-item="tq:…"`, `data-item="chg:…"`, `data-step="chg:…"` marker and
   the `<li><div class="amb-head">` markup: `npm run check:completeness` counts them.
5. Don't change data logic (`src/lib/adapter.js`, `tqTree.js`, `amendments.js`, `desk.js`, `sources.js`) or
   `src/components/ui.jsx`. Restyle through markup in your own files and CSS in your own style files.
6. Body text ≥14px, captions ≥12px. Generous whitespace beats more chips.

## v3 spacing & readability pass (supersedes the numbers above where they differ)

Feedback: "cramped, looks like content was dumped". The fix is air, lighter type and fewer boxes.

- **Type:** body face is **IBM Plex Sans** (`--font-sans`), 14px (v4: one notch down; see tokens.css), line height 1.65 (`--lh-body`). **Sen** is for
  headings only (`--font-display`, weight 600 `--fw-title`). No 700/800 weights anywhere except numbers in stat
  strips. Running text is capped at `--measure` (72ch). Titles clamp to 2 lines max.
- **Caps:** exactly ONE uppercase label type: `.caps-label` / table `th` (11.5px, 600, .06em, `--faint`). All
  other eyebrows, group headers, field labels ("Deadline", "Original", "Changed to", "Scope of work",
  authority lines) are **sentence case**, 13.5px, `--muted`, weight 400–600 (`.field-label`).
- **Spacing scale:** 4 · 8 · 12 · 16 · 24 · 32 · 48. Inside cards `--pad-card` 24px. Between cards `--gap-cards`
  24px. Between sections `--gap-sections` 40px. List rows `--row-pad` 20px top/bottom.
- **Width:** content max `--content-max` 1180px, centred, 32px side padding (24 at ≤1180px, 16 at ≤820px).
- **Boxes:** fewer. Card heads have no bottom border (title sits above content). Tables inside cards have no
  outer border. Dividers are `--subtle` hairlines. Don't put a bordered box inside a bordered box inside a card.
- **Rows (lists):** one line of preview text at most (none if the threshold already says it), full text on
  expand; right-hand meta (source chip, status) in a fixed-width column so they align down the list.

## Tabs (v3)
8 tabs on one row, never scrolled or clipped. Sidebar collapses by default below 1200px on tender pages (a saved
choice wins). If the tab bar itself is narrower than 900px (container query), "Dates & fees" → "Dates",
"Bid decision" → "Decision" and count badges hide (≤850px); "Submission & other conditions" → "Conditions" ≤1010px. Min ~24px between labels.

## Links & clickable text
No browser blue/purple and no underline at rest, in any state (visited = unvisited). Tokens: `--link` (heading),
`--link-hover` (brand), `--link-active`, `--link-line` (faint underline colour).
- Plain inline links (`<a>` without a class): heading colour, 500; hover = accent + faint underline (offset 3px).
  Base rules live in `tokens.css` under `:where()` so every component class keeps its own colours.
- Row / card titles (`.tc-title`, `.dc-blocker-title`, `.gl-value`, `.dc-crit-name`): heading colour; accent on hover.
- Action links: `.action-link` (base-components.css) — "Open →", "All dates & fees →", "Show more", "Mark in
  Eligibility ›", amendment history. Heading colour, 600, muted arrow; hover = accent, arrow nudges 2px. Never underlined.
- Quiet buttons: `.btn.ghost` (body text, `--subtle` background on hover), `.next-step-link` (outlined, accent on hover).
- Navigation (sidebar, tabs, More menu), chips and source chips keep their own treatments.
- Focus: 2px `--brand` ring on `:focus-visible` for every link and button.
