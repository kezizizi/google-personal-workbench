---
status: accepted
---

# 47. Inline Goal and Completion Criteria in the Dispatch Brief (remove the Readiness Check form)

ADR 0025 required a separate Readiness Check step before generating a Dispatch Prompt when a card lacked a goal or Completion Criteria. In the Dispatch workspace, this appeared as a standalone form ("派单前请确认目标和完成标准") with "保存目标" and "起草完成标准" buttons, interrupting prompt generation and adding duplicate UI alongside card editing.

## Decision

- **Remove the Readiness Check form.** `POST /api/llm/generate-prompt` no longer blocks prompt generation or returns `missing` / `completion_criteria_draft`. `Dispatch.tsx` removes the `readiness` form, its local state, and the "起草完成标准" button.
- **Draft missing goal and Completion Criteria during prompt generation.** When `online` is true and the card is missing `goal` or `completion_criteria`, `refine_brief` asks the model to draft the missing field(s) alongside `task_wording` and `selected_skills`. If the model is unavailable or fails, `brief["goal"]` and `brief["completion_criteria"]` remain empty and the real failure reason is surfaced via `notice`.
- **Edit inline and gate sending.** The Dispatch workspace renders `目标` and `完成标准` as two directly editable fields in the brief section (showing "请填写目标和完成标准" when either is empty). Editing them updates `一、核心目标` in the rendered prompt live. The send button is disabled with an inline missing-fields label (`缺目标` / `缺完成标准` / `缺目标、完成标准`) whenever either field is empty, and becomes enabled immediately once both are filled. On send, changed values are saved back to the card.
- **Dispatch Co-pilot unchanged.** `dispatch_copilot.render` continues to check `missing_brief_fields(card)` before proposing a dispatch in the command palette, so the Built-in Assistant still proposes filling missing criteria via `update_card`.

## Revises

- ADR 0025: replaces the pre-generation Readiness Check form with inline goal and Completion Criteria fields drafted during prompt generation and gated at send time.

## Consequences

- Users can click "生成指令" on any card without being blocked by an extra form, review or hand-fill goal and Completion Criteria inline, and send immediately.
- `missing_brief_fields` remains the single check shared by Orca dispatch validation and Dispatch Co-pilot.
