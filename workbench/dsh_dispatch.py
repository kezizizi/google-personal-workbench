"""Launch the interactive DSH TUI with a one-time Workbench dispatch request."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main(request_path: Path) -> int:
    request = json.loads(request_path.read_text(encoding="utf-8"))
    launcher = shutil.which("dsh-tui")
    if not launcher:
        raise SystemExit("dsh-tui was not found on PATH")
    command = [launcher]
    if os.name == "nt":
        # Bypass the npm batch shim so cmd.exe cannot reinterpret prompt text.
        entry = Path(launcher).parent / "node_modules/@deepseek-harness-tui/dsh-tui/bin/dsh-tui.js"
        node = shutil.which("node.exe")
        if not node or not entry.is_file():
            raise SystemExit("Could not locate Node.js and the npm dsh-tui launcher")
        command = [node, str(entry)]

    with tempfile.TemporaryDirectory(prefix="workbench-dsh-") as directory:
        command += ["--backend", "dsh"]
        if request.get("model"):
            overlay = Path(directory) / "model.json"
            overlay.write_text(json.dumps([{
                "id": "agent-default-model",
                "config": {"provider": request.get("provider", ""), "model": request["model"]},
            }]), encoding="utf-8")
            command += ["--patch", str(overlay)]
        final_cmd = [*command, "--", request["prompt"]]
        if os.name == "nt":
            command_units = len(subprocess.list2cmdline(final_cmd).encode("utf-16-le")) // 2
            if command_units >= 32767:
                raise SystemExit("DSH prompt exceeds Windows command-line length limit")
        request_path.unlink(missing_ok=True)
        return subprocess.call(final_cmd)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
