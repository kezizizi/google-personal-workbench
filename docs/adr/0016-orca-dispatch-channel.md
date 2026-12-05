# 0016. Send a Dispatch to an existing Orca Workspace

The Workbench delivers Orca Dispatches through the unified dispatch API. The user picks an existing, non-archived workspace reported by the local Orca runtime. The card directory supplies a suggested match. The selected workspace supplies the execution directory in the generated prompt. The dispatch flow has no workspace creation step.

The Workbench checks the installed assistant and validates explicit model and effort choices before sending. For Codex and Antigravity it uses the native provider capability listing. Antigravity's model slug carries its reasoning choice. The Workbench sends the launch to the local Orca runtime, inherits its Chat/CLI preference, and requests focus only when selected.

The Workbench stores the full prompt in a task envelope before launch. Prompts that exceed the platform command-line budget are delivered by reference to that local envelope. Dispatch history retains Orca's launch receipt and the requested launch options. The receipt confirms the launch. It carries no evidence of task completion. Concurrent submissions with the same client key share a result through the unified dispatch idempotency cache. Uncertain responses also enter that cache so a normal retry can surface the original uncertainty.

Orca owns subsequent orchestration and session lifecycle. The generated prompt gives the first assistant a scope-limited coordination brief via `$orchestration` and carries forward any plan approval gate. The Workbench's existing card sessions and their coordination rules remain owned by the Workbench. The isolated test profile permits read-only discovery and blocks launch.
