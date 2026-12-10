"""内置助手对话、用户记忆与每日简报刷新的 HTTP 处理。"""

from __future__ import annotations

from typing import Any, Dict

from config import CHAT_HISTORY_JSON, MEMORY_MD
from storage import atomic_write_json, atomic_write_text
from assistant_chat import (
    _CHAT_HISTORY_LIMIT,
    _CHAT_LOCK,
    _MEMORY_LIMIT,
    _MEMORY_LOCK,
    _assistant_state,
    _chat_history,
    _read_memory_file,
    _run_chat_turn,
    clean_context,
)
from daily_brief import generate_daily_brief
from run_routes import builtin_runner


class AssistantRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_chat_history(self) -> None:
        self.send_json(200, {"ok": True, "messages": _chat_history(), **_assistant_state()})

    def handle_memory_get(self) -> None:
        from onboarding import settings
        self.send_json(200, {
            "ok": True,
            "content": _read_memory_file(MEMORY_MD),
            "dismissed": bool(settings().get("legacy_memory_dismissed")),
        })

    def handle_llm_chat(self, body: Dict[str, Any]) -> None:
        question_raw = body.get("message")
        question = question_raw.strip() if isinstance(question_raw, str) else ""
        if not question or len(question) > 4000:
            self.send_json(400, {"error": "message is required"})
            return

        # 只在校内读历史与最终写回时持锁；网络调用不跨锁，避免 /api/llm/chat/clear
        # 等请求被一轮慢模型调用长期阻塞。
        with _CHAT_LOCK:
            history = _chat_history()
        ok, reply, model, mode, reason, proposals = _run_chat_turn(
            history, question, clean_context(body.get("context")), lambda: builtin_runner(self.server))
        status = _assistant_state()
        if ok:
            with _CHAT_LOCK:
                # 写回前重读，尽量保留并发对话已落盘的轮次。
                current = _chat_history()
                current.extend([
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": str(reply)},
                ])
                atomic_write_json(CHAT_HISTORY_JSON, {"messages": current[-_CHAT_HISTORY_LIMIT:]})
        self.send_json(200, {
            "ok": ok, "mode": mode, "reply": str(reply),
            "error": "" if ok else str(reply), "model_used": model, "proposals": proposals, **status,
            **({"fallback_reason": reason} if reason else {}),
        })

    def handle_chat_clear(self, body: Dict[str, Any]) -> None:
        from model_sources import clear_conversation
        clear_conversation()
        with _CHAT_LOCK:
            atomic_write_json(CHAT_HISTORY_JSON, {"messages": []})
        self.send_json(200, {"ok": True, "messages": []})

    def handle_memory_save(self, body: Dict[str, Any]) -> None:
        content = body.get("content")
        if not isinstance(content, str) or len(content) > _MEMORY_LIMIT:
            self.send_json(400, {"error": "记忆内容不能超过 16000 个字符"})
            return
        with _MEMORY_LOCK:
            atomic_write_text(MEMORY_MD, content)
        self.send_json(200, {"ok": True, "content": content})

    def handle_brief_refresh(self, body: Dict[str, Any]) -> None:
        self.send_json(200, generate_daily_brief("manual"))
