# Personal Workbench

A local-first personal board, calendar and inbox. v2.0 stores everything in one local SQLite database, has no Google sync, and works without any account or WeChat setup. Optional integrations are enabled through files in the installation's `Data Dir`.

The interface is a single React app (`src/`), built into `workbench/static/dist` and served by the local Python server. There is one runtime profile, `public`; capabilities come from configuration, never from a build tier.

## Run

- Windows release: download and extract the ZIP, then run `launcher.py` or `初始化配置.bat`.
- Source checkout: run `npm ci && npm run build` once, then `python workbench/server.py` from the repository root (Python 3.15).
- The server listens on loopback at `http://127.0.0.1:19065/` by default. `WORKBENCH_DATA_DIR` selects an isolated data directory; a source checkout otherwise uses `~/.personal-workbench`.
- Without a frontend build, `/` shows a Chinese build hint instead of a second interface.

`WORKBENCH_PROFILE`, `WORKBENCH_PRIVATE`, and `WORKBENCH_COMMERCIAL` are migration-only inputs and do not select features, paths, or ports.

## Configuration

Create configuration under `<Data Dir>/config/`: `workbench.json`, `wechat.json`, `tools.json`, and `memory.md`. The repository provides neutral templates:

- `workbench.example.json`
- `wechat.example.json`
- `tools.example.json`

Cards, calendar entries, candidates and card activity live in `<Data Dir>/workbench.db` (SQLite); briefs and archives are files in the same `Data Dir`. The calendar is built in and shows lunar dates; everything awaiting your confirmation arrives in one Inbox.

### Upgrading from v1

The first start of v2 migrates the old JSON files into the database (the originals move to `backups/legacy-<timestamp>/`), then runs a one-time, read-only import of Google Calendar and Tasks in the background if an authorization was saved before the upgrade. Nothing is ever written to Google, a missing authorization or a failed import never blocks startup, and Settings → Legacy Migration shows the latest report and can re-run the import. The importer is removed in the release after v2.0.

## Docs

- [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md): product behavior and acceptance criteria.
- [DEVELOPMENT.md](DEVELOPMENT.md): architecture, `Data Dir` layout, commands, and release operations.
- [STYLE.md](STYLE.md): frontend tokens, components, and UI conventions.
- [GLOSSARY.md](GLOSSARY.md) and [docs/adr/](docs/adr/): domain terms and architecture decisions.
- [RELEASE_README.md](RELEASE_README.md): installation, update, and rollback for the Windows release.

## License

Apache-2.0. Not affiliated with Google.
