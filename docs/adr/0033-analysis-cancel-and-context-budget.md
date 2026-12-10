---
status: accepted
---

# 33. A running analysis can be cancelled, and batch size follows the model's context window

ADR-0032 removed the wall-clock limit from WeChat analysis, so the user needs a way to stop one, and it made batch size depend on the configured model without saying how the workbench learns that model's context window. Both are new boundaries.

## Decision

- **Cancel.** `POST /api/wechat/analyze/cancel` with `{"job_id": ...}` stops a running analysis job. The stream reader checks the cancel flag every half second, so a cancel takes effect while the model is still thinking. A cancelled analysis is a failed run with cause `cancelled`: it registers no candidates, writes no cache and leaves earlier candidates untouched. An unknown or finished job answers 404. This is the only route added by ADR-0032's implementation.
- **Failure causes are a closed set**: `connection`, `http`, `provider`, `truncated`, `filtered`, `empty`, `not_json`, `idle`, `evidence`, `cancelled`, `config`. Every failed result carries `failure_cause` and a Chinese `error` the Import panel and the log show.
- **Idle window.** 300 seconds without any `data:` event. Reasoning tokens count; SSE comment lines do not.
- **Context budget.** The workbench has no model catalogue, so it estimates the window from the model name (Gemini and GPT-4.1 about 1M tokens, Claude 200k, other known families 128k, anything unknown 64k), subtracts the answer space (a quarter of the window, at most 16k tokens) and the prompt overhead (6k tokens), and treats one character as one token. The estimate is deliberately low: a smaller budget only means more batches. There is no setting for it.
- **Claude requests** set `max_tokens` to 16,000 for this call, because the default 4,096 would truncate a whole-run answer. No request for this call carries `reasoning_effort` or `thinking`.
- **Scheduled runs.** The analysis stage suspends the collection's 30-minute deadline while it runs and hands back the time it used, so landing and the brief keep the allowance they had.
