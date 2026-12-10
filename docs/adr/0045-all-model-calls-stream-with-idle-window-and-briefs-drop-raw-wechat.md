---
status: accepted
---

# 45. All Built-in Assistant model calls stream with an idle window, and Daily Briefs drop raw WeChat excerpts

ADR 0032 moved WeChat analysis to streaming SSE with an idle window (`DEFAULT_IDLE_SECONDS`, counting reasoning tokens as activity) and named failure causes, while leaving Daily Briefs and other Built-in Assistant turns unchanged. In practice, reasoning models continued to exceed the remaining per-request wall-clock caps (`min(timeout, 65)` in `_route_llm`, `15s` in `dispatch_brief.model_fields`, `45s` in `assistant_chat`, `75s` in `daily_brief`, `90s` in `learning_suggestions` and `dispatch_preferences`, and `90s` in `model_sources`), failing with a generic "连接主力模型超时，请检查网络后重试" notice. At the same time, `daily_brief._wechat_brief_lines` and `_brief_context` fed raw, unprocessed WeChat archive lines (including `me:` messages sent by the user) into the Daily Brief and its local fallback template as "suggestions" or "items to decide".

## Decision

- **All model calls stream with an idle window and no wall-clock cap.** `analysis_stream.stream_reply` handles text and tool-call streaming across OpenAI-compatible, Claude, and Gemini protocols (falling back to single-body parsing if a gateway ignores `stream: true`). `llm_service.call_llm_with_meta`, `onboarding_preferences.generate_for_provider`, `daily_brief`, `dispatch_brief.model_fields`, `assistant_chat._call_chat_model`, `learning_suggestions.run_review`, `dispatch_preferences.run_review`, and `model_sources.subscription_reply` drop their wall-clock caps and use the idle window (`DEFAULT_IDLE_SECONDS`) as the sole timeout, keeping reasoning enabled by default.
- **Named failure causes reach the UI.** On any failure (`connection`, `http`, `provider`, `truncated`, `filtered`, `empty`, `idle`, `cancelled`, `config`), `AnalysisFailure.reason` (preserving `ModelReply.error_kind` and `tools_supported` where applicable) is returned to the caller and surfaced in the UI instead of a generic connection-timeout message.
- **Daily Briefs use structured records only.** `_wechat_brief_lines` and `_latest_wechat_excerpt()` are removed from `daily_brief.py`. Both the model prompt and the local fallback template read only active Action Cards, Calendar Entries, and tasks; any WeChat-originated content in a brief must already have landed on a card or calendar entry. When no suggestions exist in local fallback, section ② writes `暂无建议`.

## Revises

- ADR 0009 / ADR 0032: extends streaming-with-idle-window and ADR 0032 failure causes from WeChat analysis to all Built-in Assistant, Daily Brief, Dispatch Brief, and review model calls; removes raw WeChat archive excerpts from Daily Briefs.

## Consequences

- Reasoning models that stream thinking tokens for longer than the old 15–120 second limits complete without timing out, and real failures (HTTP 401/429/5xx, truncation, content filtering, empty response, provider errors, or silence past the idle window) are reported verbatim.
- Daily Briefs never surface unprocessed chat lines or `me:` messages.
