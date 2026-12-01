# Contributing

## Requirements

- Python 3.10 or later.
- Windows is required for validating the Windows installer and DPAPI-specific
  behavior. The source server and its standard-library tests can run on other
  platforms.

## Run locally

From the repository root, start the local server with:

```powershell
python workbench/server.py
```

The default server address is `http://127.0.0.1:19065/`. Keep it bound to
loopback; do not expose it to a network.

## Tests and release validation

Build and test the source archive from the repository root:

```powershell
python scripts/package_release.py .\dist\source.zip
python workbench/tests/commercial_release_test.py .\dist\source.zip
python workbench/tests/private_profile_test.py
```

The private profile test also builds a source archive and checks imports from
its extracted `app/` tree.

For full Windows binary packaging and validation, use Python 3.10 or later and
the selected packager in the same environment:

```powershell
.\build_commercial_release.ps1 -Packager PyInstaller -Python C:\path\to\python.exe -OutputPath .\dist\commercial.zip
python workbench/tests/commercial_release_test.py .\dist\commercial.zip
```

Replace `PyInstaller` with `Nuitka` when validating the Nuitka build.
