"""Tests seed and inspect the Store through its public documents, never through data files.

`isolated_store(root)` points every module at a Store in `root` (database, ledger directory and
backups), the way tests used to point `PROJECTS_JSON` at a temporary file. `seed()` writes
documents exactly as given (no revision bookkeeping, no Card Activity) so a test starts from a
known state; `projects()` / `schedules()` / `candidates()` read them back.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from split_patch import patch_server_multiple  # noqa: E402


def default_store():
    from store import default_store as get

    return get()


def seed(*, projects=None, schedules=None, candidates=None, store=None):
    store = store or default_store()
    database = store._db
    with database.transaction():
        if projects is not None:
            from action_graph import read_card_graph, store_card_graph

            projects = {**projects, "projects": projects.get("projects", [])}
            projects.setdefault("categories", [])
            for card in projects["projects"]:  # #40: legacy lists are folded into the step graph, as the migration does
                if "next_actions" in card or "blockers" in card:
                    store_card_graph(card, read_card_graph(card))
        database.save_documents(projects=projects, schedules=schedules, candidates=candidates,
                                assign_revisions=False)
    return store


def reset(store=None):
    """Empty cards, schedules and candidates (what tests used to do by rewriting/unlinking the files)."""
    return seed(projects={"projects": []}, schedules=[], candidates={}, store=store)


def projects(store=None):
    return (store or default_store()).read_projects_doc()


def cards(store=None):
    return projects(store).get("projects", [])


def schedules(store=None):
    return (store or default_store()).read_schedule_items()


def candidates(store=None):
    return (store or default_store()).read_candidate_rows()


@contextmanager
def isolated_store(root, *, projects=None, schedules=None, candidates=None, **extra):
    """A fresh Store under `root` for the duration of the block, optionally seeded (extra names are patched too)."""
    from store import default_store as get, forget_default_store

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    forget_default_store()
    with patch_server_multiple(STORE_DB=root / "workbench.db", STATE_DIR=root / "01_state",
                               BACKUPS_DIR=root / "backups", **extra):
        store = get()
        if projects is not None or schedules is not None or candidates is not None:
            seed(projects=projects, schedules=schedules, candidates=candidates, store=store)
        try:
            yield store
        finally:
            store.close()
            forget_default_store()
