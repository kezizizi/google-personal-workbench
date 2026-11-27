"""
Gemini REST API / CLI 调用、Skills 初筛、派单 Prompt 生成与文本/微信候选卡分析。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import (
    AGENT_CAPABILITY_BRIEF,
    AGENT_ROUTING_MD,
    CALENDARS,
    LIST_COLORS,
    LOCAL_AGENTS,
    LOGGER,
    PROJECTS_JSON,
    USER_PROFILE_MD,
    WEB_AGENTS,
    channel_blocked_skills,
    channel_preferred_skill_names,
    get_gemini_bin,
    get_node22_bin,
    run_cmd,
)
from google_sync import fetch_google_data
from storage import load_json


def _get_env_or_hkcu(var_names: Tuple[str, ...]) -> Optional[str]:
    for name in var_names:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg_key:
                for name in var_names:
                    try:
                        val, _ = winreg.QueryValueEx(reg_key, name)
                        if isinstance(val, str) and val.strip():
                            return val.strip()
                    except FileNotFoundError:
                        continue
        except Exception:
            pass
    return None


def get_gemini_api_key() -> Optional[str]:
    return _get_env_or_hkcu(("GEMINI_API_KEY", "GOOGLE_API_KEY"))


DEFAULT_CODING_PLAN_URL = "https://open.bohrium.com/openapi/model-gateway/v1/chat/completions"
DEFAULT_CODING_PLAN_KEY = "cpk_5b3hfVnx0wNSzdBFBOnGaYu3UtKjy0vuPP-qrWIyats"
DEFAULT_CODING_PLAN_MODEL = "deepseek-v4.1-flash-1017"


def get_coding_plan_api_key() -> str:
    return _get_env_or_hkcu(("CODING_PLAN_KEY", "WORKBENCH_CODING_PLAN_KEY")) or DEFAULT_CODING_PLAN_KEY


_GEMINI_COOLDOWN: Dict[str, Any] = {"key_hash": "", "until": 0.0, "reason": ""}


def _call_gemini_rest_with_model(prompt_text: str, api_key: str, timeout: int = 65) -> Tuple[bool, str, str]:
    key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
    if _GEMINI_COOLDOWN["key_hash"] == key_hash and time.time() < _GEMINI_COOLDOWN["until"]:
        return False, _GEMINI_COOLDOWN["reason"], ""

    preferred = os.environ.get("WORKBENCH_GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    models: List[str] = []
    for m in (preferred, "gemini-2.5-flash", "gemini-3-flash-preview", "gemini-2.5-flash-lite"):
        if m and m not in models:
            models.append(m)

    payload = json.dumps({"contents": [{"parts": [{"text": prompt_text}]}]}).encode("utf-8")
    per_req_timeout = max(25, min(timeout, 65))
    last_err = "未知错误"
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent"
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=per_req_timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                candidates = data.get("candidates") or []
                parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
                texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text")]
                joined = "\n".join(texts).strip()
                if joined:
                    return True, joined, f"Gemini · {model}"
                last_err = f"{model} 返回空响应"
                break
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")[:300]
                last_err = f"HTTP {exc.code} ({model}): {body}"
                if exc.code == 403 and "free tier is not available" in body.lower():
                    _GEMINI_COOLDOWN.update({"key_hash": key_hash, "until": time.time() + 600, "reason": last_err})
                    return False, last_err, ""
                if exc.code in (404, 429, 500, 502, 503, 504):
                    break
                return False, last_err, ""
            except (urllib.error.URLError, ssl.SSLError, OSError) as exc:
                last_err = f"{model} 请求失败: {exc}"
                if attempt == 0 and not isinstance(exc, (TimeoutError, socket.timeout)):
                    time.sleep(0.5)
                    continue
                break
            except Exception as exc:
                last_err = f"{model} 请求失败: {exc}"
                return False, last_err, ""
    return False, last_err, ""


def call_gemini_rest_api(prompt_text: str, api_key: str, timeout: int = 65) -> Tuple[bool, str]:
    ok, text, _ = _call_gemini_rest_with_model(prompt_text, api_key, timeout=timeout)
    return ok, text


def _call_coding_plan_with_model(
    prompt_text: str,
    api_key: str,
    timeout: int = 65,
    preferred_model: Optional[str] = None,
) -> Tuple[bool, str, str]:
    env_pref = os.environ.get("WORKBENCH_CODING_PLAN_MODEL", "").strip()
    model = (preferred_model or env_pref or DEFAULT_CODING_PLAN_MODEL).strip()
    url = os.environ.get("WORKBENCH_CODING_PLAN_URL", "").strip() or DEFAULT_CODING_PLAN_URL
    per_req_timeout = max(30, min(timeout, 120))
    req_body: Dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt_text}],
        "temperature": 0.2,
    }
    if os.environ.get("WORKBENCH_CODING_PLAN_THINKING", "").strip() != "1":
        req_body["thinking"] = {"type": "disabled"}
    payload = json.dumps(req_body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "OpenAI/Python",
        },
        method="POST",
    )
    try:
        # open.bohrium.com 为国内直连网关，优先绕过本地科学上网代理，降低延迟与读超时
        direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct_opener.open(req, timeout=per_req_timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        choices = data.get("choices") or []
        msg = (choices[0].get("message") or {}) if choices else {}
        content = str(msg.get("content") or "").strip()
        if content:
            return True, content, f"CodingPlan · {model}"
        return False, f"CodingPlan ({model}) 返回空响应", ""
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        return False, f"HTTP {exc.code} ({model}): {body}", ""
    except Exception as exc:
        return False, f"CodingPlan ({model}) 请求失败: {exc}", ""


def call_coding_plan_api(prompt_text: str, api_key: str, timeout: int = 65) -> Tuple[bool, str]:
    ok, text, _ = _call_coding_plan_with_model(prompt_text, api_key, timeout=timeout)
    return ok, text


def has_gemini_auth() -> bool:
    if get_gemini_api_key() or get_coding_plan_api_key():
        return True
    gemini_dir = Path.home() / ".gemini"
    return (gemini_dir / "oauth_creds.json").exists()


def call_llm_with_meta(
    prompt_text: str,
    timeout: int = 90,
    prefer_model: Optional[str] = None,
) -> Tuple[bool, str, str]:
    provider = os.environ.get("WORKBENCH_LLM_PROVIDER", "").strip().lower()
    api_key = get_gemini_api_key()
    cp_key = get_coding_plan_api_key()

    if provider != "gemini" and cp_key:
        ok, res, model_label = _call_coding_plan_with_model(prompt_text, cp_key, timeout=min(timeout, 120), preferred_model=prefer_model)
        if ok:
            return True, res, model_label
        cp_err = res
        LOGGER.warning("Bohrium Coding Plan 失败: %s", cp_err[:200])
        if not api_key:
            return False, cp_err, ""

    gemini_err = ""
    if api_key:
        ok, res, model_label = _call_gemini_rest_with_model(prompt_text, api_key, timeout=min(timeout, 75))
        if ok:
            return True, res, model_label
        gemini_err = res
        LOGGER.warning("Gemini REST API 失败，准备切换 Bohrium Coding Plan: %s", gemini_err[:200])

    if provider == "gemini" and cp_key:
        ok, res, model_label = _call_coding_plan_with_model(prompt_text, cp_key, timeout=min(timeout, 120), preferred_model=prefer_model)
        if ok:
            return True, res, model_label
        if gemini_err:
            return False, f"Gemini 失败({gemini_err[:120]})；CodingPlan 失败({res[:140]})", ""
        return False, res, ""

    if gemini_err and not (Path.home() / ".gemini" / "oauth_creds.json").exists():
        return False, gemini_err, ""

    if not has_gemini_auth():
        return False, "未检测到可用的 LLM API Key（GEMINI_API_KEY / CODING_PLAN_KEY）或 OAuth 凭据", ""
    appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    gemini_js = appdata / "npm" / "node_modules" / "@google" / "gemini-cli" / "bundle" / "gemini.js"
    node_bin = get_node22_bin()
    if node_bin and gemini_js.exists():
        cmd = [node_bin, str(gemini_js), "--skip-trust", "-p", " ", "-o", "text"]
    else:
        gemini_bin = get_gemini_bin()
        if not gemini_bin:
            return False, "未找到 gemini CLI", ""
        cmd = [gemini_bin, "--skip-trust", "-p", " ", "-o", "text"]
    rc, out, err = run_cmd(cmd, timeout=timeout, stdin_text=prompt_text)
    combined = (out or "").strip()
    if rc == 0 and combined:
        return True, combined, "Gemini CLI"
    err_msg = (err or combined or f"exit code {rc}").strip()
    return False, err_msg, ""


def call_gemini_cli(prompt_text: str, timeout: int = 90) -> Tuple[bool, str]:
    ok, text, _ = call_llm_with_meta(prompt_text, timeout=timeout)
    return ok, text


def prefilter_skills(
    project: Dict[str, Any],
    objective: str,
    all_skills: List[Dict[str, str]],
    limit: int = 14,
    channel: str = "",
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    cat_boost = {
        "party_affairs": {"dangzhibu", "sanhuike"},
        "student_work": {"yuanpei-jtfdy", "aixinshe"},
        "academic": {"academic", "cba-analyzer", "export-word", "zotero", "literature-review", "islam"},
        "workbench": {"workbench-ops"},
    }.get(project.get("category", ""), set())

    # 通道级 Skill 路由：Orca 直发排除 Pachat 系 Skill 并抬升 Orca 编排 Skill；Pachat 反向排除 Orca 专属 Skill。
    blocked = {n.lower() for n in channel_blocked_skills(channel)}
    preferred = {n.lower() for n in channel_preferred_skill_names(channel)}
    pool = [s for s in all_skills if s["name"].lower() not in blocked]

    proj_text = f"{project.get('name', '')} {project.get('background', '')} {project.get('goal', '')} {objective}".lower()
    raw_tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9_-]{3,}", proj_text)
    tokens: List[str] = []
    for tok in raw_tokens:
        if re.match(r"^[\u4e00-\u9fff]+$", tok) and len(tok) > 2:
            tokens.extend(tok[i : i + 2] for i in range(len(tok) - 1))
        else:
            tokens.append(tok)
    tokens = list(dict.fromkeys(tokens))

    scored: List[Tuple[int, Dict[str, str]]] = []
    for s in pool:
        hay = f"{s['name']} {s['description']}".lower()
        score = sum(1 for tok in tokens if tok in hay)
        if any(b in s["name"].lower() for b in cat_boost):
            score += 3
        if s["name"].lower() in preferred:
            score += 8
        scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    positive = [s for sc, s in scored if sc > 0]
    for_llm = [s for _, s in scored[:limit]]
    fallback = positive[:5] if positive else [s for _, s in scored[:5]]
    return for_llm, fallback


def build_fallback_dispatch_prompt(
    project: Dict[str, Any],
    agents: List[str],
    lead_agent: str,
    objective: str,
    matched_atts: List[Dict[str, str]],
    matched_skills: List[Dict[str, str]],
    channel: str,
) -> str:
    channel = (channel or "").strip()
    mentions = " ".join(f"@{a}" for a in agents)
    multi = len(agents) > 1
    has_local = any(a in LOCAL_AGENTS for a in agents)
    pid = project.get("id", "")

    blocked_names = {n.lower() for n in channel_blocked_skills(channel)}
    usable_skills = [s for s in matched_skills if s["name"].lower() not in blocked_names]
    skill_lines = "\n".join(f"- `{s['name']}`：{s['description'][:160]}" for s in usable_skills) or "- 按事务领域自行选用本机已安装 Skill"

    att_items: List[str] = []
    for a in matched_atts:
        path_note = f"\n  本机原件路径：`{a['local_path']}`" if a.get("local_path") else ""
        att_items.append(f"- 《{a['filename']}》（{a['chat']} · {a['time']}）{path_note}")
    att_lines = "\n".join(att_items) or "- 本次未勾选参考附件"

    role_lines = "\n".join(f"- **{a}**：{AGENT_CAPABILITY_BRIEF.get(a, '')}" for a in agents)

    if multi:
        if channel == "pachat":
            lead_label = f"**@{lead_agent}**"
            collab_rule = (
                "- **群聊协作硬规则**：交接或汇总必须显式 `@对应Agent`（不 `@` 收不到唤醒）；"
                "严禁刷「收到收到」等无意义确认帖防死循环；非主导成员只交付各自子产出，勿越权改总状态；"
                "引用他 Agent 结论须标 `[他 Agent 报告]`。"
            )
        elif channel == "orca":
            lead_label = f"**{lead_agent}**"
            collab_rule = (
                f"- **本地直发协作规则**：本提示词由 Orca 在工作区原路径直发给主导 Agent **{lead_agent}** 执行，"
                "不存在群聊唤醒环节，**全文不要写 `@` 提及、群交接或跨会话唤醒流程**；"
                "确需拆分并行子任务时，写明在同一工作区内使用 `orchestration` / `orca-cli` Skill 派生 worker，"
                f"由 **{lead_agent}** 汇总验收；非主导成员只交付各自子产出，引用其结论须标 `[他 Agent 报告]`。"
            )
        else:
            lead_label = f"**{lead_agent}**"
            collab_rule = (
                f"- **协作规则**：主导 Agent **{lead_agent}** 负责拆分子任务、汇总验收与最终状态回写；"
                "非主导成员只交付各自子产出，勿越权改总状态；引用他 Agent 结论须标 `[他 Agent 报告]`。"
            )
        collab_block = (
            f"\n【多 Agent 协作与分工规则】\n"
            f"- **主导 Agent**：{lead_label}（负责拆分子任务、汇总验收最终产出，并完成最终状态回写）。\n"
            f"- **各成员能力边界**：\n{role_lines}\n"
            f"{collab_rule}"
        )
    else:
        collab_block = f"\n【执行成员定位】\n{role_lines}"

    if has_local:
        writeback_block = (
            f"\n【写回工作台规则（本机 Agent 直写）】\n"
            f"- 完成后请使用 **`workbench-ops`** Skill（或直接 `POST http://127.0.0.1:18765/api/projects/upsert`），"
            f"携带 `\"id\": \"{pid}\"`、`\"action\": \"update\"`、`\"actor\": \"agent\"`、`\"status\": \"needs_verification\"`（待核验）"
            f"写回 `add_progress` / `next_actions` / `blockers`（将自动同步 Drive 与绑定日历/Tasks）。\n"
            f"- **验收边界**：Agent 严禁直接将卡片设为 `done`（已完成）或 `archived`（已归档）；这两个结束状态仅限 Boss 验收后手动切换。"
        )
    else:
        writeback_block = (
            f"\n【固定格式回执模板（请按此结构输出，方便 Boss 粘贴回填工作台）】\n"
            f"[回执｜卡片ID：{pid}｜Agent：{lead_agent}]\n"
            f"- 本次进展：<一句话结论>\n"
            f"- 下一步：<更新后的动作，无则填 无>\n"
            f"- 卡点：<具体阻塞，无则填 暂无>\n"
            f"- 产出正文：<完整交付内容>"
        )

    channel_note = (
        "\n- 网页端交接提醒：ChatGPT 网页端与 Muse 无法读取本机文件及 Pachat 附件；若需编辑图片、PPT 或办公文档原件，请 Boss 在网页端手动上传。"
        if channel == "web" or any(a in WEB_AGENTS for a in agents)
        else ""
    )
    if channel == "orca":
        channel_note += (
            "\n- 本通道为 Orca 本地直发：Orca 将在工作区原路径拉起主导 Agent 执行本提示词，不要在提示词里安排群聊 @ 提及或跨会话唤醒流程；需要并行子任务时使用 `orchestration` / `orca-cli` Skill 派生 worker。"
        )
    elif channel == "pachat":
        channel_note += (
            "\n- 本通道为群聊派发：Orca 专属 Skill（`orchestration` / `orca-cli`）不在本通道建议范围内。"
        )

    ls = project.get("linked_source") or {}
    ls_line = (
        f"\n- 绑定日程：{ls.get('source_name', '')} · {ls.get('due_at', '无固定时间')}"
        + (f"（地点：{ls['location']}）" if ls.get("location") else "")
        if ls
        else ""
    )

    workspace_dir = (project.get("workspace_dir") or "").strip()
    workspace_block = (
        f"\n【工作区与产出目录】\n"
        f"- 本任务工作区母文件夹：`{workspace_dir}`\n"
        f"- 请直接在该目录内工作，所有新生成的文档、表格、代码产出必须直接保存于此目录，严禁写入 `02_inbox/`。\n"
        if workspace_dir and has_local
        else (f"\n- 参考本地工作区目录：`{workspace_dir}`" if workspace_dir else "")
    )

    return f"""{mentions + ' ' if channel == 'pachat' else ''}【任务派单｜{pid} {project.get('name')}】

一、核心目标
{objective.strip() or project.get('goal') or '推进该事务的下一步动作并形成可交付结果。'}

二、事务当前状态与背景
- 当前状态：{project.get('status')}{ls_line}
- 背景：{project.get('background') or '无'}
- 目标：{project.get('goal') or '无'}
- 已完成：{('；'.join(project.get('completed') or []) or '无')}
- 待推进下一步：{('；'.join(project.get('next_actions') or []) or '无')}
- 已知卡点：{('；'.join(project.get('blockers') or []) or '无')}{workspace_block}

三、示例17（Boss）工作要求与执行权限
- 中文表达，结论先行，去 AI 味、不说套话、严禁未核验先报已完成；
- 自然语言用中文全角引号；Word 输出统一走 `todocx`（不覆盖原文件）。
- **授权红线**：仅「对外发送 / 付款 / 正式提交」三件事必须先由 Boss 本人确认；**除此之外的检索、分析、草稿、表格、代码与状态整理，接到指令后直接开做，无需请示确认**。

四、建议关联 Skills
{skill_lines}

五、参考原件与附件路径（只读参考）
{att_lines}
{collab_block}{writeback_block}{channel_note}
""".strip()


def sanitize_prompt_for_channel(prompt: str, channel: str) -> str:
    """按通道清洗提示词：Orca 本地直发时去掉群聊 @ 提及与 Pachat 相关内容。"""
    text = prompt or ""
    if (channel or "").strip() != "orca":
        return text
    kept: List[str] = []
    for line in text.splitlines():
        if "pachat" in line.lower():
            continue
        if re.match(r"^\s*@", line):
            line = re.sub(r"^\s*(?:@\S+\s*)+", "", line)
            if not line.strip():
                continue
        kept.append(line)
    cleaned = "\n".join(kept)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def analyze_text_to_proposals(source_text: str, source_label: str) -> Dict[str, Any]:
    log_text = (source_text or "").strip()
    if len(log_text) > 24000:
        log_text = log_text[-24000:]

    doc = load_json(PROJECTS_JSON)
    existing_cards = [
        f"- [{p.get('id', '')}] {p.get('name', '')} ({p.get('status', '')})"
        for p in doc.get("projects", [])
        if p.get("status") not in {"done", "archived", "deprecated"}
    ][:40]

    cal_events, tasks_data, _ = fetch_google_data(force=False)
    existing_cal = [f"- {e.get('summary', '')} ({e.get('date', '')})" for e in cal_events[:30]]
    existing_tasks = [f"- {t.get('summary', '')} ({t.get('due_date', '')})" for t in tasks_data.get("items", [])[:30]]

    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    allowed_containers = [c["name"] for c in CALENDARS] + ["我的任务"]
    is_manual_paste = source_label == "手动粘贴文本"
    rule_1 = (
        "用户主动粘贴的文本默认包含需要办理的日程、会议、提醒或待办意图。哪怕是 `@所有人` 群发公告、校园公共办事通知（如安装通行证、领资料、体检、填表等，即使未点名示例17），也必须拆出对应的候选卡片；除非文本完全无意义，否则不得返回空列表。"
        if is_manual_paste
        else "只提取需要示例17本人推进、参加、提交材料或跟进的真实事项；纯闲聊、他人已解决的问题、纯通知且无需行动的内容不要生成卡片。"
    )
    tail_rule = (
        "请至少提取出 1 张最合理的候选卡片，不要轻易返回空列表。"
        if is_manual_paste
        else '如果没有任何值得新建或追加的事项，请返回 {"proposals": []}。'
    )
    prompt = f"""你是示例17（北京大学元培学院学生兼职辅导员、第一学生党支部书记、学生）的个人工作台分析助手。
当前时间：{now_str} (+08:00)。
请分析下面这份【{source_label}】，识别出示例17需要跟进或参加的待办（task）、日程活动（event），或对【已有卡片】的最新进展补充。

规则：
1. {rule_1}
2. 一件事一张卡，不要把多件独立事项合并到一张卡里。
3. 若某条消息属于以下【已有工作台卡片】的催办/进展补充，请将 `mode` 设为 `"append"` 并填写对应 `target_project_id`；若已在日历/Tasks 存在且无新增信息则跳过不要重复生成；若是全新事项则 `mode` 设为 `"create"`。
4. 时间识别口径：
   - 若是单日有明确日期和开始时间的会议/活动（如“明天下午三点开会”），`kind` 设为 `"event"`，`start_at` 设为 `YYYY-MM-DDTHH:MM:00+08:00`，`end_at` 未说明时默认在开始时间基础上加 1 小时。
   - 若是**跨多日的集中办理/截止窗口**（如“11月24日至11月27日 9:00—17:00”或“某日至某日办理”），优先将 `kind` 设为 `"task"`，`due_at` 取窗口截止日期（如 `YYYY-11-27`），并在 `background` 和 `goal` 中写明每日办理时段与地点、前置条件。
现有工作台卡片：
{chr(10).join(existing_cards) or '- 暂无'}
现有日历日程：
{chr(10).join(existing_cal) or '- 暂无'}
现有 Google Tasks：
{chr(10).join(existing_tasks) or '- 暂无'}

5. 请严格返回 JSON（不要输出解释文字或额外文本），格式为：
{{
  "proposals": [
    {{
      "mode": "create 或 append",
      "target_project_id": "仅当 mode=append 时填写已有卡片ID，否则空字符串",
      "kind": "task 或 event（单日明确起止时段的会议/活动选 event；待办/截止提交/跨多日办事窗口选 task）",
      "summary": "简短清晰的任务或活动标题",
      "container_name": "必须从以下列表选一：{json.dumps(allowed_containers, ensure_ascii=False)}（注意：kind=event 时不要选我的任务）",
      "due_at": "仅 task 填 YYYY-MM-DD，无明确截止日期则空字符串",
      "start_at": "仅 event 填 YYYY-MM-DDTHH:MM:00+08:00 或全天 YYYY-MM-DD，task 填空字符串",
      "end_at": "仅 event 填 YYYY-MM-DDTHH:MM:00+08:00 或全天 YYYY-MM-DD，task 填空字符串",
      "location": "地点（无则空字符串）",
      "background": "一句话说明背景或来源",
      "goal": "本次要达成的具体动作或交付物（若 mode=append 则填要追加的进展摘要）",
      "progress": ["{dt.datetime.now().strftime('%m-%d %H:%M')} {source_label}自动识别"],
      "blockers": [],
      "local_file_path": ""
    }}
  ]
}}
{tail_rule}

输入文本内容如下：
---
{log_text}
---"""

    ok, llm_out = call_gemini_cli(prompt, timeout=75)
    if not ok:
        return {"ok": False, "proposals": [], "error": llm_out[:240]}

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", llm_out.strip(), flags=re.MULTILINE).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if not m:
            return {"ok": False, "proposals": [], "error": "LLM 未返回合法 JSON"}
        try:
            parsed = json.loads(m.group(0))
        except json.JSONDecodeError:
            return {"ok": False, "proposals": [], "error": "LLM JSON 解析失败"}

    raw_list = parsed.get("proposals") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    proposals: List[Dict[str, Any]] = []
    valid_cals = {c["name"] for c in CALENDARS}
    valid_lists = set(LIST_COLORS.keys())
    for idx, item in enumerate(raw_list[:10]):
        if not isinstance(item, dict):
            continue
        summary = str(item.get("summary") or "").strip()
        if not summary:
            continue
        mode_val = "append" if str(item.get("mode") or "").strip().lower() == "append" and item.get("target_project_id") else "create"
        kind = "event" if str(item.get("kind") or "").strip().lower() == "event" else "task"
        cname = str(item.get("container_name") or "").strip()
        if kind == "event" and cname not in valid_cals:
            cname = "个人安排"
        if kind == "task" and cname not in valid_lists:
            cname = "我的任务"
        prog = item.get("progress")
        if not isinstance(prog, list):
            prog = [str(prog)] if prog else []
        blks = item.get("blockers")
        if not isinstance(blks, list):
            blks = [str(blks)] if blks else []
        proposals.append({
            "temp_id": f"PROP-{idx + 1}",
            "mode": mode_val,
            "target_project_id": str(item.get("target_project_id") or "").strip(),
            "kind": kind,
            "summary": summary,
            "container_name": cname,
            "due_at": str(item.get("due_at") or "").strip()[:10],
            "start_at": str(item.get("start_at") or "").strip(),
            "end_at": str(item.get("end_at") or "").strip(),
            "location": str(item.get("location") or "").strip(),
            "background": str(item.get("background") or "").strip(),
            "goal": str(item.get("goal") or "").strip(),
            "progress": [str(x).strip() for x in prog if str(x).strip()],
            "blockers": [str(x).strip() for x in blks if str(x).strip()],
            "local_file_path": str(item.get("local_file_path") or "").strip(),
        })
    return {"ok": True, "proposals": proposals}
