---
status: accepted
---

# 28. Local Antigravity, Codex and Claude Code subscriptions can power the workbench's own model work

Besides an API endpoint, the user can choose a locally installed Antigravity, Codex or Claude Code login as the Model Source for the Built-in Assistant, so a subscription they already pay for works without an API key. The workbench runs that CLI headless in its structured mode (ADR-0022) with the same Active Assistant Account, gives it the Workbench Tools over MCP, and disables the CLI's own file and shell tools and runs it in an empty working directory inside the Data Dir, so the assistant can only act through Workbench Tools and Proposals.

## Decision

- The merged Model settings offer two choices: one for conversation (the Built-in Assistant) and one for background model work (WeChat analysis, prompt polishing, briefs). Each is either an API endpoint or a local subscription. Background work defaults to the conversation choice.
- A conversation keeps one long-lived CLI session where the CLI supports streaming input, and otherwise resumes its native conversation per turn.
- Which flags disable native tools and keep a session alive for each of the three CLIs is verified in the v2 spike before this is built. DeepSeek Harness is not offered as a Model Source.

## Consequences

Data sent to the model goes to the subscription's provider instead of the API's; the settings page says which provider each choice uses. Subscription quotas are consumed by workbench model work, and the Assistant Account Status shown elsewhere reflects it.

## v2.1 implementation notes

- An older installation keeps its existing API configuration. The background source follows the conversation source until explicitly changed. A failed subscription request does not fall back to another provider.
- Claude Code streams successive turns in one process. Codex resumes its native session per turn. The workbench starts a fresh session after clearing the conversation or changing the conversation source, and reconstructs context from the workbench's recent transcript after a restart.
- Subscription conversations receive the assistant tool list and a loopback credential usable only during the current turn. Write tools share the existing Proposal flow. Background work has no Workbench Tools and launches a fresh process in an empty directory.
- Claude Code's plan mode blocks even read-only MCP calls. Conversation launches use `dontAsk` with only the Workbench MCP tools allowed and all native tools disabled. Background launches use plan mode.
- Antigravity's dispatch adapter supports ACP and cancels permission requests. Its sandbox and ACP client capabilities do not disable the CLI's own file and shell tools, so Antigravity remains unavailable as a Model Source. DeepSeek Harness endpoint profiles remain available from Model settings for external dispatch.
