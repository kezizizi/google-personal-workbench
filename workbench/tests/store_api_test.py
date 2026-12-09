#!/usr/bin/env python3
"""Store（统一数据模块）HTTP 层验收：revision 冲突、卡片动态、实时推送。

在隔离测试实例上经真实 HTTP 调用 /api/store/*：
1. 卡片、步骤、步骤关系、分类、日程、候选卡的读、写、删除，每次写入 revision 递增；
2. 过期的 expected_revision 返回 409 并带当前记录，数据不被覆盖；缺少 revision 返回 400；
3. 每次写入产生一条卡片动态（谁、来源、改了什么），可按卡片查询；
4. 写入后 /api/events/stream（SSE）与 /ws/events（前端使用的 WebSocket）都收到 store_change；
5. 旧的 /api/projects/upsert 改写步骤图后，Store 写入的步骤 revision 不被抹掉。
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import socket
import struct
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_server import live_server  # noqa: E402

BASE = ""
CSRF = ""
PORT = 0


def request(method: str, path: str, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"X-CSRF-Token": CSRF}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))


def write(collection: str, **body):
    return request("POST", f"/api/store/{collection}", body)


def read(collection: str, query: str = ""):
    return request("GET", f"/api/store/{collection}{'?' + query if query else ''}")


class SseReader:
    """Collect `store_change` events from /api/events/stream on a background thread."""

    def __init__(self) -> None:
        self.events: queue.Queue = queue.Queue()
        self.connected = threading.Event()
        self.response = urllib.request.urlopen(f"{BASE}/api/events/stream", timeout=30)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        event_type = ""
        try:
            for raw in self.response:
                line = raw.decode("utf-8").rstrip("\n")
                if line.startswith(": connected"):
                    self.connected.set()
                elif line.startswith("event: "):
                    event_type = line[7:]
                elif line.startswith("data: ") and event_type == "store_change":
                    self.events.put(json.loads(line[6:]))
        except (OSError, ValueError):
            pass

    def next_change(self, entity: str, record_id: str, timeout: float = 10.0):
        while True:
            event = self.events.get(timeout=timeout)
            if event["entity"] == entity and event["id"] == record_id:
                return event

    def close(self) -> None:
        self.response.close()


def websocket_events():
    sock = socket.create_connection(("127.0.0.1", PORT), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((
        "GET /ws/events HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{PORT}\r\n"
        f"Origin: http://127.0.0.1:{PORT}\r\n"
        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    ).encode("ascii"))
    header = b""
    while b"\r\n\r\n" not in header:
        chunk = sock.recv(1)
        if not chunk:
            raise AssertionError("WebSocket closed during handshake")
        header += chunk
    assert header.startswith(b"HTTP/1.1 101"), header
    return sock


def read_exact(sock, size):
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise AssertionError("WebSocket closed")
        data += chunk
    return data


def next_ws_json(sock):
    while True:
        first, second = read_exact(sock, 2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", read_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", read_exact(sock, 8))[0]
        payload = read_exact(sock, length)
        if first & 0x0F == 0x1:
            return json.loads(payload.decode("utf-8"))


class StoreApiTests(unittest.TestCase):
    def test_legacy_list_edits_and_the_step_graph_share_one_store(self):
        status, response = request("POST", "/api/projects/upsert",
                                   {"action": "create", "name": "旧列表样例", "category": "work",
                                    "next_actions": ["提交审核"], "blockers": ["等待材料"]})
        self.assertEqual(status, 200, response)
        card_id = response["project"]["id"]
        status, response = read("cards", f"id={card_id}")
        self.assertEqual(status, 200, response)
        self.assertEqual(response["item"]["next_actions"], ["提交审核"])
        self.assertEqual(response["item"]["blockers"], ["等待材料"])
        status, response = read("steps", f"card_id={card_id}")
        self.assertEqual(status, 200, response)
        step, = response["items"]
        self.assertEqual((step["text"], step["owner"]), ("提交审核", "agent"))
        self.assertEqual(read("steps", f"card_id={card_id}")[1]["items"], [step])

        status, response = write("steps", op="update", card_id=card_id, id=step["id"],
                                 expected_revision=step["revision"], fields={"owner": "human", "blocker": "等待确认"})
        self.assertEqual(status, 200, response)
        self.assertEqual(read("cards", f"id={card_id}")[1]["item"]["blockers"], ["等待确认"])
        status, response = request("POST", "/api/projects/upsert",
                                   {"action": "update", "id": card_id,
                                    "next_actions": ["提交审核", "付款"], "blockers": ["等待"]})
        self.assertEqual(status, 200, response)
        self.assertEqual(response["project"]["blockers"], ["等待"])
        self.assertEqual(read("cards", f"id={card_id}")[1]["item"]["next_actions"], ["提交审核", "付款"])
        steps = read("steps", f"card_id={card_id}")[1]["items"]
        self.assertEqual([(row["text"], row["owner"]) for row in steps],
                         [("提交审核", "human"), ("付款", "agent")])
        status, response = request("POST", "/api/projects/upsert",
                                   {"action": "update", "id": card_id,
                                    "action_graph": {"nodes": [], "edges": []}, "allow_empty_graph": True})
        self.assertEqual(status, 200, response)
        self.assertEqual(read("steps", f"card_id={card_id}")[1]["items"], [])
        card = read("cards", f"id={card_id}")[1]["item"]
        self.assertEqual((card["next_actions"], card["blockers"]), ([], []))

    def assert_activity(self, entry, *, entity, record_id, action, card_id=None, actor_kind="user"):
        self.assertEqual(entry["entity"], entity)
        self.assertEqual(entry["entity_id"], record_id)
        self.assertEqual(entry["action"], action)
        self.assertEqual(entry["card_id"], card_id)
        self.assertEqual(entry["actor"]["kind"], actor_kind)
        self.assertTrue(entry["at"] and entry["id"])

    def assert_conflict(self, status, payload, current_revision):
        self.assertEqual(status, 409, payload)
        self.assertEqual(payload["code"], "revision_conflict")
        self.assertEqual(payload["current_revision"], current_revision)
        self.assertEqual(payload["current"]["revision"], current_revision)

    def create_card(self, name="Store 验收卡"):
        status, created = write("cards", op="create", fields={"name": name, "goal": "验证 Store"})
        self.assertEqual(status, 200, created)
        return created["item"]

    def test_card_conflict_and_activity(self):
        card = self.create_card()
        self.assertEqual(card["revision"], 1)
        self.assertEqual(card["goal"], "验证 Store")
        self.assertEqual(card["next_actions"], [])
        self.assertEqual(card["blockers"], [])
        self.assertNotIn("action_graph", card)

        assistant = {"kind": "assistant", "name": "Codex", "dispatch_id": "D-1", "source": "mcp"}
        status, updated = write("cards", op="update", id=card["id"], expected_revision=1,
                                fields={"background": "新背景", "progress": ["完成第一步"],
                                        "completion_criteria": "验收记录已归档"}, actor=assistant)
        self.assertEqual(status, 200, updated)
        self.assertEqual(updated["item"]["revision"], 2)
        entry = updated["activity"]
        self.assert_activity(entry, entity="card", record_id=card["id"], action="updated",
                             card_id=card["id"], actor_kind="assistant")
        self.assertEqual(entry["actor"]["name"], "Codex")
        self.assertEqual(entry["actor"]["dispatch_id"], "D-1")
        self.assertEqual(entry["actor"]["source"], "mcp")
        self.assertEqual(entry["changes"]["background"], {"before": "", "after": "新背景"})
        self.assertEqual(entry["changes"]["progress"], {"before": [], "after": ["完成第一步"]})

        # A stale writer is rejected with the current record, and the data is untouched.
        status, stale = write("cards", op="update", id=card["id"], expected_revision=1,
                              fields={"background": "旧页面的修改"})
        self.assert_conflict(status, stale, 2)
        self.assertEqual(stale["current"]["background"], "新背景")
        status, current = read("cards", f"id={card['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(current["item"]["background"], "新背景")
        self.assertEqual(current["item"]["completion_criteria"], "验收记录已归档")
        self.assertEqual(current["item"]["revision"], 2)

        status, missing = write("cards", op="update", id=card["id"], fields={"goal": "x"})
        self.assertEqual(status, 400, missing)
        status, invalid = write("cards", op="update", id=card["id"], expected_revision=2,
                                fields={"next_actions": ["不是领域字段"]})
        self.assertEqual(status, 400, invalid)
        status, bad_actor = write("cards", op="update", id=card["id"], expected_revision=2,
                                  fields={"goal": "x"}, actor={"kind": "assistant"})
        self.assertEqual(status, 400, bad_actor)

        status, history = read("activity", f"card_id={card['id']}")
        self.assertEqual(status, 200)
        self.assertEqual([item["action"] for item in history["items"]], ["updated", "created"])

        status, stale_delete = write("cards", op="delete", id=card["id"], expected_revision=1)
        self.assert_conflict(status, stale_delete, 2)
        status, deleted = write("cards", op="delete", id=card["id"], expected_revision=2)
        self.assertEqual(status, 200, deleted)
        self.assertIsNone(deleted["item"])
        self.assert_activity(deleted["activity"], entity="card", record_id=card["id"], action="deleted",
                             card_id=card["id"])
        status, gone = read("cards", f"id={card['id']}")
        self.assertEqual(status, 404, gone)
        status, history = read("activity", f"card_id={card['id']}")
        self.assertEqual([item["action"] for item in history["items"]], ["deleted", "updated", "created"])

    def test_steps_and_relations(self):
        card = self.create_card("步骤卡")
        status, first = write("steps", op="create", card_id=card["id"], fields={"text": "收集资料", "owner": "human"})
        self.assertEqual(status, 200, first)
        status, second = write("steps", op="create", card_id=card["id"], fields={"text": "写初稿", "owner": "agent"})
        self.assertEqual(status, 200, second)
        step_a, step_b = first["item"], second["item"]
        self.assertEqual(step_a["revision"], 1)
        self.assert_activity(first["activity"], entity="step", record_id=step_a["id"], action="created",
                             card_id=card["id"])

        status, related = write("relations", op="create", card_id=card["id"],
                                fields={"from": step_a["id"], "to": step_b["id"]})
        self.assertEqual(status, 200, related)
        relation = related["item"]
        self.assertEqual((relation["from"], relation["to"], relation["revision"]), (step_a["id"], step_b["id"], 1))
        status, duplicate = write("relations", op="create", card_id=card["id"],
                                  fields={"from": step_a["id"], "to": step_b["id"]})
        self.assertEqual(status, 400, duplicate)
        status, relabeled = write("relations", op="update", card_id=card["id"], id=relation["id"],
                                  expected_revision=1, fields={"label": "之后"})
        self.assertEqual(status, 200, relabeled)
        status, stale = write("relations", op="update", card_id=card["id"], id=relation["id"],
                              expected_revision=1, fields={"label": "冲突"})
        self.assert_conflict(status, stale, 2)

        status, done = write("steps", op="update", card_id=card["id"], id=step_a["id"], expected_revision=1,
                             fields={"status": "done"})
        self.assertEqual(status, 200, done)
        self.assertEqual(done["item"]["revision"], 2)
        self.assertEqual(done["activity"]["changes"]["status"], {"before": "todo", "after": "done"})
        status, stale = write("steps", op="update", card_id=card["id"], id=step_a["id"], expected_revision=1,
                              fields={"text": "过期修改"})
        self.assert_conflict(status, stale, 2)

        # The legacy whole-card writer rewrites the graph; Store revisions survive it.
        status, overview = request("GET", "/api/overview")
        self.assertEqual(status, 200)
        legacy = next(item for item in overview["projects"] if item["id"] == card["id"])
        status, saved = request("POST", "/api/projects/upsert", {
            "action": "update", "id": card["id"], "action_graph": legacy["action_graph"]})
        self.assertEqual(status, 200, saved)
        status, steps = read("steps", f"card_id={card['id']}")
        self.assertEqual({item["id"]: item["revision"] for item in steps["items"]},
                         {step_a["id"]: 2, step_b["id"]: 1})
        status, relations = read("relations", f"card_id={card['id']}")
        self.assertEqual([item["revision"] for item in relations["items"]], [2])

        status, removed = write("steps", op="delete", card_id=card["id"], id=step_b["id"], expected_revision=1)
        self.assertEqual(status, 200, removed)
        self.assertEqual(removed["activity"]["removed_relations"], [relation["id"]])
        status, relations = read("relations", f"card_id={card['id']}")
        self.assertEqual(relations["items"], [])
        status, history = read("activity", f"card_id={card['id']}&entity=step")
        self.assertEqual(len(history["items"]), 4)

    def test_board_card_command_versions_graph_and_linked_calendar(self):
        status, created = request("POST", "/api/projects/upsert", {
            "action": "create", "name": "计划审阅", "next_actions": ["起草"],
            "local_schedule": True, "schedule_kind": "task", "deadline_at": "2030-01-08",
        })
        self.assertEqual(status, 200, created)
        card_id = created["id"]
        entry_id = created["project"]["linked_source"]["item_id"]
        step, = read("steps", f"card_id={card_id}")[1]["items"]
        self.assertEqual(step["revision"], 1)
        self.assertEqual(read("calendar-entries", f"id={entry_id}")[1]["item"]["revision"], 1)

        status, invalid = request("POST", "/api/projects/upsert", {
            "id": card_id, "name": "不应保存", "due_at": "invalid",
            "node_updates": [{"id": step["id"], "status": "done"}],
        })
        self.assertEqual(status, 400, invalid)
        self.assertEqual(read("cards", f"id={card_id}")[1]["item"]["name"], "计划审阅")
        self.assertEqual(read("steps", f"card_id={card_id}&id={step['id']}")[1]["item"], step)

        status, updated = request("POST", "/api/projects/upsert", {
            "id": card_id, "name": "复核计划", "due_at": "2030-01-09",
            "node_updates": [{"id": step["id"], "status": "done"}],
        })
        self.assertEqual(status, 200, updated)
        status, stale = write("steps", op="update", card_id=card_id, id=step["id"],
                              expected_revision=1, fields={"text": "过期步骤"})
        self.assert_conflict(status, stale, 2)
        entry = read("calendar-entries", f"id={entry_id}")[1]["item"]
        self.assertEqual((entry["revision"], entry["title"], entry["due_at"]), (2, "复核计划", "2030-01-09"))
        activity = read("activity", f"card_id={card_id}")[1]["items"]
        self.assertEqual([item["action"] for item in activity], ["updated", "created"])
        self.assertEqual(activity[0]["changes"]["name"], {"before": "计划审阅", "after": "复核计划"})

    def test_categories(self):
        status, created = write("categories", op="create", fields={"name": "验收分类", "color": "#123456"})
        self.assertEqual(status, 200, created)
        category = created["item"]
        self.assert_activity(created["activity"], entity="category", record_id=category["id"], action="created")
        status, renamed = write("categories", op="update", id=category["id"], expected_revision=1,
                                fields={"name": "验收分类二"})
        self.assertEqual(status, 200, renamed)
        status, stale = write("categories", op="update", id=category["id"], expected_revision=1,
                              fields={"color": "#000000"})
        self.assert_conflict(status, stale, 2)

        card = self.create_card("分类卡")
        status, moved = write("cards", op="update", id=card["id"], expected_revision=1,
                              fields={"category": category["id"]})
        self.assertEqual(status, 200, moved)
        status, usage = read("categories", f"id={category['id']}&usage=1")
        self.assertEqual((status, usage["usage"]), (200, {"cards": 1, "entries": 0}))
        status, bad = write("categories", op="delete", id=category["id"], expected_revision=2, delete_entries="yes")
        self.assertEqual(status, 400, bad)
        status, deleted = write("categories", op="delete", id=category["id"], expected_revision=2)
        self.assertEqual(status, 200, deleted)
        status, moved_card = read("cards", f"id={card['id']}")
        self.assertEqual((moved_card["item"]["category"], moved_card["item"]["revision"]), ("", 3))
        status, _ = write("cards", op="delete", id=card["id"], expected_revision=3)
        self.assertEqual(status, 200)
        status, listed = read("categories")
        self.assertNotIn(category["id"], {item["id"] for item in listed["items"]})

    def test_calendar_entries(self):
        status, created = write("calendar-entries", op="create", fields={
            "kind": "event", "title": "验收会议", "start_at": "2031-05-06T09:00:00",
            "end_at": "2031-05-06T10:00:00", "location": "会议室"})
        self.assertEqual(status, 200, created)
        entry = created["item"]
        self.assertEqual((entry["kind"], entry["revision"], entry["all_day"]), ("event", 1, False))
        self.assert_activity(created["activity"], entity="calendar_entry", record_id=entry["id"], action="created")
        status, todo = write("calendar-entries", op="create", fields={"kind": "todo", "title": "交表",
                                                                       "due_at": "2031-05-07"})
        self.assertEqual(status, 200, todo)
        self.assertEqual(todo["item"]["due_at"], "2031-05-07")
        status, cleared = write("calendar-entries", op="update", id=todo["item"]["id"],
                                expected_revision=1, fields={"due_at": "", "status": "done"})
        self.assertEqual(status, 200, cleared)
        self.assertEqual((cleared["item"]["due_at"], cleared["item"]["status"]), ("", "done"))
        status, bad = write("calendar-entries", op="create", fields={"kind": "event", "title": "坏时间",
                                                                      "start_at": "2031-05-06T10:00:00",
                                                                      "end_at": "2031-05-06T09:00:00"})
        self.assertEqual(status, 400, bad)

        status, moved = write("calendar-entries", op="update", id=entry["id"], expected_revision=1,
                              fields={"location": "线上"})
        self.assertEqual(status, 200, moved)
        self.assertEqual(moved["activity"]["changes"]["location"], {"before": "会议室", "after": "线上"})
        status, stale = write("calendar-entries", op="update", id=entry["id"], expected_revision=1,
                              fields={"location": "旧地点"})
        self.assert_conflict(status, stale, 2)
        status, deleted = write("calendar-entries", op="delete", id=entry["id"], expected_revision=2)
        self.assertEqual(status, 200, deleted)
        status, gone = read("calendar-entries", f"id={entry['id']}")
        self.assertEqual(status, 404, gone)

    def test_recurring_todo_completion_by_date(self):
        collection = "calendar-entries"
        status, created = write(collection, op="create", fields={
            "kind": "todo", "title": "日常检查", "due_at": "2032-01-31",
            "recurrence": {"frequency": "daily", "until": "2032-02-02"}})
        self.assertEqual(status, 200, created)
        entry = created["item"]

        def complete(day, expected_revision):
            return write(collection, op="update", id=entry["id"], expected_revision=expected_revision,
                         fields={"occurrence_completion": {"date": day, "done": True}})

        status, invalid = complete("2032-02-03", 1)
        self.assertEqual(status, 400, invalid)
        status, updated = complete("2032-02-01", 1)
        self.assertEqual(status, 200, updated)
        self.assert_activity(updated["activity"], entity="calendar_entry", record_id=entry["id"], action="updated")
        status, stale = complete("2032-02-02", 1)
        self.assert_conflict(status, stale, 2)
        status, result = read(collection, "start=2032-01-31&end=2032-02-04")
        self.assertEqual(status, 200, result)
        rows = [row for row in result["items"] if row["id"] == entry["id"]]
        self.assertEqual([(row["due_at"], row["status"]) for row in rows], [
            ("2032-01-31", "open"), ("2032-02-01", "done"), ("2032-02-02", "open")])
        status, narrower = read(collection, "start=2032-02-01&end=2032-02-02")
        self.assertEqual(status, 200, narrower)
        self.assertEqual([row["occurrence_id"] for row in narrower["items"] if row["id"] == entry["id"]],
                         [rows[1]["occurrence_id"]])
        status, series = read(collection, f"id={entry['id']}")
        self.assertEqual(status, 200, series)
        self.assertEqual((series["item"]["due_at"], series["item"]["status"]), ("2032-01-31", "open"))

    def test_rejects_invalid_recurrence(self):
        collection = "calendar-entries"
        for rule in ({"frequency": "weekly", "weekdays": []}, {"frequency": "monthly", "month_day": 32},
                     {"frequency": "hourly"}, {"frequency": "daily", "until": "2032-01-30"}):
            with self.subTest(rule=rule):
                status, result = write(collection, op="create", fields={
                    "kind": "todo", "title": "检查", "due_at": "2032-01-31", "recurrence": rule})
                self.assertEqual(status, 400, result)
        status, result = write(collection, op="create", fields={
            "kind": "todo", "title": "检查", "recurrence": {"frequency": "daily"}})
        self.assertEqual(status, 400, result)
        status, result = read(collection, "start=2032-01-31")
        self.assertEqual(status, 400, result)

    def test_calendar_lunar(self):
        status, spring = request("GET", "/api/calendar/lunar?start=2026-02-16&end=2026-02-18")
        self.assertEqual(status, 200, spring)
        self.assertEqual(spring["days"], {
            "2026-02-16": "廿九",
            "2026-02-17": "正月",
            "2026-02-18": "初二",
        })
        status, leap = request("GET", "/api/calendar/lunar?start=2020-05-22&end=2020-05-24")
        self.assertEqual(status, 200, leap)
        self.assertEqual(leap["days"], {
            "2020-05-22": "三十",
            "2020-05-23": "闰四月",
            "2020-05-24": "初二",
        })
        for query in ("", "start=2026-02-17", "start=2026-02-18&end=2026-02-17",
                      "start=1899-12-31&end=1900-01-01", "start=2026-02-30&end=2026-03-01"):
            with self.subTest(query=query):
                bad_status, bad_body = request("GET", f"/api/calendar/lunar{'?' + query if query else ''}")
                self.assertEqual(bad_status, 400, bad_body)

    def test_candidates(self):
        status, created = write("candidates", op="create", fields={"summary": "下周交报告", "kind": "task"},
                                actor={"kind": "user", "source": "manual"})
        self.assertEqual(status, 200, created)
        candidate = created["item"]
        self.assertEqual((candidate["state"], candidate["source"], candidate["revision"]), ("pending", "manual", 1))
        status, refused = write("candidates", op="update", id=candidate["id"], expected_revision=1,
                                fields={"state": "applied"})  # 状态只能经确认、忽略、恢复改变
        self.assertEqual(status, 400, refused)
        status, edited = write("candidates", op="update", id=candidate["id"], expected_revision=1,
                               fields={"summary": "下周交季度报告"})
        self.assertEqual(status, 200, edited)
        status, stale = write("candidates", op="update", id=candidate["id"], expected_revision=1,
                              fields={"summary": "过期的修改"})
        self.assert_conflict(status, stale, 2)
        status, deleted = write("candidates", op="delete", id=candidate["id"], expected_revision=2)
        self.assertEqual(status, 200, deleted)
        status, history = read("activity", f"entity=candidate&entity_id={candidate['id']}")
        self.assertEqual([item["action"] for item in history["items"]], ["deleted", "updated", "created"])

    def test_writes_reach_live_streams(self):
        sse = SseReader()
        ws = websocket_events()
        try:
            self.assertTrue(sse.connected.wait(10))
            card = self.create_card("推送卡")
            event = sse.next_change("card", card["id"])
            self.assertEqual((event["type"], event["action"], event["revision"], event["card_id"]),
                             ("store_change", "created", 1, card["id"]))
            while True:
                message = next_ws_json(ws)
                if message.get("type") == "store_change" and message.get("id") == card["id"]:
                    break
            self.assertEqual(message["entity"], "card")
            status, step = write("steps", op="create", card_id=card["id"], fields={"text": "推送步骤"})
            self.assertEqual(status, 200)
            event = sse.next_change("step", step["item"]["id"])
            self.assertEqual(event["card_id"], card["id"])
            self.assertEqual(event["activity_id"], step["activity"]["id"])
        finally:
            sse.close()
            ws.close()

    def test_card_context_and_attachment_binding(self):
        import tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from store import Actor, NotFound, Store

        import contextlib

        with tempfile.TemporaryDirectory() as tmp, contextlib.closing(Store(data_dir=Path(tmp))) as store:
            card, _ = store.create_card({"name": "上下文卡", "goal": "测试上下文"}, Actor())
            step, _ = store.create_step(card["id"], {"text": "第一步"}, Actor())

            ctx = store.get_card_context(card["id"])
            self.assertEqual(ctx["id"], card["id"])
            self.assertEqual(len(ctx["steps"]), 1)
            self.assertEqual(ctx["steps"][0]["id"], step["id"])
            self.assertEqual(ctx["attachments"], [])
            self.assertEqual(ctx["workspace_dir"], "")
            self.assertFalse(ctx["local_card_only"])
            self.assertEqual(len(store.list_card_contexts()), 1)
            self.assertIn("updated_at", store.get_board_meta())

            with self.assertRaises(NotFound):
                store.get_card_context("MISSING")

            changed, entry, applied_ws = store.bind_card_attachments(
                card["id"],
                ["/tmp/a.pdf"],
                actor=Actor(kind="user", source="test"),
                workspace_dir="/tmp",
                dedupe_keys={"/tmp/a.pdf": "att-1"},
            )
            self.assertTrue(changed)
            self.assertEqual(applied_ws, "/tmp")
            self.assertEqual(entry["card_id"], card["id"])
            ctx2 = store.get_card_context(card["id"])
            self.assertEqual(ctx2["attachments"], ["/tmp/a.pdf"])
            self.assertEqual(ctx2["workspace_dir"], "/tmp")
            self.assertEqual(ctx2["revision"], 2)

            # Duplicate bind is a no-op.
            changed_dup, _, ws_dup = store.bind_card_attachments(
                card["id"], ["/tmp/a.pdf"], actor=Actor(kind="user", source="test"), workspace_dir="/other",
            )
            self.assertFalse(changed_dup)
            self.assertEqual(ws_dup, "")

            unbound = store.unbind_card_attachments(
                {card["id"]: ["/tmp/a.pdf"]}, actor=Actor(kind="system", source="test"),
            )
            self.assertEqual(unbound, [card["id"]])
            ctx3 = store.get_card_context(card["id"])
            self.assertEqual(ctx3["attachments"], [])
            self.assertEqual(ctx3["revision"], 3)

    def test_calendar_card_link_and_unlink_on_delete(self):
        card = self.create_card("联调卡")
        other = self.create_card("对照卡")
        status, bad = write("calendar-entries", op="create", fields={
            "kind": "event", "title": "无效关联", "start_at": "2031-05-08T09:00", "card_id": "CARD-MISSING"})
        self.assertEqual(status, 400, bad)

        status, created = write("calendar-entries", op="create", fields={
            "kind": "event", "title": "项目例会", "start_at": "2031-05-08T10:00",
            "end_at": "2031-05-08T11:00", "card_id": card["id"]})
        self.assertEqual(status, 200, created)
        entry = created["item"]
        self.assertEqual((entry["card_id"], entry["card_deleted"]), (card["id"], False))

        status, by_card = read("calendar-entries", f"card_id={card['id']}")
        self.assertEqual(status, 200, by_card)
        self.assertEqual([item["id"] for item in by_card["items"]], [entry["id"]])
        self.assertEqual(read("calendar-entries", f"card_id={other['id']}")[1]["items"], [])

        status, deleted = write("cards", op="delete", id=card["id"], expected_revision=1)
        self.assertEqual(status, 200, deleted)
        status, after_delete = read("calendar-entries", f"id={entry['id']}")
        self.assertEqual(status, 200, after_delete)
        self.assertEqual((after_delete["item"]["card_id"], after_delete["item"]["card_deleted"]), ("", True))

        status, cleared = write("calendar-entries", op="update", id=entry["id"],
                                expected_revision=after_delete["item"]["revision"],
                                fields={"card_id": ""})
        self.assertEqual(status, 200, cleared)
        self.assertFalse(cleared["item"]["card_deleted"])

        # Deleting via /api/projects/upsert also unlinks without deleting the entry.
        status, relinked = write("calendar-entries", op="update", id=entry["id"],
                                 expected_revision=cleared["item"]["revision"],
                                 fields={"card_id": other["id"]})
        self.assertEqual(status, 200, relinked)
        status, upsert_del = request("POST", "/api/projects/upsert", {
            "action": "delete", "id": other["id"], "force_local_only": True})
        self.assertEqual(status, 200, upsert_del)
        status, after_upsert_del = read("calendar-entries", f"id={entry['id']}")
        self.assertEqual(status, 200, after_upsert_del)
        self.assertEqual((after_upsert_del["item"]["card_id"], after_upsert_del["item"]["card_deleted"]), ("", True))


def main() -> int:
    global BASE, CSRF, PORT
    with live_server() as (port, data_dir, _scratch):
        PORT = port
        BASE = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{BASE}/", timeout=10) as resp:
            match = re.search(rb'name="workbench-csrf" content="([^"]+)"', resp.read())
        assert match, "CSRF token missing from index"
        CSRF = match.group(1).decode("ascii")
        result = unittest.main(argv=[sys.argv[0], "-v"], exit=False).result
        return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
