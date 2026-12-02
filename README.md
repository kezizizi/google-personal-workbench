# Personal Workbench

A local-first personal board and schedule tool. The public runtime works without Google or WeChat setup. Optional integrations are enabled through files in the installation's `Data Dir`.

## Run

- Windows release: download and extract the ZIP, then run `launcher.py` or the setup batch file.
- Source checkout: run `python workbench/server.py` from the repository root.
- The server listens on loopback. `WORKBENCH_DATA_DIR` selects an isolated data directory; source checkouts otherwise use `~/.personal-workbench`.

There is one runtime profile: `public`. `WORKBENCH_PROFILE`, `WORKBENCH_PRIVATE`, and `WORKBENCH_COMMERCIAL` are migration-only inputs and do not select features, paths, or ports.

## Configuration

Create configuration under `<Data Dir>/config/`. The repository provides neutral templates:

- `workbench.example.json`
- `google.example.json`
- `wechat.example.json`
- `tools.example.json`
- `google_config.example.json` for importing legacy Google container mappings

Google and Drive are off by default. Local schedules, cards, and briefs remain available offline. Turning Google back on does not upload or pull existing data; use the manual sync preview and confirmation flow.

See [RELEASE_README.md](RELEASE_README.md) for installation and update details, and [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md) for product behavior and acceptance criteria.

## License

Apache-2.0. Not affiliated with Google.
