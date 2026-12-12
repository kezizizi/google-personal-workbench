<div align="center">

<!-- TODO: 128px logo -->

# 个人工作台 Personal Workbench

**本地优先的个人行动看板：把微信消息、日程和 AI 助手串成「收件 → 行动卡 → 派单 → 核验」一条线，数据只存在你自己的电脑上。**

简体中文 | [English](README.en.md)

[![License](https://img.shields.io/github/license/kezizizi/personal-workbench)](LICENSE)
![Python 3.15](https://img.shields.io/badge/python-3.15-3776AB)
![Local first](https://img.shields.io/badge/data-local%20only-2E5E4E)
[![GitHub stars](https://img.shields.io/github/stars/kezizizi/personal-workbench?style=social)](https://github.com/kezizizi/personal-workbench/stargazers)

[快速上手](#30-秒上手) · [功能](#为什么用它) · [文档](#文档) · [参与开发](#参与开发)

</div>

![看板](docs/assets/screenshots/board.png)

## 它做什么

事情从四面八方来：群消息、随手记下的想法、日程。工作台把它们收进一个地方，变成可以推进的「行动卡」，必要时把步骤派给本机的 AI 助手去做，做完再回到你这里核验。

```mermaid
graph LR
  A[微信消息 / 粘贴文本] --> B[收件箱<br/>候选待确认]
  B --> C[行动卡<br/>目标 · 步骤图]
  B --> D[日历<br/>日程 · 待办]
  C --> E[派单<br/>Claude Code · Codex<br/>Antigravity · DeepSeek Harness]
  E --> F[结果回写<br/>待你核验]
  F --> C
  C --> G[每日简报]
  D --> G
```

## 为什么用它

- **一个收件箱接住所有待办来源。** 微信采集、粘贴的文本、助手提议都先进收件箱，你一步确认成日程、行动卡或追加到已有卡，不会自动乱建。
- **行动卡自带步骤图。** 每张卡有目标、完成标准和一张步骤有向图，步骤状态回写到卡片，打开就知道卡在哪一步。
- **把步骤直接派给本机 AI 助手。** 选中步骤，生成指令，发给 Claude Code、Codex、Antigravity 或 DeepSeek Harness 在本机运行，也可以交给 Orca；运行时间线、追问、回答助手提问都在派单工作台里。
- **数据不出你的电脑。** 所有卡片、日程、收件箱都在本地一个 SQLite 数据库里。默认离线，不需要任何账号；只有你主动开启模型功能时，请求才发往你自己配置的模型服务。

| 行动卡与步骤图 | 日历（含农历） | 收件箱 |
|---|---|---|
| ![行动卡](docs/assets/screenshots/card.png) | ![日历](docs/assets/screenshots/calendar.png) | ![收件箱](docs/assets/screenshots/inbox.png) |

### 适合谁

- 一个人同时推进很多件事，想要一张「此刻在做什么、卡在哪」的看板。
- 已经在用 Claude Code / Codex 之类的命令行助手，想把「交代任务」和「核验结果」放进同一个地方。
- 很多待办藏在微信群里，希望它们自动变成待确认的候选，而不是靠记忆。

### 不适合谁

- 需要多人协作、云端同步、手机 App 的团队：这是单人、本地的工具。
- 不在 Windows 上：源码服务可以跨平台运行，但安装包、凭据存储和微信采集目前只在 Windows 上验证。

## 30 秒上手

需要 [Node.js](https://nodejs.org/) 和 **Python 3.15**。

```bash
git clone https://github.com/kezizizi/personal-workbench.git
cd personal-workbench
npm ci && npm run build
python workbench/server.py
```

浏览器打开 <http://127.0.0.1:19065/>，就能建行动卡和日程。默认什么都不连：不读个人文件、不探测微信、不发外部请求。

<details>
<summary>更多运行选项</summary>

- Windows 上可以直接双击 `一键启动.bat`（需先完成上面的 `npm run build`）。
- 服务只监听本机回环地址，默认端口 19065。
- `WORKBENCH_DATA_DIR` 指定数据目录；源码运行默认用 `~/.personal-workbench`。
- 微信采集、模型、执行助手都在「设置」里开启；配置模板见 `config/` 下的 `*.example.json`。
- Windows 安装包：即将提供。

</details>

## 路线图

- [x] 本地 SQLite 存储，内置日历（含农历），无需任何账号
- [x] 统一收件箱：微信采集、文本解析、助手提议一处确认
- [x] 行动卡步骤图，派单给本机助手或 Orca，结果回写待核验
- [x] 新版界面：奶油暖黄主题，全站统一组件
- [ ] Windows 安装包与自动更新
- [ ] 自绘日期选择器、手机端日历体验
- [ ] 采集停滞时可取消

想要的功能可以在 [Issues](https://github.com/kezizizi/personal-workbench/issues) 里提。

## 文档

- [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md)：产品行为与验收标准
- [DEVELOPMENT.md](DEVELOPMENT.md)：架构、数据目录、命令与发布
- [docs/CODEMAP.md](docs/CODEMAP.md)：按页面的代码地图
- [DESIGN.md](DESIGN.md)、[STYLE.md](STYLE.md)：设计令牌与前端约定
- [GLOSSARY.md](GLOSSARY.md)、[docs/adr/](docs/adr/)：术语与架构决定
- [PRIVACY.md](PRIVACY.md)、[SECURITY.md](SECURITY.md)：隐私与安全

## 参与开发

新手可以从 [good first issue](https://github.com/kezizizi/personal-workbench/labels/good%20first%20issue) 开始。

```bash
git clone https://github.com/kezizizi/personal-workbench.git && cd personal-workbench
npm ci && npm run build
python workbench/tests/run_all.py   # Python 3.15
```

提交前请读 [CONTRIBUTING.md](CONTRIBUTING.md)。仓库不接受任何真实个人数据、本机路径或凭据（`privacy_scan_test.py` 会检查）。

## 许可

[Apache-2.0](LICENSE)。

本仓库原名 `google-personal-workbench`。自 v2.1 起项目不含任何 Google 代码，也不会连接 Google，与 Google 公司无关。
