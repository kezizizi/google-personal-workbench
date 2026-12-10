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


def real_data_dir():
    return (Path.home() / ".personal-workbench").resolve()


def require_isolated(test_mode=None, data_dir=None):
    """Refuse to touch a Store or Data Dir that could be the user's real one.

    A fixture helper that empties the default database must never run outside test mode, nor against
    ``~/.personal-workbench`` (or anything inside it). Run tests with ``run_all.py``, or set
    ``WORKBENCH_MODE=test`` and ``WORKBENCH_DATA_DIR`` to a fresh temporary directory.
    """
    import config

    test_mode = config.TEST_MODE if test_mode is None else test_mode
    data_dir = Path(config.DATA_DIR if data_dir is None else data_dir).resolve()
    real = real_data_dir()
    if not test_mode:
        raise RuntimeError("拒绝执行：测试夹具只能在测试模式（WORKBENCH_MODE=test）下改动数据；请用 run_all.py 运行。")
    if data_dir == real or real in data_dir.parents:
        raise RuntimeError("拒绝执行：数据目录是用户的真实数据目录，测试夹具不能改动它。")


def default_store():
    require_isolated()
    from store import default_store as get

    return get()


def seed(*, projects=None, schedules=None, candidates=None, store=None):
    require_isolated()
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
    require_isolated()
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
