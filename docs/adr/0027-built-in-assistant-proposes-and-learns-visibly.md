---
status: proposed (v2; accepted once the v2 spec is approved)
---

# 27. The Built-in Assistant proposes; what it learns is visible, editable rules

The Built-in Assistant becomes the fast path to everything in the workbench: a command palette that can be opened on any page, knows what the user is looking at, and acts through the shared Workbench Tools. It never changes data on its own. Every write it wants to make is shown as a Proposal (what changes, why, with Apply / Edit / Dismiss), and everything it learns is stored as plain, editable rules with the evidence behind them, so no hidden state shapes prompts or analysis.

## Decision

- **Surface.** A command palette replaces the side sheet. It receives the current context (open card, calendar range, Inbox selection). Every Proposal can also be completed in the normal UI.
- **Responsibilities.** One-sentence capture of Calendar Entries and cards; Inbox triage; dispatch co-pilot (Readiness Check, prompt preview, relaying assistants' questions, summarising outcomes, walking the verification queue); Collection Scope setup and Identity Profile drafting (ADR-0026); explaining outcomes from Card Activity and diagnostics; searching cards, calendar, dispatches and WeChat records within the Collection Scope; a morning plan and an evening review, both as Proposals.
- Proposals made while the user is in the palette are answered there; a Proposal left unanswered when the palette closes moves to the Inbox. Work produced while the user is away (analysis, reviews, the morning plan) goes straight to the Inbox.
- The morning plan replaces the separate daily brief: one generated summary per day, not two.
- **Learning produces Suggestions, delivered to the Inbox.** Suggestions are changes to Dispatch Preferences, the Identity Profile, the Collection Scope or User Memory, each with its evidence. They are applied only when the user accepts them; a dismissed Suggestion is not proposed again.
- **Dispatch Preferences.** Every Dispatch keeps the generated prompt, the prompt actually sent, the assistants suggested and chosen, and the outcome (finished, blocked, verified, returned). After every ten Dispatches the user is reminded that a review is available; the review compares edits and outcomes and proposes preferences scoped globally, to a category, or to one execution assistant. Accepted preferences are rendered by the workbench into the Dispatch Brief and shown to the model when it polishes wording (ADR-0025). Task Routing Preferences become Dispatch Preferences about assistant choice.
- **Not its job.** It does not start Dispatches, collections or reviews without the user confirming a Proposal, does not do execution work itself, and runs no background model work the user did not trigger or schedule.

## Consequences

User Memory is no longer limited to text the user typed with a trigger phrase; the assistant may propose memory entries. Supersedes the side-sheet assistant and the In-Process Tool rules of ADR-0005.
