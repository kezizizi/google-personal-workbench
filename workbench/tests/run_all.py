"""Build React and run every backend and acceptance script under Python 3.15."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

from live_server import isolated_test_port
from workspace_temp import temp_directory

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]


def main():
    if sys.version_info[:2] != (3, 15):
        raise SystemExit("Run this suite with Python 3.15.")
    tests = sorted(TESTS.glob("*_test.py"))
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise SystemExit("npm is required to build the React fixtures.")
    env = {key: value for key, value in os.environ.items() if not key.startswith("WORKBENCH_")}
    env.update(
        WORKBENCH_MODE="test",
        PYTHONUTF8="1",
        NO_PROXY=",".join(filter(None, [env.get("no_proxy") or env.get("NO_PROXY"), "127.0.0.1", "localhost"])),
    )
    if os.name != "nt":
        env["no_proxy"] = env["NO_PROXY"]
    subprocess.run([npm, "run", "build"], cwd=ROOT, env=env, check=True)
    subprocess.run([npm, "test"], cwd=ROOT, env=env, check=True)

    failed = []
    for test in tests:
        print(f"==> {test.name}", flush=True)
        with temp_directory() as scratch, isolated_test_port() as (port, _data_dir):
            scratch = Path(scratch)
            test_env = {**env, "WORKBENCH_PORT": str(port), "WORKBENCH_DATA_DIR": str(scratch / "data")}
            command = [sys.executable, str(test)]
            if test.name == "assistant_account_switch_test.py":
                # The real account-switch path is disabled in test mode. Providers are stubbed.
                test_env["WORKBENCH_MODE"] = "production"
            elif test.name == "release_acceptance_test.py":
                # Supply a newly built portable archive, as the standalone acceptance test requires.
                package = scratch / "source.zip"
                build = subprocess.run([sys.executable, "scripts/package_release.py", str(package)],
                                       cwd=ROOT, env=test_env)
                if build.returncode:
                    failed.append(test.name)
                    print(f"FAIL {test.name} (packaging exit {build.returncode})", flush=True)
                    continue
                command.append(str(package))
            result = subprocess.run(command, cwd=ROOT, env=test_env)
        if result.returncode:
            failed.append(test.name)
            print(f"FAIL {test.name} (exit {result.returncode})", flush=True)
        else:
            print(f"PASS {test.name}", flush=True)

    print(f"BACKEND_TESTS {len(tests) - len(failed)}/{len(tests)} passed", flush=True)
    if failed:
        print("Failed files: " + ", ".join(failed), flush=True)
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
