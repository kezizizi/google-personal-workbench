"""Temporary read-only Google import for the v2 migration and settings retry."""

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import re
import sys
from threading import RLock
from urllib.parse import quote
from zoneinfo import ZoneInfoNotFoundError

import google_oauth
from calendar_recurrence import anchor_date, normalize_recurrence, occurs_on
from config import TEST_MODE, atomic_write_json, effective_time_zone, named_time_zone, workbench_now
from store import Actor, StoreError


_IMPORT_LOCK = RLock()
_ACTOR_PREFIX = "google-import:"
_WEEKDAYS = {name: index for index, name in enumerate(("MO", "TU", "WE", "TH", "FR", "SA", "SU"))}


class ReadOnlyGoogleClient:
    """Only the paginated Calendar and Tasks GET operations used by import."""

    def __init__(self, token):
        if not token:
            raise ValueError("Missing Google access token")
        self._token = token

    def list_items(self, service, path, params=None):
        # Reuse the credential-scoped reader so this import works in local mode.
        if service not in {"calendar", "tasks"}:
            raise ValueError("Unsupported Google import service")
        return google_oauth.list_items(service, path, params, token=self._token)


def saved_google_client():
    if TEST_MODE:
        raise ValueError("隔离实例未配置 Google 导入来源")
    bundle = google_oauth.saved_bundle()
    if not bundle or not all(bundle.get(key) for key in ("client_id", "client_secret", "refresh_token")):
        raise ValueError("未找到已保存的 Google 授权")
    return ReadOnlyGoogleClient(google_oauth.refresh_saved_token(bundle)["access_token"])


def _event_time(value):
    return value.get("dateTime") or value["date"]


def _rule_values(event):
    lines = event["recurrence"]
    if len(lines) != 1 or not lines[0].startswith("RRULE:"):
        return {}
    pairs = [part.split("=", 1) for part in lines[0][6:].split(";")]
    if any(len(pair) != 2 for pair in pairs):
        return {}
    values = dict(pairs)
    return values if len(values) == len(pairs) else {}


def _rule_end(values, rule, anchor, start, zone):
    if "COUNT" in values:
        count = int(values["COUNT"])
        if count < 1 or "UNTIL" in values or count > date.max.toordinal() - anchor.toordinal() + 1:
            raise ValueError("Invalid COUNT")
        for ordinal in range(anchor.toordinal(), date.max.toordinal() + 1):
            day = date.fromordinal(ordinal)
            if occurs_on(rule, anchor, day):
                count -= 1
                if count == 0:
                    return day
        raise ValueError("COUNT exceeds calendar range")
    if "UNTIL" not in values:
        return None
    until = values["UNTIL"]
    if len(start) == 10:
        return datetime.strptime(until, "%Y%m%d").date()
    local_until = datetime.strptime(until, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(zone)
    local_start = datetime.fromisoformat(start).astimezone(zone)
    return local_until.date() - timedelta(days=local_until.time() < local_start.time())


def _local_rule(event, calendar_zone, workbench_zone):
    values = _rule_values(event)
    frequency = values.get("FREQ", "").lower()
    selectors = {"daily": "", "weekly": "BYDAY", "monthly": "BYMONTHDAY"}
    if frequency not in selectors or values.get("INTERVAL", "1") != "1":
        return None
    if values.keys() - {"FREQ", "INTERVAL", "UNTIL", "COUNT", "WKST", selectors[frequency]}:
        return None
    start = _event_time(event["start"])
    try:
        if len(start) != 10:
            source_zone = named_time_zone(event["start"].get("timeZone") or calendar_zone)
            same_fixed_offset = (source_zone.utcoffset(None) is not None
                                 and source_zone.utcoffset(None) == workbench_zone.utcoffset(None))
            if not (source_zone == workbench_zone or same_fixed_offset):
                return None
        anchor = anchor_date(start, workbench_zone)
        rule = {"frequency": frequency}
        if frequency == "weekly":
            rule["weekdays"] = ([_WEEKDAYS[day] for day in values["BYDAY"].split(",")]
                                if "BYDAY" in values else [anchor.weekday()])
        if frequency == "monthly":
            rule["month_day"] = int(values.get("BYMONTHDAY", anchor.day))
        if not occurs_on(rule, anchor, anchor):
            return None
        until = _rule_end(values, rule, anchor, start, workbench_zone)
        if until:
            rule["until"] = until.isoformat()
        return normalize_recurrence(rule, anchor)
    except (KeyError, TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
        return None


def _expansion_limit(event, now):
    rules = [line[6:].split(";") for line in event["recurrence"] if line.startswith("RRULE:")]
    if all(any(part.startswith(("COUNT=", "UNTIL=")) for part in rule) for rule in rules):
        return None
    start = date.fromisoformat(_event_time(event["start"])[:10])
    return date.fromordinal(min(date.max.toordinal(), max(start, now.date()).toordinal() + 366))


def _legacy_keys(store):
    for row in store.read_schedule_items():
        if not row.get("pending_delete") and not row.get("remote_deleted"):
            yield row.get("kind", "event"), row.get("remote") or {}
    for row in store.list_card_contexts():
        source = row.get("linked_source") or {}
        if not source.get("local"):
            yield source.get("kind"), source


def legacy_google_bindings(store):
    """Capture Google identities while the v1 source links are still available."""
    return {(kind, source["container_id"], source["item_id"])
            for kind, source in _legacy_keys(store)
            if kind in {"event", "task"} and source.get("item_id") and source.get("container_id")}


def _source_key(kind, container, item):
    return _ACTOR_PREFIX + sha256(json.dumps((kind, container, item)).encode()).hexdigest()


def _new_report():
    return {"calendars": 0, "task_lists": 0, "entries": 0, "rules": 0, "expanded": 0,
            "skipped": 0, "errors": [], "warnings": []}


def _error(label, exc):
    # Upstream bodies and credential exceptions can contain private data.
    code = f"（HTTP {exc.code}）" if isinstance(exc, google_oauth.GoogleHTTPError) else ""
    return f"{label}{code}"


def import_google(store, client, progress=None, *, legacy_bindings=None):
    """Import using client.list_items(service, path, params) and public Store methods.

    progress receives a snapshot after each source. Optional legacy_bindings contains
    (event/task, container id, item id) tuples captured before legacy fields are removed.
    """
    with _IMPORT_LOCK:
        report = _new_report()
        try:
            _import_sources(store, client, progress, legacy_bindings, report)
        except (StoreError, OSError, ValueError) as exc:
            report["errors"].append(_error("无法读取或保存本地导入数据", exc))
        return report


def _import_sources(store, client, progress, legacy_bindings, report):
    categories = {row["name"]: row["id"] for row in store.list_categories()}
    deleted_names = set(store.deleted_category_names())  # 用户删除过的分类名：整体跳过（ADR-0030）
    seen = {row["actor"]["source"] for row in store.list_activity(entity="calendar_entry", limit=sys.maxsize)
            if row["action"] == "created" and row["actor"]["kind"] == "system"
            and row["actor"]["source"].startswith(_ACTOR_PREFIX)}
    bound = legacy_google_bindings(store) if legacy_bindings is None else set(legacy_bindings)
    zone = effective_time_zone()
    now = workbench_now()

    def save(row, kind, container, category, *, rule=None, expanded=False):
        if row.get("status") == "cancelled" or row.get("deleted"):
            report["skipped"] += 1
            return
        identity = kind, container, row["id"]
        key = _source_key(*identity)
        if key in seen or identity in bound:
            report["skipped"] += 1
            return
        if kind == "task":
            fields = {"kind": "todo", "title": row.get("title"), "notes": row.get("notes") or "",
                      "due_at": (row.get("due") or "")[:10],
                      "status": "done" if row.get("status") == "completed" else "open"}
        else:
            fields = {"kind": "event", "title": row.get("summary"), "notes": row.get("description") or "",
                      "location": row.get("location") or "", "start_at": _event_time(row["start"]),
                      "end_at": _event_time(row["end"]), "recurrence": rule}
        fields["title"] = (fields["title"] or "").strip() or "未命名"
        store.create_calendar_entry({**fields, "category": category}, Actor(kind="system", source=key))
        seen.add(key)
        report["entries"] += 1
        report["rules"] += bool(rule)
        report["expanded"] += expanded

    for service, listing, counter in (
        ("calendar", "/users/me/calendarList", "calendars"),
        ("tasks", "/users/@me/lists", "task_lists"),
    ):
        try:
            sources = client.list_items(service, listing)
        except (OSError, ValueError) as exc:
            report["errors"].append(_error("无法读取 Google 日历列表" if service == "calendar"
                                           else "无法读取 Google 任务列表", exc))
            continue
        for source in sources:
            if source.get("deleted"):
                continue
            label = str(source.get("summaryOverride") or source.get("summary") or source.get("title")
                        or "未命名").strip()[:64] or "未命名"
            if label in deleted_names and label not in categories:
                report["warnings"].append(
                    f"「{label}」的分类已被你删除，已跳过这个{'日历' if service == 'calendar' else '任务列表'}，没有导入它的条目")
                continue
            try:
                if label not in categories:
                    fields = {"name": label}
                    if source.get("backgroundColor"):
                        fields["color"] = source["backgroundColor"]
                    category, _ = store.create_category(fields, Actor(kind="system", source="google-import"))
                    categories[label] = category["id"]
                container = source["id"]
                category_id = categories[label]
                if service == "calendar":
                    _import_events(client, container, source.get("timeZone"), zone, now, seen, bound,
                                   report, lambda row, **kw: save(row, "event", container, category_id, **kw))
                else:
                    task_path = f"/lists/{quote(container, safe='')}/tasks"
                    for row in client.list_items("tasks", task_path, {"showCompleted": "true", "showHidden": "true",
                                                                       "showAssigned": "true"}):
                        try:
                            save(row, "task", container, category_id)
                        except (KeyError, StoreError, ValueError, OSError) as exc:
                            report["errors"].append(_error(f"任务列表「{label}」有任务无法保存", exc))
                report[counter] += 1
            except (KeyError, StoreError, ValueError, OSError) as exc:
                report["errors"].append(_error(f"无法导入「{label}」", exc))
            if progress:
                progress({**report, "errors": list(report["errors"]), "warnings": list(report["warnings"])})


def _import_events(client, container, calendar_zone, zone, now, seen, bound, report, save):
    path = f"/calendars/{quote(container, safe='')}/events"
    rows = client.list_items("calendar", path, {"singleEvents": "false", "showDeleted": "true"})
    exceptions = {row["recurringEventId"] for row in rows if row.get("recurringEventId")}
    for kind, calendar_id, item_id in bound:
        if kind == "event" and calendar_id == container:
            match = re.fullmatch(r"(.+)_\d{8}(?:T\d{6}Z)?", item_id)
            if match:
                # v1 can have bound one expanded occurrence of this master.
                exceptions.add(match[1])
    masters = {row["id"] for row in rows if row.get("recurrence") or row.get("status") == "cancelled"
               and not row.get("recurringEventId")}
    for row in rows:
        try:
            if row.get("recurringEventId") in masters:
                # The instances endpoint returns the authoritative exceptions.
                continue
            if row.get("status") == "cancelled" or not row.get("recurrence"):
                save(row)
                continue
            identity = "event", container, row["id"]
            if _source_key(*identity) in seen or identity in bound:
                report["skipped"] += 1
                continue
            rule = None if row["id"] in exceptions else _local_rule(row, calendar_zone, zone)
            if rule:
                save(row, rule=rule)
                continue
            limit = _expansion_limit(row, now)
            params = {"showDeleted": "true"}
            if limit:
                params["timeMax"] = f"{limit.isoformat()}T00:00:00Z"
            instances = client.list_items("calendar", f"{path}/{quote(row['id'], safe='')}/instances", params)
            if limit:
                report["warnings"].append(f"无结束日期的复杂重复日程展开至 {limit.isoformat()} 前")
            for instance in instances:
                try:
                    save(instance, expanded=True)
                except (KeyError, StoreError, ValueError, OSError) as exc:
                    report["errors"].append(_error("有重复日程发生项无法保存", exc))
        except (KeyError, StoreError, ValueError, OSError) as exc:
            report["errors"].append(_error("有 Google 日程无法导入", exc))


def _read_state(data_dir):
    try:
        state = json.loads((data_dir / "google_import.json").read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("Invalid Google import state")
        return state
    except FileNotFoundError:
        return {}


def last_google_import(data_dir):
    try:
        return _read_state(data_dir).get("report")
    except (OSError, ValueError):
        return None


def run_saved_google_import(store, data_dir, progress=None, *, legacy_bindings=None):
    """Run import with saved OAuth and persist the report shown in Settings."""
    with _IMPORT_LOCK:
        path = data_dir / "google_import.json"
        state = _read_state(data_dir)
        bound = {tuple(row) for row in state.get("legacy_bindings", [])}
        current = legacy_google_bindings(store) if legacy_bindings is None else set(legacy_bindings)
        if current - bound:
            bound.update(current)
            state["legacy_bindings"] = sorted(bound)
            atomic_write_json(path, state)
        try:
            client = saved_google_client()
        except (KeyError, OSError, ValueError) as exc:
            report = _new_report()
            report["errors"].append(_error("无法使用已保存的 Google 授权，请检查授权后重试", exc))
        else:
            report = import_google(store, client, progress, legacy_bindings=bound)
        report["finished_at"] = workbench_now().isoformat(timespec="seconds")
        atomic_write_json(path, {**state, "report": report})
        return report
