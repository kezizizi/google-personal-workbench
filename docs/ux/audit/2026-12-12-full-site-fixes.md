# 全站巡检修复结果（工单 #147）

依据 `2026-12-12-full-site.md` 中「越界：否」的条目；越界条目留在 `held-for-final.md`，本票未动。
复测命令：`py -3.15 workbench/patrol.py --base-url <合成实例> --versions next --out-dir <输出目录>`（合成数据实例，全新数据目录；按页分四路并行跑，共 105 个状态 × 桌面与手机）。
截图在复测输出目录的 `states/<状态编号>/{desktop,mobile}/screenshot.png`（不入库）。

## 前后数字

| 项目 | 修前 | 修后 |
|---|---|---|
| 覆盖状态 | 105 | 105（全部可到达） |
| 检测器合计 | 147 | 77 |
| `unexplained_disabled_control` | 64 | 0 |
| `internal_token_leak` | 8 | 6（余下为诊断页原始时间与十六进制串，已在 held-for-final） |
| `duplicate_or_similar_text` | 10 | 10（含同秒重复动态，已在 held-for-final；其余是收件箱与归档里相近的文字） |
| `oversized_panel` | 50 | 46（已在 held-for-final；两轮复测在 46 至 48 之间浮动，取决于加载时机） |
| `console_or_network_error` | 12 | 12（全是有意构造的 500、403、404 桩；检测器已忽略页面切换时浏览器主动取消的请求 `net::ERR_ABORTED`） |
| `scrollable_textarea_overflow` | 3 | 3 |
| axe 合计 | 182 项 | 0 |
| `label-content-name-mismatch` | 199 节点 | 0 |
| `landmark-unique` | 30 | 0 |
| `page-has-heading-one` | 14 | 0 |
| `color-contrast` | 4 | 0 |
| `scrollable-region-focusable` | 3 | 0 |
| `heading-order` | 2 | 0 |

## 已修

- 第 1 条：`#/dispatch/<卡片编号>` 没有运行时，显示「这张卡还没有派单」加「去行动卡派单」；卡不存在显示「没有找到这张行动卡」。
- 第 2 条（中文映射）：动态里的事件类型与来源代号全部中文，未知退回「系统记录」。同秒合并未做。
- 第 4 条：侧栏「收件箱」与命令面板按钮的可访问名称以可见文字开头；看板卡片菜单禁用项同理。
- 第 5 条：行动图与派单两个地标不同名；行动卡页加 `sr-only` 的 `h1`；设置页重复地标去重；采集范围助手标题层级修正。
- 第 6 条：禁用控件统一为「禁用控件 + 同一行短提示 + `aria-describedby`」；设置页表单行自动关联提示；「复制」写原因。
- 第 8 条：收件箱空状态为一句说明加「导入」按钮。
- 第 9 条：首次设置向导打开时焦点在「开始配置」。
- 第 10 条：派单页状态小字与技能说明对比度达标。
- 第 11 条（不越界部分）：诊断事件详情滚动区可聚焦并有名称。
- 第 12 条：检测器对「详情」内路径加白名单。
- 巡检脚本：`optional` 步骤走正常分发只吞失败；未能到达的状态不再计为零问题；`next_only` 状态在非 next 模式被点名时明确提示；检测器忽略折叠区内不可见的控件，并忽略被浏览器主动取消的请求；「详情」白名单匹配所有标题含「详情」的折叠区（含「查看详情」）。
