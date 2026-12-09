# Personal Workbench

A local-first personal board and schedule tool. The public runtime works without Google or WeChat setup. Optional integrations are enabled through files in the installation's `Data Dir`.

The interface is a single React app (`src/`), built into `workbench/static/dist` and served by the local Python server. There is one runtime profile, `public`; capabilities come from configuration, never from a build tier.

## Run

- Windows release: download and extract the ZIP, then run `launcher.py` or `初始化配置.bat`.
- Source checkout: run `npm ci && npm run build` once, then `python workbench/server.py` from the repository root (Python 3.15).
- The server listens on loopback at `http://127.0.0.1:19065/` by default. `WORKBENCH_DATA_DIR` selects an isolated data directory; a source checkout otherwise uses `~/.personal-workbench`.
- Without a frontend build, `/` shows a Chinese build hint instead of a second interface.

`WORKBENCH_PROFILE`, `WORKBENCH_PRIVATE`, and `WORKBENCH_COMMERCIAL` are migration-only inputs and do not select features, paths, or ports.

## Configuration

Create configuration under `<Data Dir>/config/`: `workbench.json`, `google.json`, `wechat.json`, `tools.json`, and `memory.md`. The repository provides neutral templates:

- `workbench.example.json`
- `google.example.json`
- `wechat.example.json`
- `tools.example.json`
- `google_config.example.json` for importing legacy Google container mappings

Google and Drive are off by default. Local schedules, cards, and briefs remain available offline. Turning Google back on does not upload or pull existing data; use the manual sync preview and confirmation flow.

## Docs

- [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md): product behavior and acceptance criteria.
- [DEVELOPMENT.md](DEVELOPMENT.md): architecture, `Data Dir` layout, commands, and release operations.
- [STYLE.md](STYLE.md): frontend tokens, components, and UI conventions.
- [GLOSSARY.md](GLOSSARY.md) and [docs/adr/](docs/adr/): domain terms and architecture decisions.
- [RELEASE_README.md](RELEASE_README.md): installation, update, and rollback for the Windows release.

## License

Apache-2.0. Not affiliated with Google.
