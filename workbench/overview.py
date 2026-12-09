"""Read the local board, schedules and workbench status."""

from typing import Dict

import onboarding
import workbench_runtime
from agent_catalog import assistant_to_agent_map, catalog_for_client
from config import ALLOWED_AGENTS, BRIEFS_DIR, TEST_MODE, WECHAT_DIR, effective_time_zone, workbench_now
from dispatch_adapters import get_adapters_snapshot
from import_sources import import_source_key, load_import_source_progress
from llm_service import effective_model_label
from local_schedules import inject_local_schedules
from onboarding import settings as onboarding_settings
from storage import load_all_attachments, load_local_skills, read_latest_matching
from store import default_store
from wechat_archive import wechat_collection_start
from workbench_mcp import mcp_client_config


_OVERVIEW_ADAPTERS = None


def overview_adapters():
    global _OVERVIEW_ADAPTERS
    if _OVERVIEW_ADAPTERS is None or workbench_runtime.clock().monotonic() - _OVERVIEW_ADAPTERS[0] >= 120:
        _OVERVIEW_ADAPTERS = (workbench_runtime.clock().monotonic(), get_adapters_snapshot())
    return _OVERVIEW_ADAPTERS[1]


def build_overview():
    store = default_store()
    events, tasks_data = [], {"items": []}
    inject_local_schedules(events, tasks_data)
    categories = store.list_categories()
    projects = store.list_card_contexts()
    projects_updated_at = store.get_board_meta()["updated_at"]

    bound_map: Dict[tuple, str] = {}
    for card in projects:
        source = card.get("linked_source")
        if (card.get("status") not in {"archived", "deprecated"} and isinstance(source, dict)
                and source.get("local") and source.get("kind") and source.get("item_id")):
            bound_map[(source["kind"], source["item_id"])] = card["id"]

    preferences = onboarding_settings()
    source_progress = {}
    for entry in load_import_source_progress().values():
        if entry.get("locally_applied") or not entry.get("sync_state"):
            source_progress.setdefault(entry["source_id"], []).append(entry["line"])
    for kind, items in (("event", events), ("task", tasks_data.get("items", []))):
        for item in items:
            item["bound_project_id"] = bound_map.get((kind, item["id"]))
            key = import_source_key(kind, item["id"])
            if key in source_progress and not item["bound_project_id"]:
                item["import_progress"] = source_progress[key]

    assistant_map = assistant_to_agent_map()
    assistant_agents = list(dict.fromkeys(
        assistant_map[key] for key in (preferences.get("tools") or []) if key in assistant_map))
    human_brief = read_latest_matching(BRIEFS_DIR, "*_human.md")
    today = workbench_now().date().isoformat()
    if human_brief and not human_brief["filename"].startswith(today):
        human_brief = None
    collection_start = wechat_collection_start()
    att_raw = read_latest_matching(WECHAT_DIR, "*_attachments.md")
    attachments = load_all_attachments()

    return {
        "updated_at": workbench_now().strftime("%Y-%m-%d %H:%M:%S"),
        "projects_updated_at": projects_updated_at,
        "categories": categories,
        "candidate_count": sum(row["state"] == "pending" for row in store.list_candidates()),
        "projects": projects,
        "assistant_agents": assistant_agents,
        "calendar_events": events,
        "tasks": tasks_data,
        "human_brief": human_brief,
        "brief_generation": (preferences.get("brief_generation") if human_brief
                             and human_brief["filename"] == f"{preferences.get('brief_last_success_date')}_human.md"
                             else None),
        "messages_mode": "auto" if (
            preferences.get("wechat")
            and preferences.get("frequency") != "manual"
        ) else "manual",
        "wechat_has_collected": bool(collection_start),
        "wechat_last_collected_at": collection_start,
        "wechat_last_schedule": preferences.get("wechat_last_schedule"),
        "wechat_filters": onboarding.wechat_filter_config(),
        "attachments_file": att_raw["filename"] if att_raw else None,
        "attachments": attachments,
        "skills": load_local_skills(),
        "agents": ALLOWED_AGENTS,
        "agent_catalog": catalog_for_client(),
        "model_configured": bool(effective_model_label()),
        # 运行时兼容矩阵：可用 / 不可用 / 无法确认 / 未接入，UI 与验收报告共用。
        "dispatch_adapters": overview_adapters(),
        "mcp_config": mcp_client_config(),
        "test_mode": TEST_MODE,
        "time_zone": getattr(effective_time_zone(), "key", None),
    }
