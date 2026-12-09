---
status: proposed (v2; accepted once the v2 spec is approved)
---

# 29. A Notion-derived design system and five fixed regions

The v1 shell was a focus stream with a floating dock of seven buttons that opened dialogs: settings, import, candidates and sync were all dialogs, so most of the product lived in overlays, and colour, radius and type were tuned per component. v2 gives the workbench one design system and one navigation model.

## Decision

- **Design system.** The look is derived from a Notion extraction (warm paper canvas, white panels, hairline borders, one blue for the primary action and the current place, soft green/orange/purple for status). `src/index.css` `:root` is the only token layer (colour, radius, shadow, type scale, z-index, layout sizes); `tailwind.config.cjs` exposes only those tokens, so a value that is not in the system produces no style rather than a default. No web fonts and no dark theme. `STYLE.md` is the written contract.
- **Five fixed regions:** Board, Calendar, Inbox, Dispatch, Settings, reached from a left sidebar (a bottom tab bar on narrow screens). The address is the only navigation state, so reload and back/forward return to the same place.
- **Card Workspace is a page.** An Action Card opens as a detail page under Board, with a single way back.
- **Dialogs are for short confirmations and short forms only.** Creating a card, editing a Calendar Entry, managing categories and the first-run wizard stay dialogs; the daily brief and the Built-in Assistant stay side sheets openable from any page. Import, candidates, sync and settings become regions or parts of regions.
- **Inbox region** holds today's Import Candidates and the import controls; the other Inbox items named in ADR-0024 join it as their tickets land. **Calendar region** is a placeholder until the calendar ticket replaces it.
- Base controls are one file each under `src/components/ui/` behind a single `index.ts`, so a page never builds a second button or dialog.

## Consequences

Supersedes the dock and dialog navigation of the v1 shell. Category colours keep their stored ids but now tint only icons and dots, not whole cards.
