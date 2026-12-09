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
        for name in ("workbench", "wechat", "tools"):
            template = json.loads((repo / "config" / f"{name}.example.json").read_text(encoding="utf-8"))
            assert template
        assert load_memory(root) == ""
        os.environ["PUBLIC_CONFIG_TEST_PATH"] = "expanded/location"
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

    print("PUBLIC_CONFIG_OK")


if __name__ == "__main__":
    run()
