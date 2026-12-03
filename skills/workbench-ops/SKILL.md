---
name: workbench-ops
description: 在个人工作台里新建、更新事务卡，按四段式写入背景、目标、进展与卡点，并通过本机接口回写进度。适用于任何需要把任务同步到工作台卡片或读取当前卡片状态的场景。
---

# 个人工作台事务操作 Skill

本 Skill 只依赖本机工作台提供的 HTTP 接口。启动器会在安装目录的 `data/.env` 写入实际端口，请先读取 `WORKBENCH_PORT`，下文用 `PORT` 表示该端口。

## 何时使用

- 需要把一段消息、邮件或会议通知整理成工作台事务卡。
- 需要更新已有事务卡的进展、下一步或卡点。
- 需要读取当前工作台卡片与未来日程，用来判断优先级。

## 四段式卡片结构

每张卡片固定四段，写回时保持纯文本与中文：

- `[背景]`：这件事从哪里来，为什么现在要做。
- `[目标]`：完成后可验收的结果，一句话说清。
- `[进展]`：已经完成的动作，按时间倒序追加。
- `[卡点]`：当前阻塞与需要谁决策，没有就写无。

不要写空话，不要堆砌过程描述，不要让卡片变成日记。

## 接口

基础地址：`http://127.0.0.1:PORT`

> **安全头与 CSRF 令牌**：所有 `POST` 请求必须携带 `Content-Type: application/json` 与 `X-CSRF-Token`。先请求 `GET http://127.0.0.1:PORT/` 从 `<meta name="workbench-csrf" content="...">` 提取本次进程令牌后再发起写回。

### 读取总览

`GET /api/overview?local_only=1`

返回 `projects`、`categories`、`calendar_events` 与 `tasks`。用卡片 `id` 判断是否已存在，不要重复建卡。

### 新建卡片

`POST /api/projects/upsert`

```json
{
  "action": "create",
  "name": "事项名称",
  "category": "work",
  "background": "背景",
  "goal": "目标",
  "owners": ["用户"],
  "deadline_at": "2030-01-01"
}
```

`category` 取自总览里的分类 `id`；`deadline_at` 用 `YYYY-MM-DD`。

### 更新卡片

`POST /api/projects/upsert`

```json
{
  "action": "update",
  "id": "卡片ID",
  "actor": "agent",
  "add_progress": "本次进展",
  "next_actions": ["下一步"],
  "blockers": ["卡点"],
  "status": "needs_verification"
}
```

局部步骤派单时，可改传 `node_updates: [{"id": "节点ID", "status": "done", "blocker": ""}]` 只更新指定步骤，避免误改卡片上其他未派发步骤。写入后再次读取总览确认结果。

> 单个行动步骤标题应控制在 60 字以内，优先使用精炼动宾短语，前端节点将按文字量自动伸缩；节点宽度 `w` 允许 180–360。

### 写回要求

- Agent 完成后把卡片状态设为 `needs_verification`，不要直接设为 `done` 或 `archived`，结束状态留给用户验收。
- 只在卡片原有内容上追加，不删除用户已写的背景、目标与进展。
- 接口失败时保留本次产出并在回复里说明，不要静默丢弃。

## 安全与边界

- 只访问 `127.0.0.1` 的本机接口，不向外部地址发送卡片内容。
- 不读取与本次任务无关的文件或聊天记录。
- 不修改用户未授权的卡片，不批量改状态。
- 端口以启动器写入的值为准，不要硬编码固定端口。

## 回复格式

完成后用三句话回复：

1. 本次做了什么。
2. 写回了哪张卡片的哪条进展。
3. 还剩什么需要用户确认。
