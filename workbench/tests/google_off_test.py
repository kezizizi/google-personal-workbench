"""Google OFF keeps local schedule writes available and makes no Google calls."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config
import google_oauth
import google_sync
import server
from split_patch import patch_server  # noqa: E402


class GoogleOffTest(unittest.TestCase):
    def test_service_switches_gate_every_outbound_helper(self):
        """§4.1 row 2: master switch on, all three service switches off."""
        kernel = {"enabled": True,
                  "calendar": {"enabled": False, "id": ""},
                  "tasks": {"enabled": False, "id": ""},
                  "drive": {"enabled": False, "id": ""}}
        with patch.object(config, "GOOGLE_ENABLED", True), \
                patch.object(config, "DRIVE_ENABLED", False), \
                patch.object(config, "GOOGLE_KERNEL_CONFIG", kernel), \
                patch.object(config, "GOOGLE_CONFIG_ERROR", ""), \
                patch.object(google_sync, "GOOGLE_ENABLED", True), \
                patch.object(google_sync, "run_cmd") as run_cmd:
            self.assertFalse(config.google_service_enabled("calendar"))
            self.assertFalse(config.google_service_enabled("tasks"))
            self.assertFalse(config.google_service_enabled("drive"))
            self.assertIsNone(config.get_gcalendar_bin())
            self.assertFalse(config.google_tasks_available())
            events, task_data, warnings = google_sync.fetch_google_data(force=True)
        self.assertEqual((events, task_data["items"], warnings), ([], [], []))
        run_cmd.assert_not_called()

    def test_google_adapter_short_circuits_and_local_schedule_crud_remains(self):
        with tempfile.TemporaryDirectory() as temporary:
            schedule_file = Path(temporary) / "local_schedules.json"
            project_file = Path(temporary) / "ACTIVE_PROJECTS.json"
            project_file.write_text('{"projects":[]}', encoding="utf-8")
            with (patch.object(google_sync, "GOOGLE_ENABLED", False),
                  patch.object(google_sync, "get_gcalendar_bin") as calendar,
                  patch.object(google_sync, "google_tasks_available") as tasks,
                  patch.object(google_oauth, "form") as oauth,
                  patch_server("LOCAL_SCHEDULES_JSON", schedule_file),
                  patch_server("PROJECTS_JSON", project_file)):
                events, task_data, warnings = google_sync.fetch_google_data(force=True)
                self.assertEqual((events, task_data["items"], warnings), ([], [], []))
                calendar.assert_not_called()
                tasks.assert_not_called()
                oauth.assert_not_called()

                handler = object.__new__(server.WorkbenchHandler)
                responses = []
                handler.send_json = lambda status, payload: responses.append((status, payload))
                handler.handle_local_schedule_upsert({"action": "create", "id": "OFFLINE-1",
                    "kind": "event", "name": "Local fixture", "start_at": "2032-03-04T09:00",
                    "end_at": "2032-03-04T10:00"})
                self.assertEqual(responses[-1][0], 200)
                self.assertEqual(server.load_local_schedules()[0]["id"], "OFFLINE-1")
                handler.handle_local_schedule_upsert({"action": "update", "id": "OFFLINE-1",
                                                       "name": "Updated fixture"})
                self.assertEqual(server.load_local_schedules()[0]["name"], "Updated fixture")
                handler.handle_local_schedule_upsert({"action": "delete", "id": "OFFLINE-1"})
                self.assertEqual(server.load_local_schedules(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
