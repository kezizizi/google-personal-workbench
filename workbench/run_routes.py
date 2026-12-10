"""内置执行器的 HTTP 接口（WorkbenchHandler 的 mixin，ADR 0022）。

GET  /api/runs?card_id=|id=         {"runs": [运行]}（按最近更新排序，可按卡片筛），或带 id 时 {"run": 运行}
GET  /api/runs/events?run_id=&after=  {"events": [{"seq", "at", "kind", ...}]}，seq 之后的助手事件
POST /api/runs                      {"action": "start"|"interrupt"|"message"|"resume", ...}
    start      {"agent", "card_id", "workspace_dir", "prompt", "step_ids", "plan_mode", "model", "effort",
               "agents"?, "lead_agent"?, "isolate"?}；prompt 是已渲染好的派单提示词。多助手派单带 agents（至少两位）
               并必须带 lead_agent，启动的是主导助手，其余助手由主导经 start_assignment 工具启动（分工是同一派单里的另一次运行，
               带 role/dispatch_id/parent_run_id/instruction）
               同目录排队（#56）：执行目录被别的派单占用时返回的运行 state 为 queued，带 queue_position（1 = 下一个开始）与
               queue_holder（占用目录的派单编号），占用方结束后自动开始；isolate 为 true 时在 git worktree 隔离工作区运行
               （运行的 workspace_dir 是隔离目录，origin_dir 是原目录，isolated 为 true），默认原目录
    interrupt  {"run_id"}：运行中则中断；排队中则取消排队
    message    {"run_id", "text"}：追加一句话（运行中排队或直送，已结束则恢复）
    resume     {"run_id", "text"?}：恢复被中断或已结束的运行（用助手原生会话接着跑；目录被占用时同样排队）。
               工作台重启时仍在运行的会话被标为已中断（restart_interrupted 为 true），可一键恢复

实时事件走 /ws/events：agent_event（一条助手事件）、run_state（运行状态）、run_notice（结束或提问，供浏览器通知）。
"""

from __future__ import annotations

import threading
import urllib.parse
from typing import Any, Dict

from builtin_runner import BuiltinRunner, RunError
from config import DATA_DIR, LOGGER, PORT
from store import StoreError
from store_routes import store_runtime

RUNNER_LOCK = threading.Lock()


def builtin_runner(http_server) -> BuiltinRunner:
    with RUNNER_LOCK:
        runner = getattr(http_server, "builtin_runner", None)
        if runner is None:
            closing = getattr(http_server, "dispatch_closing", None)
            if closing is not None and closing.is_set():
                raise RunError("工作台正在关闭")
            runner = http_server.builtin_runner = BuiltinRunner(store_runtime(http_server), DATA_DIR, port=PORT)
        return runner


def _text(body: Dict[str, Any], key: str) -> str:
    value = body.get(key, "")
    if not isinstance(value, str) or "\x00" in value:
        raise RunError(f"{key} 必须是文字")
    return value


class RunRoutes:
    def handle_runs(self, parsed: urllib.parse.ParseResult, body: Dict[str, Any] | None = None) -> None:
        try:
            runner = builtin_runner(self.server)
            if body is None:
                payload = self._runs_read(runner, parsed)
            else:
                payload = self._runs_write(runner, body)
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        except RunError as exc:
            self.send_json(400, {"error": str(exc), "code": "run_error"})
            return
        self.send_json(200, payload)

    @staticmethod
    def _runs_read(runner: BuiltinRunner, parsed: urllib.parse.ParseResult) -> Dict[str, Any]:
        query = urllib.parse.parse_qs(parsed.query)

        def one(key: str) -> str:
            return (query.get(key, [""])[0] or "").strip()

        if parsed.path == "/api/runs/events":
            try:
                after = max(0, int(one("after") or 0))
            except ValueError:
                raise RunError("after 必须是整数") from None
            return {"events": runner.events(one("run_id"), after)}
        if one("id"):
            return {"run": runner.get(one("id"))}
        return {"runs": runner.list(one("card_id") or None)}

    @staticmethod
    def _runs_write(runner: BuiltinRunner, body: Dict[str, Any]) -> Dict[str, Any]:
        action = _text(body, "action") or "start"
        if action == "start":
            steps = body.get("step_ids") or []
            if not isinstance(steps, list) or not all(isinstance(item, str) for item in steps):
                raise RunError("step_ids 必须是文字列表")
            team = body.get("agents") or []
            if not isinstance(team, list) or not all(isinstance(item, str) for item in team):
                raise RunError("agents 必须是文字列表")
            generated = body.get("generated_prompt", "")
            recommended, used = body.get("recommended_agents") or [], body.get("preference_ids") or []
            if not isinstance(generated, str) or any(not isinstance(value, list) or not all(isinstance(item, str) for item in value)
                                                     for value in (recommended, used)):
                raise RunError("generated_prompt 必须是文字，recommended_agents 与 preference_ids 必须是文字列表")
            run = runner.start(
                _text(body, "agent"), _text(body, "card_id"), _text(body, "workspace_dir"), _text(body, "prompt"),
                step_ids=steps, plan_mode=body.get("plan_mode") is True, model=_text(body, "model"),
                effort=_text(body, "effort"), team=team, lead_agent=_text(body, "lead_agent"),
                isolate=body.get("isolate") is True,
                record={"generated_prompt": generated, "recommended_agents": recommended, "preference_ids": used})
            try:
                runner.store.bump_preference_use(used)
            except Exception:  # 计数失败不能让已经启动的派单显示为失败
                LOGGER.exception("Cannot count dispatch preference use")
            return {"run": run}
        run_id = _text(body, "run_id")
        if action == "interrupt":
            return {"run": runner.interrupt(run_id)}
        if action == "message":
            return {"run": runner.send(run_id, _text(body, "text"))}
        if action == "resume":
            return {"run": runner.resume(run_id, _text(body, "text"))}
        raise RunError("不支持的操作")
