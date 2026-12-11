# 0050. Softroster-Inspired Design Direction, Tokens, and Bundled OFL Fonts

Date: 2026-12-10
Status: Accepted (Revised in PR #104 Round 2)
Issue: #103

## Context

Stage 1 of the UI/UX rebuild (`docs/ux/WORKFLOW.md`) requires a concrete visual direction, design tokens, a component catalog, static prototypes for the Board, Card Workspace, and Dispatch pages, extreme-data stress verification, and a root `DESIGN.md` before modifying any React or backend code. Round 1 review identified contrast, state-separation, font-character, official assistant icon, and card above-the-fold layout requirements.

## Decision

1. Establish `DESIGN.md` at the repository root as the sole visual authority, backed by `docs/ux/design-direction/tokens.css`, `styles.css`, `check_tokens.py`, `components.html`, `board.html`, `card.html`, `dispatch.html`, `fonts-compare.html`, `stress.html`, `index.html`, and desktop/mobile screenshots.
2. Enforce strict contrast and state separation verified by `docs/ux/design-direction/check_tokens.py` (stdlib only):
   - Text & placeholders >= 4.5:1; disabled text & control borders >= 3.0:1.
   - All 8 status soft backgrounds separated by pairwise ΔE >= 8.0 (both CIE76 and CIEDE2000), each paired with a unique SVG icon shape.
   - Unify all selected states (sidebar nav, category pills, tabs, segmented controls, agent cards) to `--bg-selected` + indicator bar; reserve `--bg-anchor` for at most one primary CTA per screen (and rare empty-state emphasis); restrict lilac strictly to user-action-needed items and assistant elements.
   - Reuse the exact 8 category colors from `src/index.css` / `src/lib/icons.ts`.
3. Adopt a two-family open-source font stack, both under SIL Open Font License 1.1 (`docs/ux/design-direction/fonts/*-OFL.txt`), with zero monospace fallback family:
   - `Smiley Sans` (得意黑, 1 weight `400`, geometric display sans) for all headings (`h1` 32px, `h2` 22px, section headings 17px, card titles, sidebar brand, and large display numbers, `letter-spacing: 0` for Chinese).
   - `Noto Sans SC` (`400`, `700`) for body/controls (`13px` / `15px` / `17px` 3-step body scale) and `tabular-nums` numbers, paths, and `kbd`/`code` elements.
   - All bundled WOFF2 files (including tiny comparison subset for `fonts-compare.html`) total ~1.60 MB (< 3 MB cap).
4. Bundle official local SVG logos for Codex (OpenAI), Claude (Anthropic), Antigravity (Google), and DeepSeek in `docs/ux/design-direction/assistant-icons/` with exact provenance and usage terms in `SOURCES.md`.
5. Keep `src/` and `workbench/` untouched in this ticket.

## Consequences

- All upcoming Stage 2 page rebuilds share one script-verified AA-contrast palette, 3-step body typography scale, unified selected-state language, and native `<dialog>` / `<details>` accessibility patterns.
- No new npm or pip dependencies are introduced, and `api_routes.snapshot` remains untouched.
