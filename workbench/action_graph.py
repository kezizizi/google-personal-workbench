"""Action graph normalization, projection, and legacy list input."""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional, Tuple
import workbench_runtime

try:  # 允许单独复用本模块（无 config 时退化为不过滤）
    from config import ALLOWED_AGENTS
except Exception:  # pragma: no cover
    ALLOWED_AGENTS = []

VALID_OWNERS = ("agent", "human")
MAX_NODE_AGENTS = 5
MAX_AGENT_NAME_LENGTH = 40
_AGENT_CANON = {name.lower(): name for name in ALLOWED_AGENTS}


def _clean_agents(raw: Any) -> List[str]:
    """清洗每个步骤指定的 Agent 名单：去空、去重、限长。

    目录内的名字归一成规范名；目录外的名字（旧卡片里已被移除的助手，如 Cursor）
    保留原始文本，让旧卡仍显示当时的指派，而不是在读取时被静默丢弃。
    """
    out: List[str] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        name = str(item or "").strip()
        if not name or len(name) > MAX_AGENT_NAME_LENGTH or any(ord(char) < 32 for char in name):
            continue
        canonical = _AGENT_CANON.get(name.lower(), name) if _AGENT_CANON else name
        if canonical not in out:
            out.append(canonical)
    return out[:MAX_NODE_AGENTS]
VALID_NODE_STATUSES = ("todo", "in_progress", "done")
VALID_EDGE_STYLES = ("arrow", "dashed", "bi_arrow", "line")
# Node width is a layout hint: 180 is the narrowest readable card and 360 the
# widest before the canvas starts wasting horizontal space. Frontend nodes grow
# with their text length inside this range.
MIN_NODE_WIDTH = 180
MAX_NODE_WIDTH = 360
DEFAULT_NODE_WIDTH = 216
# A single action-step title should stay a crisp verb-object phrase. Longer
# text is preserved, never truncated, but clients and Skills should stay <=60.
SUGGESTED_NODE_TEXT_LENGTH = 60
# Compatibility alias for callers that describe the same budget as a hard limit.
MAX_NODE_TEXT_LENGTH = SUGGESTED_NODE_TEXT_LENGTH


def node_text_within_recommendation(text: str) -> bool:
    """Whether a node title fits the recommended single-line 60-character budget."""
    return len(str(text or "").strip()) <= SUGGESTED_NODE_TEXT_LENGTH


def _clean_list(items: Optional[List[str]]) -> List[str]:
    if not isinstance(items, list):
        return []
    return list(dict.fromkeys(str(x).strip() for x in (items or []) if str(x).strip() and str(x).strip() not in {"暂无", "无"}))


def materialize_graph_from_legacy(next_actions: List[str], blockers: List[str], updated_at: str = "") -> Dict[str, Any]:
    actions = _clean_list(next_actions)
    blocker_items = _clean_list(blockers)
    nodes = [
        {"id": f"n_{i + 1}", "text": text, "owner": "agent", "status": "todo",
         "blocker": "" if actions else text, "agents": [], "x": 28 + (i % 3) * 256,
         "y": 28 + (i // 3) * 128, "w": DEFAULT_NODE_WIDTH, "updated_at": updated_at}
        for i, text in enumerate(actions or blocker_items)
    ]
    if actions:
        by_text = {node["text"]: node for node in nodes}
        for blocker in blocker_items:
            node = by_text.get(blocker, nodes[0])
            node["blocker"] = "；".join(filter(None, [node["blocker"], blocker]))
    edges = [{"id": "e_%d" % (i + 1), "from": nodes[i]["id"], "to": nodes[i + 1]["id"], "style": "arrow", "label": ""} for i in range(len(nodes) - 1)]
    return {"version": 1, "updated_at": updated_at, "nodes": nodes, "edges": edges}


def _keep_revision(raw: Dict[str, Any], clean: Dict[str, Any]) -> Dict[str, Any]:
    """Carry the Store's per-record revision through normalization."""
    revision = raw.get("revision")
    if isinstance(revision, int) and not isinstance(revision, bool) and revision > 0:
        clean["revision"] = revision
    return clean


def normalize_action_graph(
    raw_graph: Any,
    fallback_next_actions: Optional[List[str]] = None,
    fallback_blockers: Optional[List[str]] = None,
    *,
    legacy_next: Optional[List[str]] = None,
    legacy_blockers: Optional[List[str]] = None,
    allow_empty_graph: bool = False,
) -> Dict[str, Any]:
    next_actions = fallback_next_actions if legacy_next is None else legacy_next
    blockers = fallback_blockers if legacy_blockers is None else legacy_blockers
    if not isinstance(raw_graph, dict) or not isinstance(raw_graph.get("nodes"), list):
        return materialize_graph_from_legacy(next_actions or [], blockers or [])
    stamp = str(raw_graph.get("updated_at") or "")
    nodes: List[Dict[str, Any]] = []
    ids = set()
    for i, raw in enumerate(raw_graph["nodes"]):
        if not isinstance(raw, dict) or not isinstance(raw.get("text"), str):
            continue
        text = raw["text"].strip()
        if not text:
            continue
        nid = str(raw.get("id") or "").strip() or "n_%d" % (i + 1)
        base, suffix = nid, 2
        while nid in ids:
            nid = "%s_%d" % (base, suffix)
            suffix += 1
        ids.add(nid)
        blocker = str(raw.get("blocker") or "").strip()
        if blocker in {"暂无", "无"}:
            blocker = ""
        try:
            x = max(12, int(round(float(raw.get("x", 28)))))
            y = max(12, int(round(float(raw.get("y", 28)))))
            w = max(MIN_NODE_WIDTH, min(MAX_NODE_WIDTH, int(round(float(raw.get("w") or DEFAULT_NODE_WIDTH)))))
        except (TypeError, ValueError, OverflowError):
            x, y, w = 28, 28, DEFAULT_NODE_WIDTH
        owner = raw.get("owner") if raw.get("owner") in VALID_OWNERS else "agent"
        status = raw.get("status") if raw.get("status") in VALID_NODE_STATUSES else "todo"
        agents = _clean_agents(raw.get("agents")) if owner == "agent" else []
        node = {"id": nid, "text": text, "owner": owner, "status": status, "blocker": blocker, "agents": agents, "x": x, "y": y, "w": w, "updated_at": str(raw.get("updated_at") or stamp)}
        nodes.append(_keep_revision(raw, node))
    if not nodes and allow_empty_graph is not True and raw_graph.get("allow_empty_graph") is not True:
        return materialize_graph_from_legacy(next_actions or [], blockers or [], stamp)
    edges: List[Dict[str, Any]] = []
    raw_edges = raw_graph.get("edges")
    edge_ids, pairs = set(), set()
    for i, raw in enumerate(raw_edges if isinstance(raw_edges, list) else []):
        if not isinstance(raw, dict):
            continue
        src, dst = str(raw.get("from") or ""), str(raw.get("to") or "")
        style = raw.get("style") if raw.get("style") in VALID_EDGE_STYLES else "arrow"
        pair = (src, dst, style)
        if src not in ids or dst not in ids or src == dst or pair in pairs:
            continue
        pairs.add(pair)
        eid = str(raw.get("id") or "").strip() or "e_%d" % (i + 1)
        base, suffix = eid, 2
        while eid in edge_ids:
            eid = "%s_%d" % (base, suffix)
            suffix += 1
        edge_ids.add(eid)
        edges.append(_keep_revision(raw, {"id": eid, "from": src, "to": dst, "style": style, "label": str(raw.get("label") or "")[:32]}))
    return {"version": 1, "updated_at": stamp, "nodes": nodes, "edges": edges}


def _ordered_nodes(graph: Dict[str, Any]) -> List[Dict[str, Any]]:
    nodes = list(graph.get("nodes") or [])
    index = {n["id"]: i for i, n in enumerate(nodes)}
    incoming = {n["id"]: 0 for n in nodes}
    outgoing = {n["id"]: [] for n in nodes}
    for edge in graph.get("edges") or []:
        if edge.get("style") in {"arrow", "dashed"} and edge.get("from") in incoming and edge.get("to") in incoming:
            outgoing[edge["from"]].append(edge["to"])
            incoming[edge["to"]] += 1
    key = lambda n: (int(n.get("y", 0)) // 60, int(n.get("x", 0)), index[n["id"]])
    ready = sorted((n for n in nodes if incoming[n["id"]] == 0), key=key)
    result = []
    while ready:
        node = ready.pop(0)
        result.append(node)
        for target in outgoing[node["id"]]:
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(next(n for n in nodes if n["id"] == target))
                ready.sort(key=key)
    if len(result) != len(nodes):
        return sorted(nodes, key=key)
    return result


def project_graph_to_legacy_fields(graph: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    ordered = _ordered_nodes(graph)
    actions = list(dict.fromkeys(n["text"] for n in ordered if n.get("status") != "done" and n.get("text")))
    blockers: List[str] = []
    for node in ordered:
        if node.get("status") == "done":
            continue
        for blocker in str(node.get("blocker") or "").split("；"):
            blocker = blocker.strip()
            if blocker and blocker not in blockers:
                blockers.append(blocker)
    return actions, blockers


def _next_position(nodes: List[Dict[str, Any]]) -> Tuple[int, int]:
    occupied = [(int(n.get("x", 0)), int(n.get("y", 0)), int(n.get("w", 216))) for n in nodes]
    row = 0
    while row < 10000:
        for col in range(3):
            x, y = 28 + col * 256, 28 + row * 128
            if all(x + 216 <= ox or ox + ow <= x or y + 112 <= oy or oy + 112 <= y for ox, oy, ow in occupied):
                return x, y
        row += 1
    return 28, 28 + row * 128


def reconcile_legacy_updates_into_graph(existing_graph: Any, *, next_actions: Optional[List[str]] = None, blockers: Optional[List[str]] = None, replace_next: bool = False, replace_blockers: bool = False, fallback_next: Optional[List[str]] = None, fallback_blockers: Optional[List[str]] = None) -> Dict[str, Any]:
    """Translate old API list edits into graph changes using literal equality."""
    graph = normalize_action_graph(existing_graph, fallback_next, fallback_blockers)
    nodes = graph["nodes"]
    if replace_next and next_actions is not None:
        desired = _clean_list(next_actions)
        by_text = {n["text"]: n for n in nodes}
        wanted = set(desired)
        for node in nodes:
            if node["text"] not in wanted:
                node["status"] = "done"
        for text in desired:
            match = next((n for n in nodes if n["status"] != "done" and n["text"] == text), None)
            if match is None and text in by_text:
                match = by_text[text]
                match["status"] = "todo"
            if match is None:
                x, y = _next_position(nodes)
                match = {"id": f"n_{uuid.uuid4().hex}", "text": text, "owner": "agent", "status": "todo", "blocker": "", "x": x, "y": y, "w": 216, "updated_at": ""}
                nodes.append(match)
                tails = [n for n in nodes[:-1] if n["status"] != "done"]
                if tails:
                    graph["edges"].append({"id": f"e_{uuid.uuid4().hex}", "from": tails[-1]["id"], "to": match["id"], "style": "arrow", "label": ""})
    if replace_blockers and blockers is not None:
        desired = _clean_list(blockers)
        active = [n for n in nodes if n["status"] != "done"]
        remaining = set(desired)
        for node in active:
            old = [x.strip() for x in str(node.get("blocker") or "").split("；") if x.strip()]
            kept = [x for x in old if x in desired]
            node["blocker"] = "；".join(kept)
            remaining.difference_update(kept)
        for blocker in desired:
            if blocker not in remaining:
                continue
            if active:
                node = next((node for node in active if node["text"] == blocker), active[0])
                node["blocker"] = "；".join(filter(None, [node["blocker"], blocker]))
            else:
                x, y = _next_position(nodes)
                nodes.append({"id": f"n_{uuid.uuid4().hex}", "text": blocker, "owner": "agent", "status": "todo", "blocker": blocker, "x": x, "y": y, "w": 216, "updated_at": ""})
    graph["updated_at"] = workbench_runtime.clock().now().astimezone().isoformat(timespec="seconds")
    return normalize_action_graph(graph)


def append_handoff_to_graph(
    graph: Dict[str, Any], next_action: Optional[str], blocker: Optional[str],
) -> Dict[str, Any]:
    nodes = graph["nodes"]
    stamp = workbench_runtime.clock().now().astimezone().isoformat(timespec="seconds")

    def append_node(text: str, owner: str, block: str = "") -> Dict[str, Any]:
        x, y = _next_position(nodes)
        node = {"id": f"n_{uuid.uuid4().hex[:12]}", "text": text, "owner": owner,
                "status": "todo", "blocker": block, "x": x, "y": y, "w": 216,
                "updated_at": stamp}
        nodes.append(node)
        return node

    next_action = (next_action or "").strip()
    blocker = (blocker or "").strip()
    if next_action and next_action not in {"无", "暂无"} and not any(
        n["text"] == next_action for n in nodes
    ):
        tail = next((n for n in reversed(nodes) if n["status"] != "done"), None)
        node = append_node(next_action, "agent")
        if tail:
            graph["edges"].append({"id": f"e_{uuid.uuid4().hex[:12]}", "from": tail["id"],
                                   "to": node["id"], "style": "arrow", "label": ""})
        graph["updated_at"] = stamp
    if blocker and blocker not in {"无", "暂无"}:
        active = [n for n in nodes if n["status"] != "done"]
        _, existing = project_graph_to_legacy_fields(graph)
        if blocker not in existing:
            if active:
                node = next((node for node in active if node["text"] == blocker), active[0])
                node["blocker"] = "；".join(filter(None, [node["blocker"], blocker]))
                node["updated_at"] = stamp
            else:
                append_node(blocker, "agent", blocker)
            graph["updated_at"] = stamp
    return normalize_action_graph(graph)


def apply_node_updates(
    existing_graph: Any,
    updates: List[Dict[str, Any]],
    *,
    strict: bool = False,
    fallback_next: Optional[List[str]] = None,
    fallback_blockers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Patch specific nodes by id without altering or closing unselected nodes."""
    graph = normalize_action_graph(existing_graph, fallback_next, fallback_blockers)
    by_id = {n["id"]: n for n in graph["nodes"]}
    now_iso = workbench_runtime.clock().now().astimezone().isoformat(timespec="seconds")
    for item in updates or []:
        if not isinstance(item, dict):
            continue
        nid = str(item.get("id") or "").strip()
        node = by_id.get(nid)
        if not node:
            if strict:
                raise ValueError(f"Unknown action node: {nid}")
            continue
        if "status" in item:
            status = item["status"]
            if isinstance(status, str) and status in VALID_NODE_STATUSES:
                node["status"] = status
            elif strict:
                raise ValueError(f"Invalid action node status: {status!r}")
        if "blocker" in item and item["blocker"] is not None:
            blk = str(item["blocker"]).strip()
            node["blocker"] = "" if blk in {"暂无", "无"} else blk
        node["updated_at"] = now_iso
    graph["updated_at"] = now_iso
    return normalize_action_graph(graph)


def _parse_ts(value: Any, fallback: float) -> float:
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, OverflowError):
        return fallback


def merge_action_graphs(local_proj: Dict[str, Any], remote_proj: Dict[str, Any], local_ts: float, remote_ts: float) -> Tuple[Optional[Dict[str, Any]], List[str], List[str]]:
    local_graph, remote_graph = read_card_graph(local_proj), read_card_graph(remote_proj)
    local_has_graph = isinstance(local_proj.get("action_graph"), dict)
    remote_has_graph = isinstance(remote_proj.get("action_graph"), dict)
    local_rank = (local_has_graph, _parse_ts(local_graph["updated_at"], local_ts))
    remote_rank = (remote_has_graph, _parse_ts(remote_graph["updated_at"], remote_ts))
    graph = local_graph if local_rank >= remote_rank else remote_graph
    projected_n, projected_b = project_graph_to_legacy_fields(graph)
    return graph, projected_n, projected_b


def select_scoped_subgraph(project: Dict[str, Any], selected_node_ids: List[str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    graph = normalize_action_graph(project.get("action_graph"), project.get("next_actions"), project.get("blockers"))
    selected = set(str(x) for x in selected_node_ids)
    nodes = [n for n in _ordered_nodes(graph) if n["id"] in selected]
    ids = {n["id"] for n in nodes}
    edges = [e for e in graph["edges"] if e["from"] in ids and e["to"] in ids]
    return nodes, edges


def format_graph_summary(graph: Dict[str, Any]) -> Dict[str, Any]:
    ordered = _ordered_nodes(graph)
    status = {"todo": "待办", "in_progress": "进行中", "done": "已完成"}
    def _agent_tag(n: Dict[str, Any]) -> str:
        agents = n.get("agents") or []
        if n["owner"] != "agent":
            return "人"
        return "Agent[%s]" % "、".join(agents) if agents else "Agent"
    steps = ["[%s|%s] %s%s" % (_agent_tag(n), status[n["status"]], n["text"], "（堵点：%s）" % n["blocker"] if n["blocker"] else "") for n in ordered]
    by_id = {n["id"]: n["text"] for n in ordered}
    arrows = {"arrow": "→", "dashed": "⇢", "bi_arrow": "⇄", "line": "—"}
    relations = ["%s %s %s%s" % (by_id[e["from"]], arrows[e["style"]], by_id[e["to"]], "（%s）" % e["label"] if e.get("label") else "") for e in graph.get("edges", []) if e["from"] in by_id and e["to"] in by_id]
    return {"steps_text": steps, "relations_text": relations, "summary_for_llm": json.dumps({"steps": steps, "relations": relations}, ensure_ascii=False, separators=(",", ":"))}


# --- Action Card graph interface -------------------------------------------------
# Card mutations use these helpers for normalization, migration and explicit
# clearing. Callers enforce their own confirmation and dispatch scope checks.


def read_card_graph(card: Dict[str, Any], *, allow_empty_graph: bool = False) -> Dict[str, Any]:
    """Normalize a stored graph, with a fallback for cards predating graph storage."""
    if not isinstance(card, dict):
        card = {}
    return normalize_action_graph(
        card.get("action_graph"),
        card.get("next_actions"),
        card.get("blockers"),
        allow_empty_graph=allow_empty_graph,
    )


def store_card_graph(card: Dict[str, Any], graph: Dict[str, Any]) -> Dict[str, Any]:
    """Store an already-normalized graph and discard the old list fields."""
    card["action_graph"] = graph
    card.pop("next_actions", None)
    card.pop("blockers", None)
    return graph


def card_step_fields(card: Dict[str, Any]) -> Dict[str, List[str]]:
    next_actions, blockers = project_graph_to_legacy_fields(read_card_graph(card))
    return {"next_actions": next_actions, "blockers": blockers}


def initialize_card_graph(card: Dict[str, Any]) -> Dict[str, Any]:
    """Materialize a new card's legacy lists into its step graph."""
    next_actions = card.get("next_actions")
    blockers = card.get("blockers")
    graph = materialize_graph_from_legacy(
        next_actions if isinstance(next_actions, list) else [],
        blockers if isinstance(blockers, list) else [],
    )
    return store_card_graph(card, graph)


def create_card_graph(
    card: Dict[str, Any],
    body: Dict[str, Any],
    *,
    allow_empty_graph: Optional[bool] = None,
) -> Dict[str, Any]:
    """Initialize a newly created card's graph from its create body.

    A missing or non-dict ``action_graph`` keeps the legacy
    ``materialize_graph_from_legacy`` behaviour, so ``next_actions=[]`` plus a
    blocker yields one todo blocker step instead of running the edit-time
    replacement (which would close that step and append a duplicate).
    """
    raw_graph = body.get("action_graph") if isinstance(body, dict) else None
    if not isinstance(raw_graph, dict):
        return initialize_card_graph(card)
    allow_empty = allow_empty_graph if allow_empty_graph is not None else (
        body.get("allow_empty_graph") is True
    )
    graph = normalize_action_graph(
        raw_graph,
        card.get("next_actions"),
        card.get("blockers"),
        allow_empty_graph=allow_empty,
    )
    return store_card_graph(card, graph)


def apply_card_graph_edit(
    card: Dict[str, Any],
    body: Dict[str, Any],
    *,
    strict: bool = False,
    allow_empty_graph: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    """Apply the graph-related fields of a card upsert in their documented order.

    Precedence is ``action_graph`` > ``node_updates`` > ``next_actions``/``blockers``.
    An unreadable graph keeps the stored nodes, then the incoming legacy lists, then
    the card's lists; an explicit clear (``allow_empty_graph``) is never refilled.
    Returns ``None`` when the body carries no graph field.
    """
    if not isinstance(body, dict):
        return None
    if "action_graph" in body:
        raw_graph = body["action_graph"]
        allow_empty = allow_empty_graph if allow_empty_graph is not None else (
            body.get("allow_empty_graph") is True
            or (isinstance(raw_graph, dict) and raw_graph.get("allow_empty_graph") is True)
        )
        graph = normalize_action_graph(raw_graph, allow_empty_graph=True)
        if not graph["nodes"] and not allow_empty:
            existing = normalize_action_graph(card.get("action_graph"))
            if existing["nodes"]:
                graph = existing
            else:
                legacy = {}
                for field in ("next_actions", "blockers"):
                    incoming = body.get(field)
                    cleaned = [str(value).strip() for value in incoming
                               if str(value).strip()] if isinstance(incoming, list) else []
                    legacy[field] = cleaned or card.get(field) or []
                graph = materialize_graph_from_legacy(**legacy, updated_at=graph["updated_at"])
        return store_card_graph(card, graph)
    if "node_updates" in body and isinstance(body["node_updates"], list):
        graph = apply_node_updates(
            card.get("action_graph"),
            body["node_updates"],
            strict=strict,
            fallback_next=card.get("next_actions"),
            fallback_blockers=card.get("blockers"),
        )
        return store_card_graph(card, graph)
    incoming_next = body.get("next_actions")
    incoming_blockers = body.get("blockers")
    if isinstance(incoming_next, list) or isinstance(incoming_blockers, list):
        graph = reconcile_legacy_updates_into_graph(
            card.get("action_graph"),
            next_actions=incoming_next if isinstance(incoming_next, list) else None,
            blockers=incoming_blockers if isinstance(incoming_blockers, list) else None,
            replace_next=isinstance(incoming_next, list),
            replace_blockers=isinstance(incoming_blockers, list),
            fallback_next=card.get("next_actions"),
            fallback_blockers=card.get("blockers"),
        )
        return store_card_graph(card, graph)
    return None


def update_card_blockers(
    card: Dict[str, Any],
    blockers: List[str],
    *,
    merge: bool = False,
) -> Dict[str, Any]:
    """Replace (or append to) the card's blockers through the step graph."""
    graph = read_card_graph(card)
    desired = list(blockers or [])
    if merge:
        _, existing = project_graph_to_legacy_fields(graph)
        desired = existing + desired
    graph = reconcile_legacy_updates_into_graph(
        graph, blockers=desired, replace_blockers=True,
    )
    return store_card_graph(card, graph)


def merge_card_action_graph(
    merged_card: Dict[str, Any],
    local_card: Dict[str, Any],
    remote_card: Dict[str, Any],
    local_ts: float,
    remote_ts: float,
) -> Optional[Dict[str, Any]]:
    """Merge two cards' graphs and project the result onto the merged card."""
    graph, _next_actions, _blockers = merge_action_graphs(
        local_card, remote_card, local_ts, remote_ts,
    )
    if graph is not None:
        store_card_graph(merged_card, graph)
    return graph
