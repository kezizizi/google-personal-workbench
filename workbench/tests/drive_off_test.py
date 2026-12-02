"""Drive OFF blocks upload and pull adapters while leaving local files untouched."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import google_sync


class DriveOffTest(unittest.TestCase):
    def test_drive_adapter_noops_do_not_change_local_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = root / "ACTIVE_PROJECTS.json"
            payload.write_text('{"projects":[]}', encoding="utf-8")
            before = payload.read_bytes()
            with (patch.object(google_sync, "DRIVE_ENABLED", False),
                  patch.object(google_sync, "TEST_MODE", False),
                  patch.object(google_sync, "get_gdrive_bin") as drive):
                google_sync.sync_projects_to_drive_async(debounce_sec=0)
                self.assertFalse(google_sync.sync_card_attachments_to_drive_async({"id": "CARD-1"}))
                google_sync.sync_handoff_file_to_drive_async(payload)
                drive.assert_not_called()
            self.assertEqual(payload.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
