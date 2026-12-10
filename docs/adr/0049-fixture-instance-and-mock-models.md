# 0049. Synthetic Fixture Instance and Deterministic Mock Models

Date: 2026-12-10
Status: Accepted
Issue: #92

## Context

The UI/UX rebuild workflow (`docs/ux/WORKFLOW.md`) requires automated page patrols, screenshots, and design mockups across every Workbench region and settings tab without touching the user's real `Data Dir` (`~/.personal-workbench`), port `19065`, external model APIs, or live WeChat collection.

## Decision

1. Add `workbench/fixture_instance.py` and `workbench/fixture_data.py` to launch an isolated **Fixture Instance** on port `19066` (configurable via `--port`).
2. Enforce strict guardrails in both `fixture_instance.py` and `workbench/config.py` (`WORKBENCH_FIXTURE_MODE=1` + `WORKBENCH_MODE=test`):
   - Refuse `~/.personal-workbench` (or any subpath/parent), symlinks/reparse points, source-tree paths outside `.workbench-test*`, and any existing non-empty directory lacking `.fixture_instance.json`.
   - Refuse reserved ports `19065` and `18765`, and ports below `18766`.
   - Re-running the command resets the fixture directory and seeds the exact same deterministic dataset.
3. Route all model calls in `workbench/llm_service.py` (`_fixture_model_reply`) and balance probes in `workbench/endpoint_profiles.py` to deterministic local mocks when `FIXTURE_MODE` and `TEST_MODE` are active (unless `WORKBENCH_FAKE_MODEL_SCRIPT` is explicitly provided), and force `WORKBENCH_TEST_FAKE_ASSISTANT=1` plus a sandboxed `WORKBENCH_ASSISTANT_CONFIG_ROOT` inside the fixture directory.

## Consequences

- UI patrols and screenshot capture run safely with zero external network calls and zero risk to user data.
- No new runtime dependencies or HTTP/WS route changes are introduced; `api_routes.snapshot` remains unchanged.
