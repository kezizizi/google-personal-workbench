# 10. MCP bindings write into each assistant's own config

> v2 (2026-12): Superseded by ADR-0023.

Status: accepted

The workbench exposes one stdio MCP server, and a Dispatch to an external assistant only gets its tools if that assistant's own config lists it. Asking the user to paste a snippet into every assistant was the alternative, but it fails silently: the snippet carries absolute paths, the workbench moves, and the assistant keeps starting a server that no longer exists. Settings now owns that write. For each assistant in the Agent Catalog with a known MCP config location, "本机工具与技能" offers one switch that adds or removes a single server entry and nothing else.

This is the first place the workbench writes outside its data directory, so the boundary is narrow on purpose. Only four assistants are bound, because only they have a documented config file: Codex reads TOML tables in `$CODEX_HOME/config.toml`, while Claude, Gemini CLI and Cursor read a `mcpServers` map in JSON. The entry is always named `personal-workbench`, its command, arguments and environment come from the one place the workbench already publishes them (`workbench_mcp.mcp_client_config`), and every other server, comment and ordering in the file is preserved. A file is backed up before each change, at most three backups are kept, and the original newline style survives the rewrite. Uninstalling removes only that entry and leaves an empty `mcpServers` map out rather than writing one.

An assistant whose config directory does not exist reports unavailable and shows the path it looked for; the workbench never creates a directory to make a switch clickable. The user's home directory is not treated as evidence of installation, because Claude's user config sits directly inside it. The write is refused in the isolated test instance, and the HTTP route requires an explicit boolean `enabled`, so a malformed body cannot install anything by omission.

Rejected: a shared registry the workbench maintains and every assistant reads (no such convention for stdio servers); a workbench-side proxy that fans out to the other MCP servers (adds a port and a process to a single-user local app, the same reason ADR 5 kept the built-in assistant in-process); editing configs behind a "run this script" button the user never sees (unverifiable, and a failure looks like a broken assistant).

Consequences: toggling a binding changes files outside the workbench, so the UI states which file a switch touches and what it will leave alone. A moved workbench or upgraded interpreter needs re-binding, which is why the settings panel also generates a paste-ready prompt from the live paths for assistants this panel cannot configure, including assistants running outside this workbench.
