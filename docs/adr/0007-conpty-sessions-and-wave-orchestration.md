# ConPTY sessions and Wave orchestration

Status: accepted

Dispatch Sessions give the Workbench a durable record of local agent conversations. A PTY supports interactive agents, and a headless process supports agents that consume a prompt and exit. Both backends expose the same session lifecycle. This decision extends [dispatch adapters](0004-agent-catalog-and-pluggable-dispatch-adapters.md).

## Decision

- Use an Apache-2.0 clean-room implementation based on [Microsoft's public ConPTY API](https://learn.microsoft.com/en-us/windows/console/creating-a-pseudoconsole-session), POSIX PTYs, and [RFC 6455](https://www.rfc-editor.org/rfc/rfc6455). Use pywinpty when available, with a stdlib Windows fallback. This keeps local dispatch portable with zero mandatory Python dependencies.
- Keep session metadata and append-only terminal output under the installation's Data Dir. Associate each receipt with a session and turn. Recover active sessions after restart as interrupted and resume through the agent's native conversation ID where supported.
- Discover new and modified files within the authorized workspace. Reject workspaces inside the protected `02_inbox/wechat/<protected-subtree>` subtree and prune that subtree when discovering artifacts from any ancestor workspace. Concurrent sessions can use detached worktrees rooted at the workspace's current commit. Shared workspaces can produce overlapping artifact reports.
- A Wave contains ordered stages. Each stage launches its worker sessions concurrently. A Steward session reviews the workers' states, receipts, summaries, and artifacts. The orchestrator then advances when configured to continue automatically and another stage exists. Otherwise the Wave waits for an explicit advance, including final acknowledgment.
- Persist Wave state after each transition. Recover an unfinished stage or Steward review as interrupted after restart, since relaunching a partially executed stage could repeat side effects. Preserve stages already awaiting user approval for manual advance.

## Consequences

The HTTP integration applies [Trusted Local](0002-local-loopback-csrf-and-security-headers.md) before any WebSocket upgrade and requires CSRF tokens for REST mutations. Agent executables and flags come from the local Agent Catalog and launch templates. Workspace artifact discovery limits what the Workbench reports and attaches. Child process permissions remain those of the invoking user and any sandbox the agent itself applies. See the [Dispatch v2 API](../api-dispatch-v2.md) for the client contract.

Terminal output can contain sensitive material and stays in the local session log. Quiet intervals and recognizable input prompts drive advisory states. Wave Stages use an idle session's current snapshot and can advance while that process remains alive. Cancelling a Wave interrupts sessions across all its stages. Optional detached worktrees are preserved for inspection and handoff.
