# One active account per execution assistant

Status: Accepted. Codex account management, switching, and account-scoped model and effort selection are implemented. Antigravity keeps several saved logins for the one native credential slot `agy` reads. DeepSeek keeps the existing Harness configuration.

The Workbench can remember several Assistant User Profiles per execution assistant. The assistant's own login flow manages its credentials locally. The Workbench stores account labels and references.

An assistant has one Active Assistant Account. Switching accounts stops all running sessions for that assistant, including runs whose model is available on the next account. The confirmation shows which runs will stop. Preserve their output. Complete the account switch only after the old runs have been stopped, and use the active account for subsequent launches and continuations.

Model and reasoning effort belong to a dispatch or conversation, independent of the global account choice. A user can select both immediately after picking a dispatch assistant. Validate explicit values against the selected model and the active account when the provider exposes those capabilities. Preserve an unavailable choice for review and ask the user to replace it. Do not silently change a model or effort. A catalog entry alone does not establish account entitlement.

If the selected account or model cannot resume the native conversation, let the user preview and edit a summary or choose the full visible history for a new conversation. Include the pending message. Exclude attachments from the transfer.

Show provider-reported quota in settings, dispatch and the conversation. Include the reset time and observation time when known. If quota is unavailable, state that explicitly.

Codex saved accounts use separate Workbench-managed Codex homes with file-backed official browser login. The current local CLI login remains the initial account for existing installations. The Workbench checks a saved account through Codex App Server before activating it, and uses that account's reported model and effort options for explicit selections. Existing native conversation IDs stay bound to the account that opened them.

The switch confirmation is bound to the target account and the affected session turns. A changed running set requires a new confirmation. Admission of new turns and local CLI dispatches is serialized with the switch. A stop failure leaves the current account selected.

Antigravity reports available models through `agy models` and quota through `agy usage --json`. Model IDs can encode an effort variant. The integration does not infer independent effort options from the variant label. The currently installed DeepSeek structured adapter provides no verified account-specific selection or quota interface.

`agy` has no login subcommand and keeps exactly one login, so Antigravity accounts are not profiles. On Windows that login is a generic credential named `gemini:antigravity` in the Credential Manager; the CLI also accepts a file at `~/.gemini/antigravity-cli/antigravity-oauth-token`. The Workbench snapshots whichever store agy is actually using into its own DPAPI-sealed vault, and switching writes a snapshot back into that same slot, so the CLI picks it up with no environment or profile redirection. Two populated stores are refused rather than chosen between, and macOS Keychain and Linux Secret Service are reported as unsupported instead of guessed at. Every write is a compare-and-swap on the digest read for the confirmation, so a login that changed underneath invalidates the confirmation and is never overwritten; the Windows blob is capped at 2560 bytes and an oversized credential is refused rather than truncated. The account record holds a label, the email agy records beside the token, and that digest, never a decoded token.

Antigravity switches use the same contract as Codex: the confirmation names the assistant and the native slot as well as the affected runs, all running sessions and direct runs for that assistant are stopped with their output preserved, and only then is the slot written. Removing a saved account forgets the snapshot and never touches what agy is signed in with.

The model list a surface offers comes from the provider's response for the active account, never from `models_cache.json` or the Agent Catalog. Codex answers `model/list` for the signed-in account, so the list can include slugs the catalog deliberately omits; entitlement is what that response proves, and an unavailable choice is preserved and blocks the request instead of being replaced. Antigravity accepts `--model <slug>` for a session and reports the chosen slug in its init event; the Workbench passes the selection through and offers no separate effort flag for it.

Reading a provider costs seconds, so it runs outside the lock that serializes account switches and turn admission, and a surface that is still waiting says it is checking rather than reporting the value as unknown. A probe that fails is logged instead of being swallowed, and the Codex quota read keeps its own share of the probe budget so a slow model listing cannot starve it.
