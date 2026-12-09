"""Google migration acceptance using a local, read-only Google API fixture."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import google_oauth
from google_import import ReadOnlyGoogleClient, import_google, last_google_import, run_saved_google_import
from store import Actor, Store


def event(id, day="01", rule=None):
    row = {"id": id, "summary": id, "start": {"date": f"2030-01-{day}"},
           "end": {"date": f"2030-01-{int(day) + 1:02}"}}
    if rule:
        row["recurrence"] = [f"RRULE:{rule}"]
    return row


class GoogleImportTest(unittest.TestCase):
    def test_retry_uses_saved_bundle_and_persists_its_report(self):
        bundle = {"client_id": "fixture-client", "client_secret": "fixture-secret",
                  "refresh_token": "fixture-refresh"}
        with temp_directory() as scratch:
            data_dir = Path(scratch)
            with (
                patch("google_import.TEST_MODE", False),
                patch.object(google_oauth, "credential", return_value=json.dumps(bundle)) as credential,
                patch.object(google_oauth, "_request_body", side_effect=[
                    b'{"access_token":"fixture-access"}', b'{"items":[]}', b'{"items":[]}',
                ]) as transport,
            ):
                report = run_saved_google_import(Store(data_dir), data_dir)
            self.assertEqual(report["errors"], [])
            self.assertEqual(last_google_import(data_dir), report)
            credential.assert_called_once_with("google:bundle")
            token, calendar, tasks = (call.args[0] for call in transport.call_args_list)
            self.assertEqual(token.get_method(), "POST")
            self.assertEqual(parse_qs(token.data.decode())["grant_type"], ["refresh_token"])
            self.assertEqual([calendar.get_method(), tasks.get_method()], ["GET", "GET"])
            self.assertEqual(calendar.get_header("Authorization"), "Bearer fixture-access")
            self.assertEqual(tasks.get_header("Authorization"), "Bearer fixture-access")

    def test_maps_sources_and_retries_without_duplicates_or_google_writes(self):
        requests = []
        failed = True
        cancelled = {"id": "cancelled", "recurringEventId": "with-exception", "status": "cancelled"}

        class Google(BaseHTTPRequestHandler):
            def respond(self):
                parsed = urlsplit(self.path)
                query = parse_qs(parsed.query)
                requests.append((self.command, parsed.path, query))
                pages = {
                    "/users/me/calendarList": [{"id": "a/b", "summary": "Shared"}],
                    "/users/@me/lists": [{"id": "tasks", "title": "Shared"}, {"id": "empty", "title": "Empty"}],
                    "/calendars/a%2Fb/events": [
                        event("daily", rule="FREQ=DAILY;UNTIL=20300105"),
                        event("weekly", rule="FREQ=WEEKLY;BYDAY=TU,TH;COUNT=3"),
                        event("monthly", rule="FREQ=MONTHLY;BYMONTHDAY=1"),
                        event("complex", rule="FREQ=MONTHLY;BYDAY=1TU;COUNT=2"),
                        event("with-exception", rule="FREQ=DAILY;COUNT=2"), cancelled,
                        event("legacy"),
                    ],
                    "/calendars/a%2Fb/events/complex/instances": [event("complex_1"), event("complex_2", "08")],
                    "/calendars/a%2Fb/events/with-exception/instances": [cancelled, event("kept", "02")],
                    "/lists/tasks/tasks": [{"id": "todo", "title": "Todo", "status": "completed",
                                           "due": "2030-01-02T00:00:00Z"},
                                          {"id": "undated", "title": "Undated"}],
                    "/lists/empty/tasks": [],
                }
                items = pages.get(parsed.path)
                ok = self.command == "GET" and items is not None and not (failed and parsed.path == "/lists/tasks/tasks")
                self.send_response(200 if ok else 503)
                self.end_headers()
                if ok:
                    if parsed.path.endswith("/events") and not query.get("pageToken"):
                        payload = {"items": items[:3], "nextPageToken": "next"}
                    else:
                        payload = {"items": items[3:] if query.get("pageToken") else items}
                    self.wfile.write(json.dumps(payload).encode())

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = respond

            def log_message(self, *_):
                pass

        with temp_directory() as scratch, ThreadingHTTPServer(("127.0.0.1", 0), Google) as server:
            base = f"http://127.0.0.1:{server.server_port}"
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(google_oauth.ROOTS, calendar=base, tasks=base):
                    store = Store(Path(scratch))
                    category, _ = store.create_category({"name": "Shared"}, Actor())
                    store.save_schedule_items([{"id": "existing", "kind": "event", "name": "Original",
                                                "start_at": "2030-01-01", "remote": {
                                                    "container_id": "a/b", "item_id": "legacy"}}])
                    client = ReadOnlyGoogleClient("fixture-access")
                    progress = []
                    first = import_google(store, client, progress.append)
                    self.assertEqual(len(first["errors"]), 1)
                    self.assertEqual((first["entries"], first["rules"], first["expanded"]), (6, 3, 3))
                    self.assertTrue(progress)
                    failed = False
                    second = import_google(store, client)
                    self.assertEqual(second["errors"], [])
                    self.assertEqual((second["calendars"], second["task_lists"], second["entries"]), (1, 2, 2))
                    third = import_google(store, client)
                    self.assertEqual(third["entries"], 0)
            finally:
                server.shutdown()
                thread.join()
            rows = {row["title"]: row for row in store.list_calendar_entries()}
            self.assertEqual(set(rows), {"Original", "daily", "weekly", "monthly", "complex_1",
                                         "complex_2", "kept", "Todo", "Undated"})
            self.assertEqual(rows["daily"]["recurrence"], {"frequency": "daily", "until": "2030-01-05"})
            self.assertEqual(rows["weekly"]["recurrence"], {"frequency": "weekly", "weekdays": [1, 3],
                                                           "until": "2030-01-08"})
            self.assertEqual(rows["monthly"]["recurrence"], {"frequency": "monthly", "month_day": 1})
            self.assertTrue(all(rows[name]["recurrence"] is None for name in ("complex_1", "complex_2", "kept")))
            self.assertEqual((rows["Todo"]["status"], rows["Todo"]["due_at"]), ("done", "2030-01-02"))
            self.assertEqual(rows["Undated"]["due_at"], "")
            self.assertTrue(all(row["category"] == category["id"] for name, row in rows.items()
                                if name != "Original"))
            self.assertEqual(sum(cat["name"] == "Shared" for cat in store.list_categories()), 1)
            self.assertIn("Empty", {cat["name"] for cat in store.list_categories()})
            self.assertEqual({method for method, _, _ in requests}, {"GET"})
            self.assertTrue(any(query.get("showHidden") == ["true"] for _, _, query in requests))


if __name__ == "__main__":
    unittest.main()
