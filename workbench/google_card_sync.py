"""Durable, field-level writes for Action Cards linked to Google."""

from __future__ import annotations

import re
import datetime as dt
from urllib.parse import quote

import google_oauth
from action_graph import card_step_fields
from storage import parse_structured_notes


NOTE_FIELDS = {"background": "背景", "goal": "目标", "progress": "进展", "blockers": "卡点"}
NOTE_MARKER = re.compile(r"(?m)^[^\S\r\n]*(?:\[([^\]\r\n]+)\]|本地文件路径[:：])[^\S\r\n]*")
CARD_FIELDS = {"background": "background", "goal": "goal", "progress": "completed"}


def stage_card_source_write(card, before, *, task_date=False, event_time=False, event_location=False):
    """Persist the base and desired value in the same document as the edit."""
    source = card.get("linked_source") or {}
    if source.get("local") or not all(source.get(key) for key in ("kind", "container_id", "item_id")):
        return False
    previous = before.get("linked_source") or {}
    changes = source.get("pending_fields", {}).copy()
    task = source["kind"] == "task"

    def stage(field, old, new):
        if old != new:
            base = changes.get(field, {}).get("base", old)
            changes[field] = {"base": base, "value": new}

    stage("title" if task else "summary", before.get("name", ""), card.get("name", ""))
    for field, key in CARD_FIELDS.items():
        default = [] if field == "progress" else ""
        stage(field, before.get(key) or default, card.get(key) or default)
    stage("blockers", card_step_fields(before)["blockers"], card_step_fields(card)["blockers"])
    if task:
        if task_date:
            stage("due", previous.get("due_at") or "", source.get("due_at") or "")
        if (before.get("status") != card.get("status")
                and (before.get("status") in {"done", "archived"} or card.get("status") in {"done", "archived"})):
            stage("status", "completed" if previous.get("remote_completed") else "needsAction",
                  "completed" if card.get("status") in {"done", "archived"} else "needsAction")
    else:
        if event_time:
            stage("start", previous.get("due_at") or "", source.get("due_at") or "")
            stage("end", previous.get("end_at") or "", source.get("end_at") or "")
        if event_location:
            stage("location", previous.get("location") or "", source.get("location") or "")
    if changes:
        source["pending_fields"] = changes
    return bool(changes)


def patch_note_fields(notes, fields):
    """Replace targeted sections while retaining untouched Google text."""
    if not fields:
        return notes
    markers = list(NOTE_MARKER.finditer(notes))
    if not markers and "background" in fields:
        notes = ""
    reverse = {tag: field for field, tag in NOTE_FIELDS.items()}
    prefix = notes[:markers[0].start()] if markers else notes
    pieces = ["" if "background" in fields else prefix]
    remaining = dict(fields)
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(notes)
        field = reverse.get(marker[1])
        if field not in fields:
            pieces.append(notes[marker.start():end])
            continue
        if field in remaining:
            pieces.append(_render_note_field(field, remaining.pop(field)))
    for field, value in remaining.items():
        rendered = _render_note_field(field, value)
        if rendered:
            if pieces and pieces[-1] and not pieces[-1].endswith("\n"):
                pieces.append("\n\n")
            pieces.append(rendered)
    return "".join(pieces).rstrip("\n")


def _render_note_field(field, value):
    if not value:
        return ""
    tag = NOTE_FIELDS[field]
    if field in {"progress", "blockers"}:
        return f"[{tag}]\n" + "".join(f"- {line}\n" for line in value)
    return f"[{tag}] {value}\n"


def google_item_path(source):
    container = quote(source["container_id"], safe="")
    item = quote(source["item_id"], safe="")
    if source["kind"] == "task":
        return "tasks", f"/lists/{container}/tasks/{item}"
    return "calendar", f"/calendars/{container}/events/{item}"


def same_value(field, a, b):
    if a == b:
        return True
    if field in {"start", "end"} and len(a) > 10 and len(b) > 10:
        try:
            return dt.datetime.fromisoformat(a.replace("Z", "+00:00")) == dt.datetime.fromisoformat(b.replace("Z", "+00:00"))
        except ValueError:
            return False
    return False


def apply_card_source_write(source):
    """Read current values, patch only independent edits, and report conflicts."""
    service, path = google_item_path(source)
    task = service == "tasks"
    notes_key = "notes" if task else "description"
    remote = google_oauth.call(service, "GET", path)
    if remote.get("id") != source["item_id"] or remote.get("deleted") or remote.get("status") == "cancelled":
        raise ValueError("Google did not return the linked item")
    notes = remote.get(notes_key) or ""
    parsed = parse_structured_notes(notes)
    payload, note_updates, conflicts, acknowledged = {}, {}, {}, []
    for field, change in source["pending_fields"].items():
        if field in NOTE_FIELDS:
            actual = parsed[field]
        elif field in {"start", "end"}:
            date = remote.get(field) or {}
            actual = date.get("dateTime") or date.get("date") or ""
        elif field == "due":
            actual = (remote.get(field) or "")[:10]
        else:
            actual = remote.get(field) or ""
        desired = change["value"]
        if same_value(field, actual, desired):
            acknowledged.append(field)
        elif (not task and (field in NOTE_FIELDS or field == "description") and shared_event_notes(remote)
              and change.get("confirmed_value", object()) != desired):
            conflicts[field] = {"google": actual, "workbench": desired, "reason": "shared_notes"}
        elif not same_value(field, actual, change["base"]):
            conflicts[field] = {"google": actual, "workbench": desired}
        elif field in NOTE_FIELDS:
            note_updates[field] = desired
        elif field in {"start", "end"}:
            if len(desired) == 10:
                payload[field] = {"date": desired}
            else:
                payload[field] = {"dateTime": desired}
                if date.get("timeZone"):
                    payload[field]["timeZone"] = date["timeZone"]
        elif field == "due":
            payload[field] = desired[:10] + "T00:00:00.000Z" if desired else None
        else:
            payload[field] = desired
    if conflicts.keys() & {"start", "end"}:
        for field in ("start", "end"):
            if field in payload:
                payload.pop(field)
                conflicts[field] = {"google": source["pending_fields"][field]["base"],
                                    "workbench": source["pending_fields"][field]["value"]}
    if note_updates:
        payload[notes_key] = patch_note_fields(notes, note_updates)
    if payload:
        etag = remote.get("etag")
        if not etag:
            raise ValueError("Google response did not contain a version")
        response = google_oauth.call(service, "PATCH", path, payload=payload, if_match=etag)
        if response.get("id") != source["item_id"]:
            raise ValueError("Google did not identify the updated item")
        if notes_key in payload and (response.get(notes_key) or "") != payload[notes_key]:
            raise ValueError("Google did not confirm the note update")
        for field, value in payload.items():
            if field in {"start", "end"}:
                def time_value(obj):
                    return (obj or {}).get("dateTime") or (obj or {}).get("date") or ""
                confirmed = same_value(field, time_value(value), time_value(response.get(field)))
            elif field == "due":
                confirmed = (response.get(field) or "")[:10] == (value or "")[:10]
            else:
                confirmed = (response.get(field) or "") == (value or "")
            if not confirmed:
                raise ValueError("Google did not confirm the updated field")
        remote = response
        acknowledged.extend(key for key in payload if key != notes_key)
        acknowledged.extend(note_updates)
    return remote, acknowledged, conflicts


def shared_event_notes(remote):
    return bool(remote.get("attendees") or remote.get("attendeesOmitted")
                or remote.get("visibility") == "public" or remote.get("accessRole") in {"writer", "reader"})


def write_source_fields(kind, item, container, edits, baseline, *, confirm_notes=False):
    task = kind == "task"
    names = {"title": "title" if task else "summary",
             "notes": "notes" if task else "description", "due_at": "due",
             "start_at": "start", "end_at": "end", "location": "location", "status": "status"}
    source = {"kind": kind, "item_id": item, "container_id": container}
    source["pending_fields"] = {
        names[field]: {"base": baseline.get(field, ""), "value": value}
        for field, value in edits.items()
    }
    if confirm_notes and "description" in source["pending_fields"]:
        change = source["pending_fields"]["description"]
        change["confirmed_value"] = change["value"]
    return apply_card_source_write(source)
