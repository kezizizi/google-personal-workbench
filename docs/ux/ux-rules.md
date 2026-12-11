# 前端巡检与人工检查规则（UX Rules）

本文件记录前端重建期间由用户反馈或设计定稿沉淀的界面规则（见 `docs/ux/WORKFLOW.md` 第 11 节）。

| 编号 | 规则内容 | 检查方式 | 适用范围 |
|---|---|---|---|
| `UX-01` | **新版页面不得出现未定制样式的原生下拉框**：所有 `<select>` 必须应用统一下拉菜单样式（`DESIGN.md` §5.9：在 `@supports (appearance: base-select)` 下定制为圆角浮层、暖色阴影、悬停底色、选中项前打勾；不支持时优雅退回）。 | 人工检查（结合巡检截图目视确认展开态菜单样式）；可在 Chromium 巡检脚本中补充检测器：遍历可见 `<select>`，校验 `getComputedStyle(el).appearance === 'base-select'`。 | 所有新版页面及设计原型 |
