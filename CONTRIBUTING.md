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

Open the loopback address printed at startup. The portable profile selects an
available port by default. See [DEVELOPMENT.md](DEVELOPMENT.md) for repository
workflows and isolated test instances.

## Tests and release validation

Build the frontend before packaging a release. To install the locked frontend
dependencies, build the frontend, and package the source archive in one step,
run `.\build_release.ps1 -OutputPath .\dist\source.zip` from the repository root.
For a manual build and validation, run the following commands:

```powershell
npm ci
npm run build
python scripts/package_release.py .\dist\source.zip
python workbench/tests/release_acceptance_test.py .\dist\source.zip
python workbench/tests/private_profile_test.py
```

The private profile test also builds a source archive and checks imports from
its extracted `app/` tree.

For full Windows binary packaging and validation, use Python 3.10 or later and
the selected packager in the same environment:

```powershell
.\build_compiled_release.ps1 -Packager PyInstaller -Python C:\path\to\python.exe -OutputPath .\dist\compiled.zip
python workbench/tests/release_acceptance_test.py .\dist\compiled.zip
```

Replace `PyInstaller` with `Nuitka` when validating the Nuitka build.
