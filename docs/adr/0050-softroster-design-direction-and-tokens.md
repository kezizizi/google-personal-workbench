# 0050. Softroster-Inspired Design Direction, Tokens, and Bundled OFL Fonts

Date: 2026-12-10
Status: Accepted
Issue: #103

## Context

Stage 1 of the UI/UX rebuild (`docs/ux/WORKFLOW.md`) requires a concrete visual direction, design tokens, a component catalog, static prototypes for the Board, Card Workspace, and Dispatch pages, and a root `DESIGN.md` before modifying any React or backend code. The user selected a single light-only direction inspired by `docs/ux/reference/softroster.md` and requested locally bundled open-source fonts under 3 MB total.

## Decision

1. Establish `DESIGN.md` at the repository root as the sole visual authority for all rebuilt pages, alongside `docs/ux/design-direction/tokens.css`, `styles.css`, `components.html`, `board.html`, `card.html`, `dispatch.html`, `index.html`, and desktop/mobile verification screenshots.
2. Adopt a two-family open-source font stack, both licensed under SIL Open Font License 1.1 (`docs/ux/design-direction/fonts/*-OFL.txt`):
   - `Plus Jakarta Sans` (weights `400`, `700`) for Latin/numeric display and tight geometric headings.
   - `Noto Sans SC` (weights `400`, `700`, subsetted to ASCII, CJK punctuation, and GB2312 Level 1 3,755 common Simplified Chinese characters) for Chinese UI and body text.
   - All four WOFF2 files total ~1.12 MB (well below the 3 MB cap).
3. Keep `src/` and `workbench/` untouched in this ticket; wiring tokens into Tailwind and building the new shell happens in the subsequent Stage 1 shell ticket after user sign-off.

## Consequences

- All upcoming Stage 2 page rebuilds share one verified AA-contrast palette, 4-step body typography scale, pill/generous-radius language, and native `<dialog>` / `<details>` accessibility patterns.
- No new npm or pip dependencies are introduced, and `api_routes.snapshot` remains untouched.
