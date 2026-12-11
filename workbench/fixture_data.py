"""Deterministic synthetic dataset seeder for the fixture instance (port 19066).

All names, identifiers, messages, and paths are 100% synthetic and pass
`privacy_scan_test.py`. Seeding is deterministic for a given `today` anchor date.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, Optional

from config import workbench_now
from storage import atomic_write_json, atomic_write_text
from store import Actor, Store, forget_default_store

FIXTURE_MARKER = ".fixture_instance.json"


def _seed_configs(data_dir: Path, today: dt.date) -> None:
    workbench_cfg = {
        "owner_name": "林知行",
        "owner_aliases": ["知行"],
        "builtin_provider": "DeepSeek",
        "builtin_model": "deepseek-chat",
        "custom_api": "",
        "time_zone": "Asia/Shanghai",
        "browser_time_zone": "Asia/Shanghai",
        "brief_time": "08:30",
        "onboarding_done": True,
        "model_source": "api",
        "tools": ["Codex", "Claude", "Antigravity"],
    }
    wechat_cfg = {
        "enabled": False,
        "cli_path": "",
        "sessions": [],
        "exclude_group_keywords": ["合成广告通知"],
        "protected_subtrees": ["_archive_only"],
        "rules": [],
        "session_rules": {
            "wxid_a": "collect",
            "wxid_b": "archive_only",
        },
        "sources": {"groups": True, "private": True},
        "attachments": {"enabled": False},
        "schedule_mode": "manual",
        "interval_hours": 2,
        "fixed_times": [],
    }
    tools_cfg = {"terminal": "", "agent_cli": {}, "skills_dir": "", "workspace_root": ""}
    atomic_write_json(data_dir / "config" / "workbench.json", workbench_cfg)
    atomic_write_json(data_dir / "config" / "onboarding.json", {
        "completed": True,
        "owner_name": "林知行",
        "tools": ["Codex", "Claude", "Antigravity"],
        "brief_mode": "daily",
        "brief_time": "08:30",
    })
    atomic_write_json(data_dir / "config" / "wechat.json", wechat_cfg)
    atomic_write_json(data_dir / "config" / "tools.json", tools_cfg)
    atomic_write_text(data_dir / "config" / "memory.md", "")

    profile_text = (
        "# 身份档案（合成示例）\n\n"
        "- 姓名：林知行\n"
        "- 角色：产品研发负责人（合成角色）\n"
        "- 关注方向：个人工作台前端重构、季度路线图推进、日程协同。\n"
    )
    atomic_write_text(data_dir / "00_profile" / "USER_PROFILE.md", profile_text)
    atomic_write_json(data_dir / "00_profile" / "identity_profile.json", {
        "text": "称呼与别名：林知行、知行\n角色：产品研发负责人（合成示例）\n单位或组织：示例工作室",
        "revision": "fixture-rev-1",
    })
    atomic_write_text(
        data_dir / "00_profile" / "AGENT_ROUTING.md",
        "# 默认助手分工（合成示例）\n\n- 代码实现：Codex\n- 调研分析：Claude Code\n",
    )

    brief_day = today.isoformat()
    atomic_write_text(
        data_dir / "03_daily_briefs" / f"{brief_day}_brief.md",
        f"# {brief_day} 每日简报（合成示例）\n\n"
        "## 今日焦点\n"
        "- 推进「整理季度产品路线图」：完成设计评审与接口核对。\n"
        "- 跟进「核对接口契约测试」：查看阻塞项并确认解决方案。\n\n"
        "## 待处理收件箱\n"
        "- 3 条待确认候选卡（含微信分析、手工粘贴、补分析来源）。\n"
        "- 1 条待核验助手进展。\n",
    )


def _seed_wechat_and_attachments(data_dir: Path, today: dt.date) -> Path:
    day = today.isoformat()
    attachment = data_dir / "02_inbox" / "manual_uploads" / "合成会议纪要.txt"
    atomic_write_text(
        attachment,
        f"合成会议纪要（{day}）\n1. 确认下周完成季度路线图评审。\n2. 补充合成数据实例的巡检脚本。\n",
    )

    archive_md = data_dir / "02_inbox" / "wechat" / f"{day}_0930_wechat_raw.md"
    atomic_write_text(
        archive_md,
        f"# 微信消息归档（合成示例 {day}）\n\n"
        "## 合成项目协作群 (wxid_a)\n"
        "- [09:12] 周明：请明天下午前把季度路线图评审材料发到群里。\n"
        "- [09:15] 林知行：收到，今天下午整理完。\n\n"
        "## 合成资料备份群 (wxid_b)\n"
        "- [09:20] 陈安：已上传本周参考文档归档。\n",
    )
    archive_json = data_dir / "02_inbox" / "wechat" / f"{day}_0930_wechat_raw.json"
    atomic_write_json(archive_json, {
        "collected_at": f"{day}T09:30:00+08:00",
        "sessions": [
            {"id": "wxid_a", "name": "合成项目协作群", "kind": "group", "message_count": 2},
            {"id": "wxid_b", "name": "合成资料备份群", "kind": "group", "message_count": 1},
        ],
    })

    # Synthetic skill so skill discovery in DATA_DIR/skills is populated.
    atomic_write_text(
        data_dir / "skills" / "demo-review" / "SKILL.md",
        "---\nname: demo-review\ndescription: 合成示例评审技能，用于本地测试展示。\n---\n\n# 合成示例技能\n",
    )

    # Synthetic runtime files for Settings -> Models / Assistants tabs.
    atomic_write_json(data_dir / "runtime" / "endpoint-profiles.json", {
        "active": "ep-deepseek-demo",
        "profiles": {
            "ep-deepseek-demo": {
                "label": "DeepSeek 合成示例",
                "platform": "deepseek",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "",
            }
        },
    })
    atomic_write_json(data_dir / "runtime" / "assistant-accounts.json", {
        "active": "acct-codex-demo",
        "accounts": {
            "acct-codex-demo": "Codex 合成账号",
        },
        "antigravity": {
            "active": "",
            "accounts": {},
        },
    })
    return attachment


def _seed_store(data_dir: Path, today: dt.date, attachment: Path) -> Dict[str, Any]:
    forget_default_store()
    store = Store(data_dir)
    try:
        actor = Actor(kind="user", name="林知行", source="fixture")
        assistant_actor = Actor(kind="assistant", name="Codex", source="dispatch")

        # 1. Categories (4 populated + 1 empty)
        existing_cats = {cat["name"]: cat["id"] for cat in store.list_categories()}
        cat_specs = [
            ("work", "工作", "#2563EB"),
            ("academic", "学习", "#16A34A"),
            ("workbench", "工作台", "#1F5EFF"),
            ("life", "个人生活", "#65A30D"),
            ("reading", "阅读笔记", "#8B5CF6"),
        ]
        cat_ids: Dict[str, str] = {}
        for key, name, color in cat_specs:
            if name in existing_cats:
                cat_ids[key] = existing_cats[name]
            else:
                created, _ = store.create_category({"name": name, "color": color}, actor)
                cat_ids[key] = created["id"]

        day0 = today.isoformat()
        day1 = (today + dt.timedelta(days=1)).isoformat()
        day2 = (today + dt.timedelta(days=2)).isoformat()
        day_prev = (today - dt.timedelta(days=1)).isoformat()

        # 2. Action Cards
        card_focus, _ = store.create_card({
            "name": "整理季度产品路线图",
            "category": cat_ids["workbench"],
            "status": "in_progress",
            "background": "需要汇总本季度各模块的优先级与里程碑，供团队同步评审。",
            "goal": "输出一页清晰的路线图与风险清单，并完成内部对齐。",
            "completion_criteria": "1. 里程碑时间线完整\n2. 阻塞项均标明负责人\n3. 评审会确认通过",
            "progress": ["已完成初稿大纲整理"],
        }, actor)
        s1, _ = store.create_step(card_focus["id"], {
            "text": "收集各子模块需求与排期",
            "owner": "human",
            "status": "done",
        }, actor)
        s2, _ = store.create_step(card_focus["id"], {
            "text": "编写路线图对比表与风险说明",
            "owner": "agent",
            "status": "in_progress",
        }, actor)
        s3, _ = store.create_step(card_focus["id"], {
            "text": "组织季度路线图评审会并定稿",
            "owner": "human",
            "status": "todo",
        }, actor)
        store.create_relation(card_focus["id"], {"from": s1["id"], "to": s2["id"]}, actor)
        store.create_relation(card_focus["id"], {"from": s2["id"], "to": s3["id"]}, actor)

        card_blocked, _ = store.create_card({
            "name": "核对接口契约测试",
            "category": cat_ids["work"],
            "status": "blocked",
            "background": "需要确认新版接口字段与旧版兼容边界。",
            "goal": "补齐契约测试用例并确保全量通过。",
            "completion_criteria": "所有契约测试绿灯，无未说明的破坏性变更。",
        }, actor)
        store.create_step(card_blocked["id"], {
            "text": "等待上游提供测试夹具说明",
            "owner": "human",
            "status": "todo",
        }, actor)

        card_verify, _ = store.create_card({
            "name": "整理文献阅读摘要",
            "category": cat_ids["academic"],
            "status": "needs_verification",
            "background": "针对本周三篇人机交互论文提取核心方法与实验结论。",
            "goal": "形成结构化阅读笔记，方便后续引用。",
            "completion_criteria": "每篇论文包含问题定义、方法、局限三段摘要。",
        }, actor)
        store.create_step(card_verify["id"], {
            "text": "核验助手生成的论文摘要要点",
            "owner": "human",
            "status": "in_progress",
        }, actor)

        # Ongoing card (created directly on board, no linked calendar entry, no dispatch history)
        store.create_card({
            "name": "每日体能与作息记录",
            "category": cat_ids["life"],
            "status": "pending",
            "background": "长期维持每周三次跑步与规律作息。",
            "goal": "连续四周保持稳定节奏。",
            "completion_criteria": "每周完成至少三次 30 分钟以上有氧运动。",
        }, actor)

        # Done card (with archived run for DispatchDesk archive view)
        card_done, _ = store.create_card({
            "name": "完成月度账单归档",
            "category": cat_ids["work"],
            "status": "done",
            "background": "汇总上月报销与预算执行情况。",
            "goal": "归档凭证并更新台账。",
            "completion_criteria": "台账核对无误。",
        }, actor)

        # Uncategorized card
        store.create_card({
            "name": "整理桌面常用工具清单",
            "category": "",
            "status": "in_progress",
            "background": "把常用的本地脚本和快捷键收拢到一处。",
            "goal": "形成一份可复用的工具说明。",
        }, actor)

        # 3. Calendar Entries (all-day x4, multi-day, timed, completed todo, repeating)
        all_day_items = [
            ("版本发布冻结日", cat_ids["workbench"], "event"),
            ("提交季度预算初稿", cat_ids["work"], "todo"),
            ("团队知识库月度整理", cat_ids["academic"], "event"),
            ("体检预约确认", cat_ids["life"], "todo"),
        ]
        for title, cat, kind in all_day_items:
            fields: Dict[str, Any] = {
                "title": title,
                "kind": kind,
                "category": cat,
                "notes": "合成全天日程示例",
            }
            if kind == "todo":
                fields["due_at"] = day0
            else:
                fields["start_at"] = day0
                fields["end_at"] = day0
            store.create_calendar_entry(fields, actor)

        # Multi-day event
        store.create_calendar_entry({
            "title": "合成设计冲刺周",
            "kind": "event",
            "category": cat_ids["workbench"],
            "start_at": day0,
            "end_at": day2,
            "location": "线上协作空间",
            "notes": "跨天日程示例，覆盖连续三天。",
        }, actor)

        # Timed events (one linked to card_focus, one linked to card_blocked)
        store.create_calendar_entry({
            "title": "季度路线图评审会",
            "kind": "event",
            "category": cat_ids["workbench"],
            "start_at": f"{day0}T14:00:00+08:00",
            "end_at": f"{day0}T15:30:00+08:00",
            "location": "3号会议室",
            "notes": "对齐季度里程碑与资源分配。",
            "card_id": card_focus["id"],
        }, actor)
        store.create_calendar_entry({
            "title": "接口契约联调",
            "kind": "event",
            "category": cat_ids["work"],
            "start_at": f"{day1}T10:00:00+08:00",
            "end_at": f"{day1}T11:00:00+08:00",
            "location": "语音会议",
            "card_id": card_blocked["id"],
        }, actor)

        # Completed to-do
        store.create_calendar_entry({
            "title": "完成周报汇总发送",
            "kind": "todo",
            "category": cat_ids["work"],
            "due_at": day0,
            "status": "done",
            "notes": "已完成待办示例。",
        }, actor)

        # Repeating daily event & repeating weekly to-do
        store.create_calendar_entry({
            "title": "晨间站会同步",
            "kind": "event",
            "category": cat_ids["workbench"],
            "start_at": f"{day_prev}T09:30:00+08:00",
            "end_at": f"{day_prev}T09:45:00+08:00",
            "recurrence": {"frequency": "daily"},
            "notes": "每日重复日程示例。",
        }, actor)
        rep_todo, _ = store.create_calendar_entry({
            "title": "每周备份与巡检核对",
            "kind": "todo",
            "category": cat_ids["life"],
            "due_at": day0,
            "recurrence": {
                "frequency": "weekly",
                "weekdays": [today.weekday()],
            },
            "notes": "每周重复待办示例。",
        }, actor)
        store.update_calendar_entry(
            rep_todo["id"],
            {"occurrence_completion": {"date": day0, "done": True}},
            rep_todo["revision"],
            actor,
        )

        # Calendar page patrol (#130): overdue, undated and repeating-overdue to-dos
        day_old3 = (today - dt.timedelta(days=3)).isoformat()
        day_old9 = (today - dt.timedelta(days=9)).isoformat()
        store.create_calendar_entry({
            "title": "归还合成资料室借阅",
            "kind": "todo",
            "category": cat_ids["academic"],
            "due_at": day_old9,
            "notes": "逾期待办示例。",
        }, actor)
        store.create_calendar_entry({
            "title": "更新合成设备清单",
            "kind": "todo",
            "category": cat_ids["work"],
            "due_at": day_old3,
            "notes": "逾期待办示例。",
        }, actor)
        store.create_calendar_entry({
            "title": "整理合成灵感收集夹",
            "kind": "todo",
            "category": cat_ids["life"],
            "notes": "无截止日期待办示例。",
        }, actor)
        store.create_calendar_entry({
            "title": "每日合成数据核对",
            "kind": "todo",
            "category": cat_ids["workbench"],
            "due_at": day_old3,
            "recurrence": {"frequency": "daily"},
            "notes": "每日重复待办示例，最近几次发生尚未完成。",
        }, actor)

        # 4. Dispatch history, runs, agent_events, proposals, verifications
        dispatch_id_1 = "disp-fixture-001"
        dispatch_id_2 = "disp-fixture-002"
        run_id_1 = "run-fixture-001"
        run_id_assign_1 = "run-fixture-assign-001"
        run_id_archived = "run-fixture-archived-001"

        store.record_dispatch_event(
            card_focus["id"], dispatch_id_1, "dispatched", actor,
            extra={"agent": "Codex", "summary": "梳理季度路线图对比表"},
        )
        store.record_dispatch_event(
            card_blocked["id"], dispatch_id_2, "dispatched", actor,
            extra={"agent": "Claude", "summary": "排查接口契约测试阻塞"},
        )

        store.save_run({
            "id": run_id_1,
            "dispatch_id": dispatch_id_1,
            "card_id": card_focus["id"],
            "card_name": card_focus["name"],
            "agent": "Codex",
            "role": "lead",
            "team": ["Codex", "Claude"],
            "state": "done",
            "plan_mode": True,
            "isolated": True,
            "workspace_dir": "/synthetic-workspace/roadmap-demo",
            "native_session_id": "sess-fixture-001",
            "turn_index": 1,
            "created_at": f"{day0}T10:00:00+08:00",
            "updated_at": f"{day0}T10:12:00+08:00",
            "finished_at": f"{day0}T10:12:00+08:00",
            "summary": "已完成路线图初稿对比表，等待评审会确认。",
        })
        store.append_agent_event(run_id_1, {
            "kind": "user_message",
            "prompt": True,
            "text": "任务目标：梳理季度路线图对比表与风险说明。\n完成标准：输出各模块排期对比与阻塞项清单。",
        })
        store.append_agent_event(run_id_1, {
            "kind": "thinking",
            "text": "先读取行动卡背景与已有步骤，再拆分模块风险核对任务给协作助手。",
        })
        store.append_agent_event(run_id_1, {
            "kind": "assignment_started",
            "agent": "Claude",
            "run_id": run_id_assign_1,
            "instruction": "核对人机交互与工作台模块的风险清单，补充缓解措施。",
            "step_ids": [s2["id"]],
        })
        store.append_agent_event(run_id_1, {
            "kind": "tool_call",
            "tool": "read_card",
            "summary": "读取季度产品路线图卡片上下文",
        })
        store.append_agent_event(run_id_1, {
            "kind": "file_change",
            "action": "edit",
            "paths": ["docs/roadmap-comparison.md"],
        })
        store.append_agent_event(run_id_1, {
            "kind": "test",
            "ok": True,
            "command": "py -3.15 workbench/tests/smoke_test.py",
            "text": "SMOKE_TEST_ALL_PASSED (12 checks)",
        })
        store.append_agent_event(run_id_1, {
            "kind": "assignment_ended",
            "agent": "Claude",
            "run_id": run_id_assign_1,
            "state": "done",
            "text": "已补充 3 项模块风险与缓解措施。",
        })
        store.append_agent_event(run_id_1, {
            "kind": "message",
            "text": "已整合各模块排期对比表与风险缓解方案，请评审。",
        })
        store.append_agent_event(run_id_1, {
            "kind": "turn_ended",
            "ok": True,
            "text": "本轮已完成路线图对比表与风险说明。",
        })

        store.save_run({
            "id": run_id_assign_1,
            "dispatch_id": dispatch_id_1,
            "card_id": card_focus["id"],
            "card_name": card_focus["name"],
            "agent": "Claude",
            "role": "assignment",
            "parent_run_id": run_id_1,
            "instruction": "核对人机交互与工作台模块的风险清单，补充缓解措施。",
            "state": "done",
            "workspace_dir": "/synthetic-workspace/roadmap-demo",
            "native_session_id": "sess-fixture-assign-001",
            "turn_index": 1,
            "created_at": f"{day0}T10:03:00+08:00",
            "updated_at": f"{day0}T10:09:00+08:00",
            "finished_at": f"{day0}T10:09:00+08:00",
            "summary": "已补充 3 项模块风险与缓解措施。",
        })
        store.append_agent_event(run_id_assign_1, {
            "kind": "user_message",
            "prompt": True,
            "text": "核对人机交互与工作台模块的风险清单，补充缓解措施。",
        })
        store.append_agent_event(run_id_assign_1, {
            "kind": "thinking",
            "text": "检查前端重构与接口契约测试之间的依赖风险。",
        })
        store.append_agent_event(run_id_assign_1, {
            "kind": "message",
            "text": "已梳理出 3 项关键风险及对应缓解措施。",
        })
        store.append_agent_event(run_id_assign_1, {
            "kind": "turn_ended",
            "ok": True,
            "text": "分工任务已完成。",
        })

        store.save_run({
            "id": run_id_archived,
            "dispatch_id": "disp-fixture-archived-001",
            "card_id": card_done["id"],
            "card_name": card_done["name"],
            "agent": "Codex",
            "role": "single",
            "state": "done",
            "workspace_dir": "/synthetic-workspace/monthly-bill",
            "native_session_id": "sess-fixture-archived-001",
            "turn_index": 1,
            "created_at": f"{day_prev}T14:00:00+08:00",
            "updated_at": f"{day_prev}T14:10:00+08:00",
            "finished_at": f"{day_prev}T14:10:00+08:00",
            "summary": "已完成上月报销凭证归档与台账核对。",
        })
        store.append_agent_event(run_id_archived, {
            "kind": "user_message",
            "prompt": True,
            "text": "任务目标：归档凭证并更新台账。\n完成标准：台账核对无误。",
        })
        store.append_agent_event(run_id_archived, {
            "kind": "turn_ended",
            "ok": True,
            "text": "月度账单已归档，台账核对无误。",
        })

        dispatch_logs = [
            {
                "id": dispatch_id_1,
                "timestamp": f"{day0}T10:00:00+08:00",
                "project_id": card_focus["id"],
                "project_name": card_focus["name"],
                "channel": "local_cli",
                "agents": ["Codex", "Claude"],
                "lead_agent": "Codex",
                "recommended_agents": ["Codex", "Claude"],
                "user_edited": True,
                "generated_prompt": "任务目标：梳理季度路线图对比表与风险说明。\n完成标准：输出各模块排期对比与阻塞项清单。",
                "final_prompt": "任务目标：梳理季度路线图对比表与风险说明，并补充评审会结论。\n完成标准：输出各模块排期对比与阻塞项清单，附风险缓解建议。",
                "outcome": {"state": "done", "last_summary": "已完成路线图对比表与风险说明，待评审会确认。"},
            },
            {
                "id": dispatch_id_2,
                "timestamp": f"{day_prev}T16:20:00+08:00",
                "project_id": card_blocked["id"],
                "project_name": card_blocked["name"],
                "channel": "local_cli",
                "agents": ["Claude"],
                "lead_agent": "Claude",
                "recommended_agents": ["Claude"],
                "user_edited": False,
                "generated_prompt": "任务目标：排查接口契约测试阻塞。\n完成标准：定位测试夹具差异并给出修复建议。",
                "final_prompt": "任务目标：排查接口契约测试阻塞。\n完成标准：定位测试夹具差异并给出修复建议。",
                "outcome": {"state": "failed", "last_summary": "等待上游测试夹具字段说明。"},
            },
        ]
        atomic_write_text(
            data_dir / "05_dispatch_logs" / "dispatch_history.jsonl",
            "\n".join(json.dumps(item, ensure_ascii=False) for item in dispatch_logs) + "\n",
        )

        # Proposals: one on card_focus (in palette/card) and one deferred to inbox
        store.create_proposal(
            "update_card",
            {"card_id": card_focus["id"], "progress": ["已补充路线图风险缓解措施"]},
            summary="为「整理季度产品路线图」追加风险缓解进展",
            reason="根据刚整理的评审材料补充进展记录",
            card_id=card_focus["id"],
            card_name=card_focus["name"],
        )
        inbox_prop = store.create_proposal(
            "create_calendar_entry",
            {"title": "下周三路线图复盘", "kind": "event", "start_at": f"{day2}T15:00:00+08:00"},
            summary="新建日程：下周三路线图复盘",
            reason="助手在对话中建议安排后续复盘时间",
        )
        store.defer_proposals([inbox_prop["id"]])

        # Pending verification linked to card_verify
        store.create_verification(
            card_verify["id"],
            {"progress": "已完成三篇论文的方法与局限对比表"},
            assistant_actor,
            session_id="disp-fixture-003",
        )

        # 5. Inbox Candidates (multiple sources, with evidence + attachment + handled)
        store.create_candidate({
            "kind": "event",
            "category": cat_ids["workbench"],
            "summary": "确认下周版本验收会议时间",
            "start_at": f"{day1}T14:30:00+08:00",
            "end_at": f"{day1}T15:30:00+08:00",
            "location": "2号会议室",
            "background": "来自合成项目协作群的会议通知。",
            "goal": "完成验收演示准备",
            "evidence": "周明：请大家预留明天下午两点半的验收会时间。",
            "source_text": "[09:12] 周明：请大家预留明天下午两点半的验收会时间。",
            "attachments": [str(attachment)],
        }, Actor(kind="system", name="微信分析", source="wechat"))

        store.create_candidate({
            "kind": "task",
            "category": cat_ids["work"],
            "summary": "整理巡检脚本使用说明",
            "due_at": day1,
            "background": "从会议记录文本粘贴解析得到。",
            "goal": "补全命令示例与注意事项",
            "evidence": "会议纪要第 2 条：补充合成数据实例的巡检脚本。",
            "source_text": "2. 补充合成数据实例的巡检脚本。",
        }, Actor(kind="system", name="手工粘贴", source="手工粘贴"))

        store.create_candidate({
            "kind": "task",
            "category": cat_ids["academic"],
            "summary": "归档本周技术分享参考资料",
            "due_at": day2,
            "background": "补分析历史会话提取的跟进事项。",
            "evidence": "陈安：本周技术分享的参考资料请周末前统一归档。",
            "source_text": "陈安：本周技术分享的参考资料请周末前统一归档。",
        }, Actor(kind="system", name="新会话确认后补分析", source="新会话确认后补分析"))

        handled_cand, _ = store.create_candidate({
            "kind": "task",
            "category": cat_ids["life"],
            "summary": "预约本周五社区阅览室座位",
            "due_at": day0,
            "evidence": "合成消息：周五阅览室开放预约。",
            "source_text": "合成消息：周五阅览室开放预约。",
        }, Actor(kind="system", name="微信分析", source="wechat"))
        store.confirm_candidate(
            handled_cand["id"],
            handled_cand["revision"],
            {
                "action": "entry",
                "fields": {"title": handled_cand["summary"], "category": cat_ids["life"],
                           "kind": "todo", "due_at": day0},
            },
        )

        # 6. Dispatch Preferences & Learning Suggestions
        store.create_dispatch_preference(
            {"kind": "global", "value": ""},
            "代码类派单优先输出变更摘要与测试命令结果",
            default_agent="Codex",
            evidence="历史派单记录一致采用先测试后汇报",
            state="active",
            source="user",
        )
        store.create_dispatch_preference(
            {"kind": "category", "value": "workbench"},
            "涉及界面改动时附上桌面与窄屏核对要点",
            default_agent="Antigravity",
            evidence="近期多次设计评审均要求双尺寸核对",
            state="suggested",
            source="review",
        )
        store.create_learning_suggestion(
            "identity",
            {"field": "roles", "value": "产品研发与前端架构负责人（合成示例）"},
            reason="近期多条行动卡均涉及前端重构与路线图评审",
            evidence=[{"ref": "board:1", "text": "行动卡「整理季度产品路线图」"}],
            fingerprint="fixture-identity-1",
        )

        # Create 1 backup so Settings -> Diagnostics has backup history.
        store.create_backup()

        return {
            "cards": len(store.list_cards()),
            "categories": len(store.list_categories()),
            "schedules": len(store.list_calendar_entries()),
            "candidates": len(store.list_candidates()),
            "verifications": len(store.list_verifications()),
            "proposals": len(store.list_proposals()),
            "runs": len(store.list_runs()),
        }
    finally:
        store.close()
        forget_default_store()


def fixture_model_reply(prompt_text: str = "", *, messages=None,
                        analysis: bool = False):
    """合成数据实例专用固定假模型：不访问任何外部网络或 CLI，返回可复现的合成结果。"""
    label = "合成假模型 · fixture-mock"
    if analysis:
        due_day = (workbench_now().date() + dt.timedelta(days=1)).isoformat()
        payload = {
            "proposals": [
                {
                    "mode": "create",
                    "kind": "task",
                    "category": "work",
                    "summary": "核对合成样例接口验收清单",
                    "due_at": due_day,
                    "goal": "确认合成数据实例下的接口响应与界面展示完整",
                    "background": "来自合成假模型的固定分析结果",
                    "evidence": "合成消息：请明天前核对完合成样例接口验收清单。",
                    "supporting_evidence": ["合成消息：请明天前核对完合成样例接口验收清单。"],
                    "source_text": ["林知行：请明天前核对完合成样例接口验收清单。"],
                }
            ]
        }
        return True, json.dumps(payload, ensure_ascii=False), label

    joined = "\n".join(str(m.get("content") or "") for m in (messages or []) if isinstance(m, dict))
    combined = f"{prompt_text}\n{joined}"
    if "简报" in combined or ("今日" in combined and "安排" in combined):
        return True, (
            "### 今日重点（合成假模型）\n"
            "- 推进焦点行动卡「整理季度产品路线图」，完成关键节点评审。\n"
            "- 留意收件箱中的待核验进展与合成候选卡。\n"
            "- 下午安排有项目同步会与日程待办。"
        ), label
    if "派单" in combined or "提示词" in combined or "brief" in combined.lower():
        return True, (
            "任务目标：完成当前行动卡的下一步骤并提交可核验的结果。\n"
            "完成标准：输出结构化变更摘要与验证记录，不触碰真实外部环境。\n"
            "注意事项：保持改动聚焦，完成后使用内部工具回写进展。"
        ), label
    return True, "这是合成假模型返回的固定回复，用于本地巡检与界面展示，未访问外部网络。", label


def seed_fixture_data(data_dir: Path, *, today: Optional[dt.date] = None) -> Dict[str, Any]:
    """Populate `data_dir` with deterministic synthetic workbench data."""
    anchor = today or workbench_now().date()
    for rel in ("config", "00_profile", "01_state", "02_inbox/wechat",
                "02_inbox/manual_uploads", "03_daily_briefs", "04_handoff",
                "05_dispatch_logs", "runtime", "backups/db", "skills", "assistant_configs"):
        (data_dir / rel).mkdir(parents=True, exist_ok=True)
    _seed_configs(data_dir, anchor)
    attachment = _seed_wechat_and_attachments(data_dir, anchor)
    summary = _seed_store(data_dir, anchor, attachment)
    _seed_inbox_settings_extras(data_dir, anchor)
    _seed_wechat_archives(data_dir, anchor)
    atomic_write_json(data_dir / FIXTURE_MARKER, {
        "fixture": True,
        "today": anchor.isoformat(),
        "summary": summary,
    })
    return summary


def snapshot_fixture_summary(data_dir: Path) -> Dict[str, Any]:
    """Read back a deterministic summary of a seeded fixture directory."""
    forget_default_store()
    store = Store(data_dir)
    try:
        return {
            "cards": len(store.list_cards()),
            "card_names": sorted(c["name"] for c in store.list_cards()),
            "categories": len(store.list_categories()),
            "schedules": len(store.list_calendar_entries()),
            "candidates": len(store.list_candidates()),
            "verifications": len(store.list_verifications()),
            "proposals": len(store.list_proposals()),
            "runs": len(store.list_runs()),
        }
    finally:
        store.close()
        forget_default_store()


# ---------------------------------------------------------------------------
# 收件箱 / 设置页巡检（#131）补充的合成数据：只写文件，不动 Store，计数不变。
# ---------------------------------------------------------------------------

def _epoch(day: dt.date, hour: int, minute: int = 0, second: int = 0) -> float:
    return dt.datetime(day.year, day.month, day.day, hour, minute, second).timestamp()


def _fixture_run_record(run_id: str, started: float, elapsed: float, state: str, stages: list,
                        *, outcomes: Optional[Dict[str, Any]] = None, error_detail: str = "") -> Dict[str, Any]:
    rows = []
    cursor = started
    for name, result, progress, extra in stages:
        rows.append({"stage": name, "state": result, "started_at": cursor, "progress": progress, **extra})
        cursor += max(1.0, elapsed / max(1, len(stages)))
    record: Dict[str, Any] = {
        "run_id": run_id, "trigger": "manual", "state": state, "pid": 0, "process_start": None,
        "started_at": started, "last_progress_at": started + elapsed, "finished_at": started + elapsed,
        "stages": rows, "artifact_paths": [], "events": [
            {"run_id": run_id, "kind": "collection_started", "at": dt.datetime.fromtimestamp(
                started, dt.timezone.utc).isoformat(timespec="milliseconds"), "trigger": "manual"},
        ],
    }
    if outcomes:
        record["outcomes"] = outcomes
    if error_detail:
        record["error_code"] = "history_failed"
        record["error_detail"] = error_detail
    return record


def _seed_inbox_settings_extras(data_dir: Path, today: dt.date) -> None:
    day = today.isoformat()
    wechat_dir = data_dir / "02_inbox" / "wechat"
    protected = wechat_dir / "_archive_only"
    protected.mkdir(parents=True, exist_ok=True)

    # 1. 新会话：两个待确认，一个已确认「采集并分析」并带着等待补分析的已保存消息。
    atomic_write_json(protected / "pending_sessions.json", {
        "wxid_d": {"username": "wxid_d", "chat": "合成读书交流群", "is_group": True},
        "wxid_e": {"username": "wxid_e", "chat": "合成同学私聊", "is_group": False},
        "wxid_c": {"username": "wxid_c", "chat": "合成运营周报群", "is_group": True},
    })
    cfg_path = data_dir / "config" / "wechat.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["session_rules"] = {**cfg.get("session_rules", {}), "wxid_c": "collect"}
    atomic_write_json(cfg_path, cfg)
    atomic_write_json(protected / f"{day}_0900_isolated_wxid_c.json", {
        "window": {"start": f"{day} 08:00:00", "end": f"{day} 09:00:00"},
        "result": {"chat": "wxid_c", "ok": True, "messages": [
            f"[{day} 08:20] 王宁：本周运营周报请在周五前补充数据来源。",
            f"[{day} 08:41] 周明：合成数据示例：下周起周报改为每周一早上发送。",
            f"[{day} 08:55] 陈安：收到，我来整理模板。",
        ]},
    })
    atomic_write_json(protected / "backfill_state.json", {
        "requested": {"wxid_c": f"{day} 09:05:00"},
        "marks": {},
        "last": {"ok": False, "error": "模型暂时不可用（合成示例）", "at": f"{day} 09:10:00"},
    })

    # 2. 采集轮次：一次成功、一次失败；水位线指向最新一轮，使「撤销」可见。
    ok_id, bad_id = "a1" * 16, "b2" * 16
    ok_stages = [
        ("prepare", "success", None, {}),
        ("discover", "success", {"unit": "sessions", "completed": 3, "total": 3, "failed": 0}, {}),
        ("history", "success", {"unit": "sessions", "completed": 3, "total": 3, "failed": 0}, {}),
        ("archive", "success", None, {}),
        ("attachments", "skipped", None, {"skip_reason": "附件采集未开启"}),
        ("isolated", "success", None, {}),
        ("binding", "skipped", None, {"skip_reason": "没有附件需要绑定"}),
        ("watermark", "success", None, {}),
        ("analysis", "success", {"unit": "batches", "completed": 1, "total": 1, "failed": 0}, {}),
        ("brief", "success", None, {}),
    ]
    bad_stages = [
        ("prepare", "success", None, {}),
        ("discover", "success", {"unit": "sessions", "completed": 3, "total": 3, "failed": 0}, {}),
        ("history", "failed", {"unit": "sessions", "completed": 1, "total": 3, "failed": 1},
         {"error_code": "history_failed", "error_detail": "读取「合成项目协作群」历史消息超时（合成示例）"}),
    ]
    run_dir = data_dir / "runtime" / "wechat-collect"
    run_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(run_dir / f"{ok_id}.json", _fixture_run_record(
        ok_id, _epoch(today, 9, 30), 42, "success", ok_stages,
        outcomes={"messages": 3, "watermark_before": f"{day} 08:00:00", "watermark_after": f"{day} 09:30:00"}))
    atomic_write_json(run_dir / f"{bad_id}.json", _fixture_run_record(
        bad_id, _epoch(today, 7, 30), 18, "failed", bad_stages,
        error_detail="读取「合成项目协作群」历史消息超时（合成示例）"))
    atomic_write_json(wechat_dir / "_watermark.json", {
        "last_end_time": f"{day} 09:30:00", "previous_end_time": f"{day} 08:00:00", "run_id": ok_id,
    })

    # 3. 旧记忆（派单偏好页顶部只读折叠区）。
    atomic_write_text(data_dir / "config" / "memory.md",
                      "# 旧记忆（合成示例）\n\n- 代码类任务先给变更摘要再贴测试结果。\n- 周报统一周五下午发送。\n")


def _seed_wechat_archives(data_dir: Path, today: dt.date) -> None:
    """近期归档：今天一份未分析，昨天一份已分析（含候选），带窗口与会话分布。"""
    day = today.isoformat()
    prev = (today - dt.timedelta(days=1)).isoformat()
    wechat_dir = data_dir / "02_inbox" / "wechat"

    def write(stamp: str, date: str, start: str, end: str, chats: list, body: str) -> Path:
        total = sum(count for _, count in chats)
        md = wechat_dir / f"{date}_{stamp}_wechat_raw.md"
        atomic_write_text(
            md,
            f"# 微信消息归档（合成示例 {date}）\n\n"
            f"- **实际窗口**：`{date} {start}` ~ `{date} {end}`（跨度 1.5 小时）\n"
            f"- **消息总数**：{total} 条\n- **补扫触发**：否\n\n{body}",
        )
        atomic_write_json(md.with_suffix(".json"), {
            "window": {"actual_start": f"{date} {start}", "end": f"{date} {end}", "window_hours": 1.5,
                       "nominal_start": f"{date} {start}"},
            "tiers": {"collect": [{"chat": name, "count": count} for name, count in chats]},
        })
        return md

    write("0930", day, "08:00:00", "09:30:00", [("合成项目协作群", 2), ("合成资料备份群", 1)],
          "## 合成项目协作群 (wxid_a)\n- [09:12] 周明：请明天下午前把季度路线图评审材料发到群里。\n"
          "- [09:15] 林知行：收到，今天下午整理完。\n\n## 合成资料备份群 (wxid_b)\n- [09:20] 陈安：已上传本周参考文档归档。\n")
    old = write("1800", prev, "16:30:00", "18:00:00", [("合成项目协作群", 3)],
                "## 合成项目协作群 (wxid_a)\n- [16:40] 周明：周五前补齐接口契约测试用例。\n"
                "- [17:05] 王宁：测试夹具说明我来补。\n- [17:50] 林知行：好的。\n")
    atomic_write_json(old.with_name(old.stem + "_proposals.json"), {
        "ok": True, "status": "done", "model_used": "合成假模型", "generated_at": f"{prev} 18:05:00",
        "batches": {"total": 1, "succeeded": 1}, "input_chars": 4000, "analyzed_chars": 220, "archive_chars": 220,
        "truncated": False, "excluded_sessions": [], "unresolved_off_model_rules": 0,
        "proposals": [{"summary": "补齐接口契约测试用例", "kind": "task", "mode": "create", "category": "",
                       "due_at": day, "start_at": "", "goal": "周五前完成"}],
    })
