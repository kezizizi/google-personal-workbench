import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import identity_profile
from config_migration import migrate_legacy
from storage import atomic_write_json, load_json


class IdentityProfileTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(temp_directory()))
        self.path = root / "identity_profile.json"
        self.enterContext(patch.object(identity_profile, "_path", return_value=self.path))

    def test_new_profile_is_empty_even_with_unconfirmed_file(self):
        (self.path.parent / "USER_PROFILE.md").write_text("未确认示例", encoding="utf-8")
        self.assertEqual(identity_profile.read(), {"text": "", "revision": ""})
        self.assertEqual(identity_profile.prompt_text(), "尚未填写")

    def test_unconfirmed_file_is_not_a_migration_candidate(self):
        old = self.path.parent / "old"
        legacy = old / "00_profile" / "USER_PROFILE.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("未确认示例", encoding="utf-8")
        self.assertEqual(migrate_legacy(self.path.parent / "new", old, dry_run=True)["actions"], [])
        self.assertEqual(legacy.read_text(encoding="utf-8"), "未确认示例")

    def test_oversized_structured_profile_remains_intact_on_read_and_failed_save(self):
        old = {"profile": {"names": ["甲" * 300, "乙" * 300], "roles": [], "organizations": [],
                           "conversations": []}, "revision": "old"}
        atomic_write_json(self.path, old)
        state = identity_profile.read()
        self.assertGreater(len(state["text"]), 500)
        self.assertEqual(identity_profile.prompt_text(), state["text"])
        with self.assertRaisesRegex(ValueError, "500"):
            identity_profile.save(state["text"], state["revision"])
        self.assertEqual(load_json(self.path), old)

    def test_conversion_on_read_preserves_every_fact_and_writes_only_on_save(self):
        old = {"profile": {"names": ["示例甲", "小甲"], "roles": ["协调员"], "organizations": ["示例实验室"],
                           "conversations": [{"conversation": "实验组", "role": "负责确认时间"}]}, "revision": "old"}
        atomic_write_json(self.path, old)
        state = identity_profile.read()
        self.assertEqual(state["revision"], "old")
        self.assertEqual(load_json(self.path), old)
        text = state["text"]
        self.assertIn("称呼与别名：示例甲、小甲", text)
        for fact in ("示例甲", "小甲", "协调员", "示例实验室", "实验组", "负责确认时间"):
            self.assertIn(fact, text)
        self.assertEqual(identity_profile.prompt_text(), text)
        saved = identity_profile.save(text, state["revision"])
        self.assertEqual(load_json(self.path), saved)
        self.assertEqual(identity_profile.prompt_text(), text)
        self.assertNotEqual(saved["revision"], "old")

    def test_length_and_revision_are_checked_before_writing(self):
        with self.assertRaisesRegex(ValueError, "500"):
            identity_profile.save("甲" * 501, "")
        self.assertFalse(self.path.exists())
        saved = identity_profile.save("甲" * 500, "")
        with self.assertRaises(identity_profile.ProfileConflict):
            identity_profile.save("", "")
        self.assertEqual(identity_profile.read(), saved)


if __name__ == "__main__":
    unittest.main()
