---
status: proposed (v2; accepted once the v2 spec is approved)
---

# 20. Local SQLite store with a single writer; no cloud backend, no desktop shell

Runtime state moves from a family of whole-file JSON documents (one `ACTIVE_PROJECTS.json` read or rewritten by about thirty modules under one global lock, plus `local_schedules.json`, candidate stores, ledgers and caches) into one SQLite database in the Data Dir. Exactly one module, the Store, opens it for writing; every other module, the Built-in Assistant and the MCP server read and write through it. Every record carries a revision, every write is a transaction that also appends an Activity entry and emits a change event to the UI stream. We chose SQLite because it ships with Python (no new dependency), is a single file a user can back up, and gives per-record revisions and transactions that the JSON files never had.

## Considered Options

- **Supabase (user-brought) as the primary store or as a sync target**: rejected. It would replace one two-way remote sync with another, its free tier pauses idle projects, and every public user would need their own account. The bugs we are fixing came from syncing, not from where data lives.
- **Phone access through Vercel plus a hosted database**: rejected. Not zero-cost for a public feature (each user deploys their own; the hosted AI would bill per call) and the user's own assistants live on the PC. Multi-device collaboration is out of scope.
- **Desktop shell (Tauri, Electron, pywebview)**: rejected for now. The Python backend would ride along as a sidecar, so it adds packaging, signing and update work while fixing none of the sync, dispatch or storage problems. The app stays a local web app.

## Consequences

- Derived copies are no longer written on every save: the Markdown card export, the remote caches and the tombstone list disappear. Export to JSON/Markdown is an explicit user action.
- The first start of v2 migrates the existing Data Dir once, keeps the original JSON files as a dated backup, and refuses to start rather than half-migrate.
- Module-level mutable state and ad-hoc background threads move into one Runtime object created at startup and passed to the modules that need it, so tests can substitute clocks and workers.
- An Action Card's next steps and blockers are derived from its Action Graph; they are no longer stored as separate lists.
