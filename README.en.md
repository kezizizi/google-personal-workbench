<div align="center">

<!-- TODO: 128px logo -->

# Personal Workbench

**A local-first personal action board that turns WeChat messages, your calendar and AI coding agents into one flow — inbox → action card → dispatch → review — with all data kept on your own computer.**

[简体中文](README.md) | English

[![License](https://img.shields.io/github/license/kezizizi/personal-workbench)](LICENSE)
![Python 3.15](https://img.shields.io/badge/python-3.15-3776AB)
![Local first](https://img.shields.io/badge/data-local%20only-2E5E4E)
[![GitHub stars](https://img.shields.io/github/stars/kezizizi/personal-workbench?style=social)](https://github.com/kezizizi/personal-workbench/stargazers)

[Quick Start](#30-second-quick-start) · [Features](#why-personal-workbench) · [Docs](#docs) · [Contributing](#contributing)

</div>

![Board](docs/assets/screenshots/board.png)

> The interface is in Simplified Chinese.

## What it does

Work arrives from everywhere: group chats, notes to self, calendar entries. The workbench collects them in one place, turns them into **action cards** you can move forward, lets you hand steps to a local AI agent, and brings the results back for you to review.

```mermaid
graph LR
  A[WeChat / pasted text] --> B[Inbox<br/>candidates to confirm]
  B --> C[Action card<br/>goal · step graph]
  B --> D[Calendar<br/>events · todos]
  C --> E[Dispatch<br/>Claude Code · Codex<br/>Antigravity · DeepSeek Harness]
  E --> F[Results written back<br/>awaiting review]
  F --> C
  C --> G[Daily brief]
  D --> G
```

## Why Personal Workbench

- **One inbox for every source.** WeChat collection, pasted text and agent proposals all land in the inbox. You confirm each one into an event, a card or an update to an existing card. Nothing is created behind your back.
- **Action cards with a step graph.** Each card has a goal, done criteria and a directed graph of steps. Step status flows back to the card, so you can see where it is stuck at a glance.
- **Dispatch steps to local AI agents.** Select steps, generate the instruction, and send it to Claude Code, Codex, Antigravity or DeepSeek Harness running on your machine, or hand it to Orca. The run timeline, follow-ups and agent questions live in the dispatch desk.
- **Your data stays on your computer.** Cards, calendar and inbox live in one local SQLite database. It is offline by default and needs no account. Requests leave your machine only when you turn on model features, and only to the provider you configure.

| Action card & step graph | Calendar (with lunar dates) | Inbox |
|---|---|---|
| ![Card](docs/assets/screenshots/card.png) | ![Calendar](docs/assets/screenshots/calendar.png) | ![Inbox](docs/assets/screenshots/inbox.png) |

### Good fit

- You juggle many things alone and want a board that shows what you are doing now and what is blocked.
- You already use command-line agents such as Claude Code or Codex and want delegating and reviewing in one place.
- Many of your todos hide in WeChat groups, and you want them to become candidates to confirm instead of things to remember.

### Not a fit

- Teams that need collaboration, cloud sync or a mobile app: this is a single-user, local tool.
- Non-Windows users who need everything: the source server runs cross-platform, but the installer, credential storage and WeChat collection are only validated on Windows.

## 30-second quick start

Requires [Node.js](https://nodejs.org/) and **Python 3.15**.

```bash
git clone https://github.com/kezizizi/personal-workbench.git
cd personal-workbench
npm ci && npm run build
python workbench/server.py
```

Open <http://127.0.0.1:19065/> and start creating cards and events. Nothing is connected by default: no personal files are read, WeChat is not probed, and no external requests are sent.

<details>
<summary>More options</summary>

- On Windows you can double-click `一键启动.bat` (after `npm run build`).
- The server listens on loopback only, port 19065 by default.
- `WORKBENCH_DATA_DIR` selects the data directory; a source checkout uses `~/.personal-workbench`.
- WeChat collection, models and agents are enabled in Settings; templates are the `*.example.json` files under `config/`.
- Windows installer: coming soon.

</details>

## Roadmap

- [x] Local SQLite storage and a built-in calendar with lunar dates, no account needed
- [x] Unified inbox: WeChat collection, text parsing and agent proposals confirmed in one place
- [x] Action-card step graph, dispatch to local agents or Orca, results written back for review
- [x] New interface: warm cream theme with one shared component set
- [ ] Windows installer and auto-update
- [ ] Custom date picker and a better mobile calendar
- [ ] Cancel a stalled collection

Feature requests are welcome in [Issues](https://github.com/kezizizi/personal-workbench/issues).

## Docs

- [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md): product behavior and acceptance criteria
- [DEVELOPMENT.md](DEVELOPMENT.md): architecture, data directory, commands and releases
- [docs/CODEMAP.md](docs/CODEMAP.md): code map by page
- [DESIGN.md](DESIGN.md), [STYLE.md](STYLE.md): design tokens and frontend conventions
- [GLOSSARY.md](GLOSSARY.md), [docs/adr/](docs/adr/): domain terms and architecture decisions
- [PRIVACY.md](PRIVACY.md), [SECURITY.md](SECURITY.md): privacy and security

## Contributing

Start with a [good first issue](https://github.com/kezizizi/personal-workbench/labels/good%20first%20issue).

```bash
git clone https://github.com/kezizizi/personal-workbench.git && cd personal-workbench
npm ci && npm run build
python workbench/tests/run_all.py   # Python 3.15
```

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR. The repository accepts no real personal data, local paths or credentials (`privacy_scan_test.py` enforces this).

## License

[Apache-2.0](LICENSE).

This repository was formerly named `google-personal-workbench`. Since v2.1 it contains no Google code, never contacts Google, and is not affiliated with Google.
