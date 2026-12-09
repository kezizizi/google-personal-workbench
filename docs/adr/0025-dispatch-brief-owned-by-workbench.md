---
status: proposed (v2; accepted once the v2 spec is approved)
---

# 25. The Dispatch Brief is assembled by the workbench; the model only fills named fields

Generating the prompt for each Action Card is the core of the product. Today a template is built and then optionally rewritten wholesale by the user's model. The workbench re-appends Skills, permissions and write-back itself and checks that headings, selected step texts and paths survive, but not the step-ownership constraints or the scope-boundary statement; any failed check discards the whole model output; and the call runs without an overall deadline. v2 builds every Dispatch Prompt from a Dispatch Brief: fixed sections the workbench always renders itself (scope, steps owned by the user, execution directory, tools and write-back, permission limits, the Lead's delegation duties) plus a few named fields the model may propose (task wording, Completion Criteria, suggested Skills, assignment wording). The model returns those fields as JSON; the workbench validates and assembles them, so a model can improve wording but can never drop a constraint.

## Decision

- Before generating, a Readiness Check asks the user for anything the brief cannot do without, at minimum a goal and Completion Criteria. The model may propose criteria; the user confirms them and they are saved on the card.
- The brief always includes the card's deadline, the source excerpts that created or updated the card, the outcome of earlier Dispatches of the same steps, and the steps the user owns (which the assistant must not do).
- Skill suggestions come from the installed Skill catalog and user-authored per-category preferences, never from mappings written in code.
- Each Dispatch stores the exact brief and prompt it sent, linked to its outcome, so failed prompts can be reviewed.
- The offline template is a complete prompt on its own; the model step is bounded by a timeout and its failure falls back to the template.
