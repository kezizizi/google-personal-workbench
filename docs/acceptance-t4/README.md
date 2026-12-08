# T4 React 检查更新与派单历史验收

对应 [工单 #20](https://github.com/kezizizi/google-personal-workbench/issues/20) 和 [父规格 #11](https://github.com/kezizizi/google-personal-workbench/issues/11)。评审基线为集成分支提交 `6f95584`。

| 验收项 | 结果与证据 |
| --- | --- |
| 设置中的版本检查 | 「时区与更新」显示当前版本、无更新或可用版本，并可主动下载和校验。下载成功后提示重启以应用。隔离后端真实返回无更新，浏览器固定响应验证了有更新、`{stage: true}` 请求和下载校验完成。另行注入 HTTP 400，桌面和窄屏均显示中文错误。 |
| 卡片派单历史、日志和状态 | 卡片工作区读取该卡历史。展开 Orca 记录后显示派单终稿、后端返回的「已启动」和会话标识。本机 CLI 记录显示完成状态的执行输出和退出码。两类记录均来自隔离后端中的合成数据。切换到另一张卡可见空态。 |
| Python Playwright | Edge Chromium，1440×960 和 390×844。两个尺寸的正常流程均为 Console / PageError 0、HTTP 4xx/5xx 0、无横向溢出。另行注入的 HTTP 400 每个尺寸各一次。窄屏长日志可用键盘滚到末尾。 |
| 构建与回归 | `npm run typecheck` 和 `npm run build` 通过。Python 3.12 下 `python workbench/tests/run_all.py` 通过 36/36，包含路由快照、Orca 回归、Smoke 和新增浏览器验收。Vite 仍提示主包超过 500 kB。 |

截图：[设置桌面](update-1440.png)、[设置窄屏](update-390.png)、[派单历史桌面](history-1440.png)、[派单历史窄屏](history-390.png)。

复验命令：

```powershell
npm run typecheck
npm run build
python workbench/tests/t4_browser_test.py --artifacts docs/acceptance-t4
python workbench/tests/run_all.py
```

本人先在旧构建运行两个浏览器用例。更新用例未出现明确的无更新结果，历史用例缺少入口。改动后两个用例均通过。

## 双轴自审

- **Standards**：复用类型化请求、按钮、提示和样式 token。设置文件只接入独立更新组件，给 T3 保留其余设置区域。无依赖、后端和路由快照改动。未发现阻断项。
- **Spec**：逐项核对 #20 的版本检查、中文错误、派单历史、日志及状态。历史和状态分别使用既有 GET，`POST /api/dispatch/log` 是旧版写入接口。React 既有发送路径已写入历史，本次没有重复写入。Orca 的状态沿用原接口，只反映启动回执。未发现工单漏项。

独立截图评审指出设置更新区辨识度偏低、桌面日志按钮离记录过远、窄屏日志底部切行。已增加「软件更新」区块标题，将日志按钮移近对应记录，并按完整行设置日志显示高度，复拍四张截图。

预览为 [隔离测试实例](http://127.0.0.1:28120/#/card/T4-ACCEPTANCE?dispatch)，数据在该 worktree 的 `.workbench-test/28120`。浏览器验收没有下载真实发布包、重启应用更新或启动真实 Orca 任务。分支留待协调者集成。
