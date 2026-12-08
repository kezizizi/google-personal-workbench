"""Synthetic schedule, mode, format, and profile isolation checks for briefs."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))


def assert_five_sections(text: str, titles):
    for title in titles:
        assert text.count(f"## {title}") == 1, (title, text)
    assert len([line for line in text.splitlines() if line.startswith("## ")]) == 5, text


def main():
    import config
    import config_kernel
    import onboarding
    import server
    import daily_brief  # noqa: E402
    import local_schedules  # noqa: E402
    import overview  # noqa: E402
    from split_patch import patch_server, patch_server_multiple  # noqa: E402

    profile = "public"
    assert config.TEST_MODE and config.RUNTIME_PROFILE == profile
    assert config.DATA_DIR == ROOT / ".workbench-test" / str(config.PORT)
    expected_brief_dir = config.DATA_DIR / "03_daily_briefs"
    assert overview.BRIEFS_DIR == expected_brief_dir
    assert onboarding.SETTINGS.is_relative_to(config.DATA_DIR)
    overview.BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    for day in ("2031-04-04", "2031-04-06", "2031-04-07", "2031-04-08"):
        (overview.BRIEFS_DIR / f"{day}_human.md").unlink(missing_ok=True)
    config.PROJECTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    config.PROJECTS_JSON.write_text(json.dumps({"projects": []}), encoding="utf-8")
    onboarding.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    onboarding.SETTINGS.write_text("{}", encoding="utf-8")
    # This run may reuse a previous run's port/data dir: reset the shared
    # workbench.json too, otherwise its stale brief_mode leaks through the
    # settings() fallback for keys missing from onboarding.json.
    workbench_json = config.CONFIG_DIR / "workbench.json"
    config_kernel.atomic_write_json(workbench_json, config_kernel.DEFAULTS["workbench.json"])
    config.WORKBENCH_CONFIG.clear()
    config.WORKBENCH_CONFIG.update(config_kernel.DEFAULTS["workbench.json"])


    onboarding.save_step("timezone", {"time_zone": "Asia/Shanghai"})
    now = dt.datetime(2031, 4, 4, 10, tzinfo=config.named_time_zone("Asia/Shanghai"))
    wx = ("## 会话扫描统计\n- 扫描元数据\n## 重点消息原文\n"
          "- [2031-04-04 09:10] 示例：请准备样例材料\n"
          "- [2031-04-04 09:12] 示例：请确认交付时间\n")
    schedules = ([{"name": f"过期活动 {i}", "kind": "event", "start_at": "2031-04-03"} for i in range(12)]
                 + [{"name": "窗口末日活动", "kind": "event", "start_at": "2031-04-06"},
                    {"name": "窗口外活动", "kind": "event", "start_at": "2031-04-07"},
                    {"name": "逾期待办示例", "kind": "task", "start_at": "2031-04-03"}])
    with patch_server_multiple(load_local_schedules=lambda: schedules,
                        fetch_google_data=lambda **kwargs: ([], {"items": []}, []),
                        _latest_wechat_excerpt=lambda: wx, call_llm_with_meta=lambda *a, **kw: (False, "限流", "")):
        brief, mode = daily_brief._build_brief_content(now)
    assert mode == "local_fallback", mode
    assert_five_sections(brief, daily_brief.BRIEF_SECTION_TITLES)
    assert "窗口末日活动" in brief and "过期活动" not in brief and "窗口外活动" not in brief, brief
    assert "逾期待办示例" in brief, brief
    parts = brief.split("\n## ")
    assert "请准备样例材料" in parts[1] and "请确认交付时间" in parts[2], brief
    assert "扫描元数据" not in brief, brief

    # Defaults and persisted mode/time are profile-local and timezone-aware.
    fresh = onboarding.settings()
    assert fresh["brief_mode"] == "daily" and fresh["brief_time"] == "09:00", fresh
    assert onboarding.save_step("brief", {"mode": "daily", "time": "09:00"}) == {
        "brief_mode": "daily", "brief_time": "09:00",
    }
    onboarding.save_step("brief", {"mode": "off", "time": "09:00"})
    assert onboarding.settings()["brief_mode"] == "off"
    onboarding.save_step("brief", {"mode": "wechat", "time": "09:00"})
    onboarding.save_step("brief", {"mode": "daily", "time": "09:00"})
    onboarding.update_settings(time_zone="Asia/Shanghai")
    local_now = local_schedules.workbench_now()
    assert getattr(local_now.tzinfo, "key", None) == "Asia/Shanghai"

    previous_date = "2031-04-04"
    overview.BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    historical = overview.BRIEFS_DIR / f"{previous_date}_human.md"
    historical.write_text("synthetic historical brief", encoding="utf-8")
    historical_before = historical.read_bytes()

    # Both model and local fallback are normalized to five exact headings.
    empty_context = ([], [], {"items": []}, [], [], "")
    model_text = "\n\n".join(f"## {title}\n\n" + ("model section" if i == 0 else "")
                              for i, title in enumerate(daily_brief.BRIEF_SECTION_TITLES))
    with patch_server("_brief_context", return_value=empty_context), \
            patch_server("call_llm_with_meta", return_value=(True, model_text, "fixture-model")):
        model_content, generation_mode = daily_brief._build_brief_content(
            dt.datetime(2031, 4, 5, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai")))
    assert generation_mode == "llm"
    assert_five_sections(model_content, daily_brief.BRIEF_SECTION_TITLES)
    assert "暂无" in model_content
    with patch_server("_brief_context", return_value=empty_context), \
            patch_server("call_llm_with_meta", return_value=(False, "fixture unavailable", "")):
        fallback_content, generation_mode = daily_brief._build_brief_content(
            dt.datetime(2031, 4, 5, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai")))
    assert generation_mode == "local_fallback"
    assert_five_sections(fallback_content, daily_brief.BRIEF_SECTION_TITLES)
    assert all(f"## {title}\n\n暂无" in fallback_content for title in daily_brief.BRIEF_SECTION_TITLES)
    assert "agent_brief" not in overview.build_overview(local_only=True)

    # Startup catch-up is due after 09:00, happens once, and respects the user's timezone.
    generated = []

    def fixture_build(now):
        generated.append(now.date().isoformat())
        return model_content, "llm"

    with patch_server("_build_brief_content", side_effect=fixture_build):
        before_target = dt.datetime(2031, 4, 6, 8, 59, tzinfo=config.named_time_zone("Asia/Shanghai"))
        assert daily_brief.run_daily_brief_schedule(before_target, startup=True)["skipped"] == "not_due"
        missed_start = dt.datetime(2031, 4, 6, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))
        first = daily_brief.run_daily_brief_schedule(missed_start, startup=True)
        second = daily_brief.run_daily_brief_schedule(missed_start, startup=True)
        assert first["ok"] and second["skipped"] == "already_generated"
        at_target = dt.datetime(2031, 4, 7, 9, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))
        assert daily_brief.run_daily_brief_schedule(at_target)["ok"]
        concurrent_target = dt.datetime(2031, 4, 8, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai"))
        with ThreadPoolExecutor(max_workers=6) as pool:
            concurrent = list(pool.map(
                lambda _index: daily_brief.run_daily_brief_schedule(concurrent_target, startup=True), range(6)))
    assert generated == ["2031-04-06", "2031-04-07", "2031-04-08"], generated
    assert sum(bool(result.get("ok") and result.get("mode")) for result in concurrent) == 1, concurrent
    assert all(result.get("ok") or result.get("skipped") == "already_generated" for result in concurrent)
    assert (overview.BRIEFS_DIR / "2031-04-06_human.md").is_file()
    assert (overview.BRIEFS_DIR / "2031-04-07_human.md").is_file()

    # WeChat mode updates one date file only after a successful non-empty collection.
    onboarding.save_step("brief", {"mode": "wechat", "time": "09:00"})
    log_path = config.WECHAT_DIR / "fixture_wechat_raw.md"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("synthetic new message", encoding="utf-8")
    base = {"ok": True, "total_messages": 1, "md_path": str(log_path)}
    source_generated = []

    def fixture_source_build(now):
        source_generated.append(now.date().isoformat())
        return model_content, "llm"

    with patch_server("_build_brief_content", side_effect=fixture_source_build):
        assert daily_brief.maybe_generate_brief_from_collection({**base, "total_messages": 0})["skipped"] == "empty"
        assert daily_brief.maybe_generate_brief_from_collection({**base, "ok": False})["skipped"] == "empty"
        assert daily_brief.maybe_generate_brief_from_collection({"ok": True, "total_messages": 1})["skipped"] == "no_log"
        outside = config.DATA_DIR / "outside_wechat_raw.md"
        outside.write_text("synthetic", encoding="utf-8")
        assert daily_brief.maybe_generate_brief_from_collection({"ok": True, "total_messages": 1,
            "md_path": str(outside)})["skipped"] == "outside_wechat"
        first_wx = daily_brief.maybe_generate_brief_from_collection(base)
        second_wx = daily_brief.maybe_generate_brief_from_collection(base)
        assert first_wx["ok"] and second_wx["ok"]
    today_path = overview.BRIEFS_DIR / f"{local_schedules.workbench_now().date().isoformat()}_human.md"
    assert today_path.is_file()
    assert len(source_generated) == 2
    assert [p.name for p in overview.BRIEFS_DIR.glob("*_human.md")].count(today_path.name) == 1

    failed_handler = Mock(spec=server.WorkbenchHandler)
    with patch_server("run_cmd", return_value=(1, json.dumps({**base, "ok": False}), "")), \
            patch_server("maybe_generate_brief_from_collection",
                         wraps=daily_brief.maybe_generate_brief_from_collection) as collection_gate, \
            patch_server("generate_daily_brief") as generated_from_collect:
        server.WorkbenchHandler.handle_collect_wechat(failed_handler, {"mode": "since_last"})
        collection_gate.assert_called_once()
        generated_from_collect.assert_not_called()

    # Switching to off stops both trigger paths and preserves all existing files.
    onboarding.save_step("brief", {"mode": "off", "time": "09:00"})
    before_files = {p.name: p.read_bytes() for p in overview.BRIEFS_DIR.glob("*_human.md")}
    with patch_server("_build_brief_content", side_effect=AssertionError("off mode generated")):
        assert daily_brief.run_daily_brief_schedule(
            dt.datetime(2031, 4, 8, 10, 0, tzinfo=config.named_time_zone("Asia/Shanghai")), startup=True)["skipped"] == "mode"
        assert daily_brief.maybe_generate_brief_from_collection(base)["skipped"] == "mode"
    after_files = {p.name: p.read_bytes() for p in overview.BRIEFS_DIR.glob("*_human.md")}
    assert before_files == after_files
    assert historical.read_bytes() == historical_before
    print(f"DAILY_BRIEF_MODES_AND_ISOLATION_OK profile={profile} path={overview.BRIEFS_DIR}")


if __name__ == "__main__":
    main()
