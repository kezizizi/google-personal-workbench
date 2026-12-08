"""Apply onboarding choices and resolve assistant and model routing."""

from __future__ import annotations

import re
from zoneinfo import ZoneInfoNotFoundError
from agent_catalog import canonical_agent_name
from config import (
    GOOGLE_KERNEL_CONFIG,
    update_google_flags,
    effective_time_zone,
    named_time_zone,
)
from storage import atomic_write_json, load_json


def save_step(step, body):
    from onboarding import (
        AI,
        DEMO_WORKSPACE,
        GOOGLE_PREFERENCE_KEYS,
        LOCK,
        ROLES,
        TEST_MODE,
        ROUTING,
        _legacy_schedule_fields,
        _schedule_from_messages_body,
        attachment_limit,
        credential,
        custom_endpoint,
        discover_wechat,
        ensure_drive_layout,
        model_key_optional,
        probe_provider,
        save_credential,
        save_wechat_filters,
        settings,
        update_settings,
        valid_attachment_limit,
    )

    if step == "google-preferences":
        changes = {key: body[key] for key in GOOGLE_PREFERENCE_KEYS if key in body}
        for key in ("drive_upload_attachments", "skip_delete_remote_confirm", "drive_card_sync"):
            if key in changes and not isinstance(changes[key], bool):
                raise ValueError("请选择有效的 Google 同步选项。")
        if "drive_attachment_max_mb" in changes:
            value = changes["drive_attachment_max_mb"]
            if not valid_attachment_limit(value):
                raise ValueError("请输入有效的附件大小上限。")
            changes["drive_attachment_max_mb"] = attachment_limit(value)
        if "google_source_category_map" in changes:
            mapping = changes["google_source_category_map"]
            if not isinstance(mapping, dict) or not all(
                isinstance(key, str) and key.strip() and isinstance(value, str) and value.strip()
                for key, value in mapping.items()
            ):
                raise ValueError("请选择有效的 Google 来源分类。")
            changes["google_source_category_map"] = {key.strip(): value.strip() for key, value in mapping.items()}
        for key in ("google_enabled", "drive_enabled"):
            if key in changes and not isinstance(changes[key], bool):
                raise ValueError(f"{key} must be true or false")
        if "google_enabled" in changes or "drive_enabled" in changes:
            from google_oauth import LOCK as google_auth_lock
            with google_auth_lock:
                update_google_flags(enabled=changes.get("google_enabled"),
                                    drive_enabled=changes.get("drive_enabled"))
            changes["google_enabled"] = GOOGLE_KERNEL_CONFIG["enabled"]
            changes["drive_enabled"] = GOOGLE_KERNEL_CONFIG["drive"]["enabled"]
            if changes["drive_enabled"]:
                ensure_drive_layout()
        if changes:
            update_settings(**changes)
        return changes
    if step == "brief":
        mode = body.get("mode")
        time_value = str(body.get("time") or "").strip()
        if mode not in {"daily", "wechat", "off"}:
            raise ValueError("请选择简报生成方式。")
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time_value):
            raise ValueError("请设置有效的每日生成时间。")
        update_settings(brief_mode=mode, brief_time=time_value)
        return {"brief_mode": mode, "brief_time": time_value}
    if step == "messages":
        frequency = body.get("frequency")
        if "schedule_mode" not in body and frequency is not None and frequency not in {
            "manual", "two_hours", "morning_evening", "custom",
            "interval", "fixed_times",
        }:
            raise ValueError("请选择采集频率。")
        if "schedule_mode" not in body and frequency == "custom":
            custom_mode = str(body.get("custom_mode") or "hours")
            if custom_mode not in {"hours", "times"}:
                raise ValueError("请选择自定义采集方式。")
        schedule = _schedule_from_messages_body(body)
        custom_mode = "times" if schedule["schedule_mode"] == "fixed_times" else "hours"
        requested = body.get("wechat") is True
        wants_automation = body.get("automation") is True
        warning = ""
        cli = None
        has_filters = any(k in body for k in ("dynamic_groups", "dynamic_context",
                                              "exclude_group_keywords", "sessions", "dynamic_only",
                                              "scheduled_auto_bind", "schedule_mode",
                                              "interval_hours", "fixed_times", "drive_archive_enabled",
                                              "session_rules"))
        # 发行版必须探测外置采集工具；工具缺失时如实降级为手动，并给出明确提示，
        # 不能把用户勾选的自动化静默存成 false。
        cli = discover_wechat() if requested else None
        wechat_enabled = bool(cli)
        automation = bool(cli and wants_automation)
        # 即使工具尚未安装，也保留用户填写的过滤配置，安装后可直接生效。
        if "wechat" in body or has_filters:
            save_wechat_filters(body, cli_path=cli, schedule=schedule)
        if requested and not cli:
            warning = "未找到本机微信采集工具，已改为手动建卡；安装采集工具后可重新开启自动整理。"
        filter_updates = {}
        if "scheduled_auto_bind" in body:
            filter_updates["scheduled_auto_bind"] = body.get("scheduled_auto_bind") is True
        legacy_fields = _legacy_schedule_fields(schedule)
        update_settings(step=2, message_source="wechat" if wechat_enabled else "manual",
                        wechat=wechat_enabled, frequency=legacy_fields["frequency"],
                        custom_mode=custom_mode,
                        custom_hours=legacy_fields["custom_hours"],
                        custom_times=legacy_fields["custom_times"],
                        wechat_schedule_mode=schedule["schedule_mode"],
                        wechat_interval_hours=schedule["interval_hours"],
                        wechat_fixed_times=schedule["fixed_times"],
                        interval_hours=schedule["interval_hours"],
                        fixed_times=schedule["fixed_times"],
                        wechat_automation=automation, **filter_updates)
        result = {
            "wechat": wechat_enabled,
            "automation": automation,
            "fallback": bool(requested and not cli),
            **schedule,
        }
        if warning:
            result["warning"] = warning
        return result
    if step == "ai":
        selected = [name for name in AI if name in body.get("selected", [])]
        matrix = body.get("routing", {})
        roles = dict(ROLES)
        for kind, name in (body.get("roles") or {}).items():
            if isinstance(kind, str) and isinstance(name, str) and name.strip() and kind.startswith("custom_"):
                roles[kind] = name.strip()[:40]
        routing = {}
        for kind in roles:
            row = matrix.get(kind, {})
            agents = [agent for agent in row.get("agents", []) if agent in selected]
            if not agents and row.get("agent") in selected:
                agents = [row["agent"]]
            agents = list(dict.fromkeys(agents))[:6]
            model = str(row.get("model", "")).strip()[:100]
            routing[kind] = {"agent": agents[0] if agents else "手动选择",
                             "agents": agents, "model": model}
            if isinstance(row.get("instruction"), str):
                routing[kind]["instruction"] = row["instruction"].strip()[:1000]
        routing["_roles"] = {kind: name for kind, name in roles.items() if kind not in ROLES}
        routing["_disabled_tasks"] = [kind for kind in (body.get("disabled_tasks") or [])
                                      if isinstance(kind, str) and kind in ROLES]
        current = settings()
        builtin = body.get("builtin_provider", current.get("builtin_provider", ""))
        builtin = builtin if AI.get(builtin, ("", ""))[0] else ""
        model = str(body.get("builtin_model", current.get("builtin_model", ""))).strip()[:100]
        changes = {}
        if "provider" in body and AI.get(body["provider"], ("", ""))[0]:
            changes["provider"] = body["provider"]
        if "custom_api" in body:
            changes["custom_api"] = custom_endpoint(body["custom_api"])
        with LOCK:
            if body.get("preserve_routes") is True and ROUTING.exists():
                previous = load_json(ROUTING)
                for kind in roles.keys() - matrix.keys():
                    if kind in previous:
                        routing[kind] = previous[kind]
                if previous.get("_roles"):
                    routing["_roles"] = {**previous["_roles"], **routing["_roles"]}
                    for kind in previous["_roles"].keys() - matrix.keys():
                        if kind in previous:
                            routing[kind] = previous[kind]
                if "disabled_tasks" not in body:
                    routing["_disabled_tasks"] = previous.get("_disabled_tasks", [])
            atomic_write_json(ROUTING, routing)
            update_settings(step=3, tools=selected, builtin_provider=builtin, builtin_model=model, **changes)
        return {}
    if step == "credential":
        provider, secret = body.get("provider"), body.get("key", "")
        if provider not in AI or not AI[provider][0] or not isinstance(secret, str):
            raise ValueError("请选择可测试的 API 服务。")
        if len(secret) > 4096 or any(not 32 < ord(char) < 127 for char in secret):
            raise ValueError("密钥格式无效。")
        preferences = settings()
        configured = preferences.get("builtin_provider") or preferences.get("provider")
        endpoint = custom_endpoint(body.get("custom_api", preferences.get("custom_api") or ""
                                            if configured == provider else ""))
        connection = {}
        if "builtin_model" in body:
            model = str(body.get("builtin_model") or "").strip()
            if not model or len(model) > 120:
                raise ValueError("请输入模型名称。")
            connection.update(builtin_provider=provider, builtin_model=model, provider=provider, custom_api=endpoint)
        if TEST_MODE:
            if connection and not secret and body.get("remove") is not True:
                update_settings(**connection)
                return {"saved": True}
            raise ValueError("隔离预览禁用真实服务连接。")
        if body.get("remove") is True:
            save_credential(provider, "")
            return {"saved": False}
        value = secret or credential(provider)
        if not value and not model_key_optional(provider, endpoint):
            raise ValueError("请填写 API 密钥。")
        connected = probe_provider(provider, value, endpoint) if endpoint else probe_provider(provider, value)
        if not connected:
            raise ValueError("连接失败。请检查密钥、账号权限和网络。")
        if secret:
            save_credential(provider, secret)
        if connection:
            update_settings(**connection)
        return {"connected": True, "saved": bool(value or connection)}
    if step == "schedule":
        mode = body.get("mode")
        if mode not in {"local", "google"}:
            raise ValueError("Invalid schedule mode.")
        if mode == "google":
            from google_oauth import linked
            if not linked():
                raise ValueError("请先授权全部 Google 服务。")
        update_settings(step=4, schedule_mode=mode)
        return {}
    if step == "timezone":
        with LOCK:
            current = settings()
            changes = {}
            for key in ("time_zone", "browser_time_zone"):
                if key not in body:
                    continue
                name = body[key]
                if not isinstance(name, str) or not name or len(name) > 100:
                    raise ValueError("请选择有效时区。")
                if key != "time_zone" or name != "auto":
                    try:
                        named_time_zone(name)
                    except (ZoneInfoNotFoundError, KeyError, ValueError, OSError):
                        raise ValueError("请选择有效时区。") from None
                if current.get(key) != name:
                    changes[key] = name
            if changes:
                update_settings(**changes)
            zone = effective_time_zone({**current, **changes})
        return {"time_zone": getattr(zone, "key", None)}
    if step == "complete":
        update_settings(step=4, complete=True)
        return {}
    if step == "demo":
        DEMO_WORKSPACE.mkdir(parents=True, exist_ok=True)
        return {}
    raise ValueError("Unknown onboarding step.")


def dispatch_routing_preferences(agents, task_type="", scoped=False):
    from onboarding import ROLES, ROUTING

    if not ROUTING.exists():
        return []
    matrix = load_json(ROUTING)
    roles = {**ROLES, **(matrix.get("_roles") or {})}
    if task_type:
        kinds = [task_type] if scoped or task_type == "review" else [task_type, "review"]
    else:
        kinds = roles
    preferences = []
    for kind in kinds:
        if kind in (matrix.get("_disabled_tasks") or []):
            continue
        row = matrix.get(kind)
        if not isinstance(row, dict):
            continue
        configured = {canonical_agent_name(name) for name in (row.get("agents") or [row.get("agent")]) if name}
        selected = [name for name in agents if name in configured]
        if selected:
            preferences.append({"role": roles.get(kind, kind), "agents": selected,
                                "instruction": row.get("instruction") or ""})
    return preferences


def routing_all():
    """Render every configured role preference, used when no task type is chosen."""
    from onboarding import ROLES, ROUTING

    if not ROUTING.exists():
        return ""
    matrix = load_json(ROUTING)
    names = dict(ROLES)
    names.update({key: value for key, value in (matrix.get("_roles") or {}).items()
                  if isinstance(value, str) and value.strip()})
    disabled = {str(item) for item in (matrix.get("_disabled_tasks") or [])}
    lines = []
    for kind, label in names.items():
        if kind in disabled:
            continue
        row = matrix.get(kind, {})
        agents = [agent for agent in (row.get("agents") or []) if agent]
        if not agents and row.get("agent") and row.get("agent") != "手动选择":
            agents = [row["agent"]]
        model = row.get("model")
        instruction = row.get("instruction")
        if agents:
            lines.append(f"- {label}：{'、'.join(agents)}" + (f"；模型 {model}" if model else "")
                         + (f"；{instruction}" if instruction else ""))
        elif model:
            lines.append(f"- {label}：模型 {model}")
    return "\n".join(lines)


def routing_for(kind, scoped=False):
    from onboarding import ROLES, ROUTING

    if not ROUTING.exists():
        return ""
    matrix = load_json(ROUTING)
    names = dict(ROLES)
    names.update({key: value for key, value in (matrix.get("_roles") or {}).items()
                  if isinstance(value, str) and value.strip()})
    if kind not in names:
        return ""
    lines = []
    for role in (kind, "review") if kind != "review" and not scoped else (kind,):
        row = matrix.get(role, {})
        agents = [agent for agent in (row.get("agents") or []) if agent]
        if not agents and row.get("agent") and row.get("agent") != "手动选择":
            agents = [row["agent"]]
        if agents:
            model = row.get("model")
            lines.append(f"- {names[role]}：{'、'.join(agents)}" + (f"（{model}）" if model else ""))
    return "\n".join(lines)


def generate_for_provider(provider, model, prompt, timeout=55, **options):
    from onboarding import (
        CHAT_ENDPOINTS,
        TEST_MODE,
        credential,
        custom_endpoint,
        model_key_optional,
        provider_opener,
        settings,
    )

    from llm_service import _call_gemini_rest_with_model, call_claude, call_openai_compatible

    # 只有 OpenAI 兼容这一支认「不要推理」开关；别的分支不接受这个参数。
    no_reasoning = bool(options.pop("no_reasoning", False))
    if not model or (provider not in CHAT_ENDPOINTS and provider != "Gemini") or TEST_MODE:
        return False, "请在设置中配置可用的主力模型", ""
    preferences = settings()
    chosen = preferences.get("builtin_provider") or preferences.get("provider") or "OpenAI 兼容"
    custom = custom_endpoint(preferences.get("custom_api") or "") if chosen == provider else ""
    value = credential(provider)
    if not value and not model_key_optional(provider, custom):
        return False, "该服务尚未配置 API 密钥", ""
    if provider == "Gemini":
        endpoint = custom or "https://generativelanguage.googleapis.com/v1beta"
        return _call_gemini_rest_with_model(prompt, value, timeout, model_name=model,
                                           endpoint=endpoint, opener=provider_opener(
                                               endpoint, wait_for_model=timeout is None).open, **options)
    if provider == "Claude":
        endpoint = custom + "/messages" if custom else CHAT_ENDPOINTS[provider]
        return call_claude(prompt, endpoint, model, value, timeout, **options)
    endpoint = custom or CHAT_ENDPOINTS[provider].removesuffix("/chat/completions")
    if custom and provider == "Ollama" and not custom.endswith("/v1"):
        endpoint += "/v1"
    return call_openai_compatible(prompt, endpoint, model, value, timeout,
                                  no_reasoning=no_reasoning, **options)
