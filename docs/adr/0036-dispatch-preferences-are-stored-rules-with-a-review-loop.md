---
status: accepted
---

# 36. Dispatch Preferences are stored, editable rules fed by a user-triggered review

ADR 0027 decided that the workbench learns from Dispatches only through visible, editable rules. This records how that is built.

## Decision

- **Storage.** A Dispatch Preference is a document in the Store (table `dispatch_preferences`): scope (`global`, `category` by name, or `agent`), content (at most 300 characters), evidence, enabled, use count, and a state: `suggested` (raised by a review, waiting in the Inbox), `active` (the user's rule) or `dismissed` (kept only so it is not proposed again).
- **Rendering.** For each Dispatch Brief the workbench renders the enabled, active preferences whose scope is global, the card's category, or one of the selected assistants into the fixed section "派单偏好与关联 Skills", and lists their ids in the brief. The model sees them while polishing wording (ADR 0025) but its output is still validated, so a preference can never widen scope or permissions. The use count rises when a Dispatch is actually sent, never on preview.
- **Reminder.** An ended Dispatch is an Orca Dispatch whose outcome is done, closed, expired or failed, or a built-in top-level run that is done, failed or interrupted (assignments do not count). The Inbox shows one "派单回顾" item once ten ended Dispatches have not yet been reviewed; reviewed Dispatch ids are remembered, not a counter.
- **Review.** Only when the user opens the reminder does the workbench run the model once over those Dispatches (diff of generated versus sent prompt, suggested versus chosen assistants, outcome). Suggestions that repeat any existing or dismissed preference, name an unknown category or assistant, introduce new paths, or try to relax scope or approval are dropped. If the model fails, the reminder stays and the reason is shown.
- **Suggestions** arrive in the Inbox as "派单偏好建议" and take effect only when accepted (optionally edited first). Dismissed ones never return.
- **Migration.** Each enabled Task Routing row becomes one preference per assistant (scope `agent`; a row without assistants becomes global) once (source `migrated`), so it still only applies when that assistant is selected. Routing still decides which assistants are recommended; its instruction text is no longer rendered separately.
- Built-in runs additionally keep the generated prompt, suggested assistants and preference ids so they can be reviewed like Orca Dispatches.
