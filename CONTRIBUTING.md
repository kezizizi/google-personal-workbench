# Contributing

## Requirements

- Python 3.15 or later. Run the regression suite with Python 3.15, as CI does.
- Windows is required for validating the Windows installer and DPAPI-specific
  behavior. The source server and its standard-library tests can run on other
  platforms.

## Run locally

From the repository root, start the local server with:

```powershell
python workbench/server.py
```

Open the loopback address printed at startup. A source checkout uses `19065`; a packaged installation picks a free port on first run. The interface is the React build in `workbench/static/dist`, so run `npm ci && npm run build` first if you have not built it. See [DEVELOPMENT.md](DEVELOPMENT.md) for repository
workflows and isolated test instances.

## Tests and release validation

统一回归命令是 `python workbench/tests/run_all.py`，请使用 Python 3.15。首次运行前安装锁定的前端依赖（`npm ci`）和项目已有的 Playwright（`python -m pip install playwright`），并用 `python -m playwright install chromium` 准备浏览器。

运行器构建 React，并逐个执行 `workbench/tests/*_test.py`，包括 Orca 派单回归。它给子进程设置测试模式和 UTF-8，并让回环请求绕过代理。账号切换单独使用生产语义和临时数据目录，供应商调用由测试替身接管。发行包验收接收当次生成的源码 ZIP。Smoke 和浏览器测试各自启动隔离实例并在退出时关闭。浏览器脚本对隔离实例驱动 React 界面；根路径只提供 React 构建产物，未构建时返回中文构建提示页（`react_entry_test.py`），React 首屏和设置 API 由 `default_profile_test.py` 验收。

路由快照 `workbench/tests/api_routes.snapshot` 记录显式 HTTP、WebSocket 路由及动态路径模板。`GET /{static-file}` 表示静态文件入口，`POST /api/setup/{subpath}/{step}` 表示现有设置入口按最后一段分发的兼容路径。`api_routes_test.py` 从 `server.py` 的显式路由表提取清单并与快照比对；任何有意的路由变更都必须同步更新快照并说明理由。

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

For full Windows binary packaging and validation, use Python 3.15 or later and
the selected packager in the same environment:

```powershell
.\build_compiled_release.ps1 -Packager PyInstaller -Python C:\path\to\python.exe -OutputPath .\dist\compiled.zip
python workbench/tests/release_acceptance_test.py .\dist\compiled.zip
```

Replace `PyInstaller` with `Nuitka` when validating the Nuitka build.
