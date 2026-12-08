"""Public config templates, validation, expansion, and migration contract."""
import json
import os
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import ConfigError, DEFAULTS, load_config, load_memory
from config_migration import migrate_legacy


def run():
    with tempfile.TemporaryDirectory(prefix="public-config-") as temporary:
        # Windows runners can expose TEMP through an 8.3 alias.
        root = Path(temporary).resolve()
        repo = Path(__file__).resolve().parents[2]
        for name, default in DEFAULTS.items():
            assert load_config(root, name) == default
            assert (root / "config" / name).is_file()
        for name in ("workbench", "google", "wechat", "tools"):
            template = json.loads((repo / "config" / f"{name}.example.json").read_text(encoding="utf-8"))
            assert template
        assert load_memory(root) == ""
        os.environ["PUBLIC_CONFIG_TEST_PATH"] = "expanded/location"
        (root / "config" / "google.json").write_text(
            json.dumps({"skills_dir": "$PUBLIC_CONFIG_TEST_PATH"}), encoding="utf-8")
        assert load_config(root, "google.json")["skills_dir"] == str(root / "expanded" / "location")
        (root / "config" / "tools.json").write_text(
            json.dumps({"workspace_root": "~/public-config-workspace"}), encoding="utf-8")
        assert load_config(root, "tools.json")["workspace_root"].endswith("public-config-workspace")
        for value in ("", "   ", ".", "/external", "Q:drive-relative", "chat/../sibling", "chat:stream"):
            (root / "config" / "wechat.json").write_text(
                json.dumps({"protected_subtrees": [value]}), encoding="utf-8")
            try:
                load_config(root, "wechat.json")
            except ConfigError as exc:
                assert "protected_subtrees" in str(exc)
            else:
                raise AssertionError(f"invalid protected subtree accepted: {value!r}")
        (root / "config" / "workbench.json").write_text('{"port": "bad"}', encoding="utf-8")
        try:
            load_config(root, "workbench.json")
        except ConfigError as exc:
            assert "port" in str(exc)
        else:
            raise AssertionError("invalid config accepted")

        source = root / "legacy"
        (source / "01_state").mkdir(parents=True)
        (source / "01_state" / "ACTIVE_PROJECTS.json").write_text("{}", encoding="utf-8")
        dry = migrate_legacy(root / "migrated", source, dry_run=True)
        assert dry["actions"] and not (root / "migrated" / "01_state").exists()
        applied = migrate_legacy(root / "migrated", source)
        assert applied["changed"]
        again = migrate_legacy(root / "migrated", source)
        assert again["actions"] == []
        assert (root / "migrated" / "01_state" / "ACTIVE_PROJECTS.json").read_text() == "{}"

        # A legacy google_config.json must migrate into a schema-valid google.json
        # that still loads, and must not turn Google on by itself.
        legacy_google = root / "legacy-google"
        (legacy_google / "config").mkdir(parents=True)
        (legacy_google / "config" / "google_config.json").write_text(json.dumps({
            "calendars": [{"id": "cal-1", "name": "工作", "color": "#2563EB"}],
            "task_lists": {"我的任务": "list-1"},
            "source_category_map": {"工作": "work"},
            "drive_ids": {"workbench_root": "drive-root"},
            "tools": {}, "skills_dir": "",
        }), encoding="utf-8")
        google_target = root / "migrated-google"
        google_report = migrate_legacy(google_target, legacy_google)
        assert google_report["changed"] and google_report["failures"] == []
        migrated_google = load_config(google_target, "google.json")
        assert migrated_google["enabled"] is False
        assert migrated_google["calendar"] == {"enabled": False, "id": "cal-1"}
        assert migrated_google["tasks"]["id"] == "list-1"
        assert migrated_google["drive"]["id"] == "drive-root"

        # An unparseable legacy file must degrade to the empty default, never
        # leaving an unloadable config that would block startup.
        broken = root / "legacy-broken"
        (broken / "config").mkdir(parents=True)
        (broken / "config" / "google_config.json").write_text('{"calendars": "not-a-list"}', encoding="utf-8")
        broken_target = root / "migrated-broken"
        broken_report = migrate_legacy(broken_target, broken)
        assert broken_report["failures"]
        assert load_config(broken_target, "google.json") == DEFAULTS["google.json"]
        assert load_config(broken_target, "google.json")["enabled"] is False
    print("PUBLIC_CONFIG_OK")


if __name__ == "__main__":
    run()
