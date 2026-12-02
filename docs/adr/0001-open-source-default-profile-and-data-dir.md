# 1. Open-source default profile and isolated data directory

Status: superseded by ADR-0008

Decouple runtime profile selection from portable packaging. A fresh source checkout defaults to the open-source guided profile (`portable`) and stores runtime state in `WORKBENCH_DATA_DIR` or `~/.personal-workbench`. The in-place profile (`private`) remains an explicit opt-in via `WORKBENCH_PROFILE=private` or `WORKBENCH_PRIVATE=1`. The legacy `WORKBENCH_PROFILE=commercial` value selects the portable profile, as does the default used by existing `WORKBENCH_COMMERCIAL=1` installations.

## Context

Previously, `WORKBENCH_PROFILE` defaulted to `private` whenever `app/VERSION` was absent, which hid the 5-step onboarding wizard behind HTTP 403, wrote hundreds of megabytes of runtime state into the cloned repository root, and leaked author-specific defaults.

## Considered Options

- **Delete `private` profile outright**: rejected because existing tests (`private_profile_test.py`) and the author's local in-place workflow rely on its distinct directory layout and CLI discovery.
- **Flip the default and decouple `DATA_DIR` (chosen)**: preserves backward compatibility for `private` opt-in and all 118+ existing profile branches while giving open-source users a clean, guided first run.
