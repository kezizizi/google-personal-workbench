"""Read the local board, schedules and workbench status."""

from typing import Dict

import inbox
import onboarding
import workbench_runtime
from agent_catalog import assistant_to_agent_map, catalog_for_client
from config import ALLOWED_AGENTS, BRIEFS_DIR, TEST_MODE, WECHAT_DIR, effective_time_zone, workbench_now
from dispatch_adapters import get_adapters_snapshot
from llm_service import effective_model_label
from local_schedules import inject_local_schedules
from onboarding import settings as onboarding_settings
from storage import load_all_attachments, load_local_skills, read_latest_matching
from store import default_store
from wechat_archive import wechat_collection_start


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
    live_card_ids = {card["id"] for card in projects if card.get("status") != "archived"}
    for card in projects:
        source = card.get("linked_source")
        if (card.get("status") != "archived" and isinstance(source, dict)
                and source.get("local") and source.get("kind") and source.get("item_id")):
            bound_map[(source["kind"], source["item_id"])] = card["id"]

    inbox_types = inbox.type_counts(store)
    preferences = onboarding_settings()
    for kind, items in (("event", events), ("task", tasks_data.get("items", []))):
        for item in items:
            direct = item.get("bound_project_id")
            if direct and direct in live_card_ids:
                item["bound_project_id"] = direct
            else:
                item["bound_project_id"] = bound_map.get((kind, item["id"]))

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
        "candidate_count": sum(row["count"] for row in inbox_types),
        "inbox_types": inbox_types,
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
        "test_mode": TEST_MODE,
        "time_zone": getattr(effective_time_zone(), "key", None),
    }
