"""Deterministic UI/UX patrol detectors (no LLM calls).

Each detector accepts a normalized `PageSnapshot` dict produced either by
Playwright DOM evaluation (`patrol.py`) or by `snapshot_from_html(...)` for
fast unit testing on small HTML snippets.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from html.parser import HTMLParser
import re
from typing import Any, Dict, List, Optional

UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
HEX_RE = re.compile(r"\b(?:0x)?(?:(?=.*[a-fA-F])(?=.*\d)[0-9a-fA-F]{16,}|[0-9a-fA-F]{24,})\b")
LOCAL_PATH_RE = re.compile(r"(?:[A-Za-z]:\\[^\s\"'<>]+|/(?:Users|home)/[^\s\"'<>]+)")
RAW_TS_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})|1[6789]\d{8}(?:\d{3})?)\b"
)
INTERNAL_ENUM_RE = re.compile(
    r"\b(?:needs_verification|in_progress|archive_only|local_fallback|context_fallback|"
    r"store_change|card_activity|collect_and_analyze|not_collected|pending_review|"
    r"manual_capture|new_conversation|wxid_[a-zA-Z0-9_-]+)\b"
)
ZERO_COUNT_RE = re.compile(r"(?:^|\s|\(|（|·)0(?:\)|）)?$")

HEADING_TAGS = {"h1", "h2", "h3", "h4"}
CONTAINER_TAGS = {"section", "article", "aside", "nav", "ul", "ol", "div", "main"}
PANEL_CLASS_MARKERS = ("surface-panel", "surface-card")


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _similar(a: str, b: str) -> float:
    na = re.sub(r"[\s\W_]+", "", a.lower())
    nb = re.sub(r"[\s\W_]+", "", b.lower())
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


class _SnippetParser(HTMLParser):
    """Lightweight HTML-to-PageSnapshot parser for unit testing detectors."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: List[Dict[str, Any]] = []
        self.all_nodes: List[Dict[str, Any]] = []
        self.id_map: Dict[str, Dict[str, Any]] = {}
        self.text_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        attr_dict = {k.lower(): ("" if v is None else v) for k, v in attrs}
        node: Dict[str, Any] = {
            "tag": tag.lower(),
            "attrs": attr_dict,
            "text_parts": [],
            "children": [],
        }
        if self.stack:
            self.stack[-1]["children"].append(node)
        self.stack.append(node)
        self.all_nodes.append(node)
        if attr_dict.get("id"):
            self.id_map[attr_dict["id"]] = node

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.text_parts.append(data.strip())
        if self.stack:
            self.stack[-1]["text_parts"].append(data)


def _node_text(node: Dict[str, Any]) -> str:
    parts = list(node["text_parts"])
    for child in node["children"]:
        parts.append(_node_text(child))
    return _norm_text(" ".join(parts))


def snapshot_from_html(
    html: str,
    *,
    viewport: Optional[Dict[str, int]] = None,
    console_errors: Optional[List[str]] = None,
    failed_requests: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    parser = _SnippetParser()
    parser.feed(html)
    parser.close()

    vp = viewport or {"width": 1440, "height": 900}
    containers: List[Dict[str, Any]] = []
    sections: List[Dict[str, Any]] = []
    chips: List[Dict[str, Any]] = []
    panels: List[Dict[str, Any]] = []
    textareas: List[Dict[str, Any]] = []
    disabled_controls: List[Dict[str, Any]] = []
    native_selects: List[Dict[str, Any]] = []
    data_features: List[str] = []

    for node in parser.all_nodes:
        tag = node["tag"]
        attrs = node["attrs"]
        cls = attrs.get("class", "")
        role = attrs.get("role", "")
        if attrs.get("data-feature"):
            data_features.append(attrs["data-feature"])

        if tag in CONTAINER_TAGS or role in {"region", "dialog"}:
            items = [_node_text(c) for c in node["children"] if _node_text(c)]
            if len(items) >= 2:
                containers.append({
                    "label": attrs.get("aria-label") or cls or tag,
                    "items": items,
                })

        if tag in {"section", "article"} or role in {"region", "dialog"} or any(m in cls for m in PANEL_CLASS_MARKERS):
            heading_node = next((c for c in node["children"] if c["tag"] in HEADING_TAGS), None)
            title = _node_text(heading_node) if heading_node else (attrs.get("aria-label") or "")
            body_parts = [_node_text(c) for c in node["children"] if c is not heading_node]
            body_text = _norm_text(" ".join(body_parts))
            try:
                rect_h = float(attrs.get("data-rect-height", 0) or 0)
            except ValueError:
                rect_h = 0.0
            if heading_node is not None or tag == "section" or role == "region":
                sections.append({
                    "title": title,
                    "body_text": body_text,
                    "child_count": len([c for c in node["children"] if c is not heading_node]),
                    "rect_height": rect_h,
                    "class_name": cls,
                })
            if rect_h > 0:
                panels.append({
                    "label": title or cls or tag,
                    "rect_height": rect_h,
                    "tag": tag,
                    "class_name": cls,
                })

        if role == "tab" or "chip" in cls or "badge" in cls or "pill" in cls:
            chips.append({
                "text": _node_text(node),
                "role": role,
                "class_name": cls,
                "aria_label": attrs.get("aria-label", ""),
            })

        if tag == "textarea":
            try:
                sh = float(attrs.get("data-scroll-height", 0) or 0)
                ch = float(attrs.get("data-client-height", 0) or 0)
            except ValueError:
                sh, ch = 0.0, 0.0
            textareas.append({
                "label": attrs.get("aria-label") or attrs.get("placeholder") or "textarea",
                "scroll_height": sh,
                "client_height": ch,
            })

        if tag == "select" and "hidden" not in attrs and attrs.get("aria-hidden") != "true":
            native_selects.append({
                "label": attrs.get("aria-label") or attrs.get("id") or "select",
                "class_name": cls,
                "appearance": attrs.get("data-appearance", "auto"),
                "multiple": "multiple" in attrs,
            })

        is_disabled = "disabled" in attrs or attrs.get("aria-disabled") == "true"
        if is_disabled and tag in {"button", "input", "select", "textarea"}:
            desc_id = attrs.get("aria-describedby", "")
            desc_text = _node_text(parser.id_map[desc_id]) if desc_id in parser.id_map else ""
            disabled_controls.append({
                "tag": tag,
                "text": _node_text(node),
                "title": attrs.get("title", ""),
                "aria_label": attrs.get("aria-label", ""),
                "described_by_text": desc_text,
                "reason": attrs.get("data-disabled-reason", ""),
            })

    return {
        "viewport": vp,
        "visible_text": _norm_text(" ".join(parser.text_parts)),
        "containers": containers,
        "sections": sections,
        "chips": chips,
        "panels": panels,
        "textareas": textareas,
        "disabled_controls": disabled_controls,
        "native_selects": native_selects,
        "supports_base_select": True,
        "console_errors": list(console_errors or []),
        "failed_requests": list(failed_requests or []),
        "horizontal_overflow": False,
        "data_features": sorted(set(data_features)),
    }


def detect_duplicate_or_similar_text(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    seen_pairs: set[tuple[str, str, str]] = set()
    for container in snapshot.get("containers", []):
        items = [t for t in (_norm_text(x) for x in container.get("items", [])) if len(t) >= 6]
        label = container.get("label") or "container"
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                score = _similar(a, b)
                if score >= 0.85:
                    key = (label, min(a, b), max(a, b))
                    if key in seen_pairs:
                        continue
                    seen_pairs.add(key)
                    findings.append({
                        "detector": "duplicate_or_similar_text",
                        "severity": "medium",
                        "detail": f"{label} 内存在重复或高相似文本（相似度 {score:.2f}）：「{a[:40]}」 / 「{b[:40]}」",
                    })
    return findings


def detect_internal_token_leak(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    text = snapshot.get("visible_text") or ""
    if not text:
        return []
    findings: List[Dict[str, Any]] = []
    detail_texts = [t for t in snapshot.get("detail_texts") or [] if t]
    rules = [
        ("uuid", UUID_RE, "可见文本包含 UUID"),
        ("hex", HEX_RE, "可见文本包含长十六进制串"),
        ("local_path", LOCAL_PATH_RE, "可见文本包含本机路径"),
        ("raw_timestamp", RAW_TS_RE, "可见文本包含原始时间戳"),
        ("internal_enum", INTERNAL_ENUM_RE, "可见文本包含内部枚举值"),
    ]
    for kind, pattern, desc in rules:
        matches = []
        for m in pattern.finditer(text):
            val = m.group(0)
            if kind == "local_path" and any(val in chunk for chunk in detail_texts):
                continue  # the user's own path inside an opened 「详情」 is expected, not a leak
            if val not in matches:
                matches.append(val)
        if matches:
            findings.append({
                "detector": "internal_token_leak",
                "severity": "high" if kind in {"local_path", "uuid"} else "medium",
                "detail": f"{kind}: {desc}（示例：{', '.join(matches[:3])}）",
            })
    return findings


def detect_zero_count_chip_or_empty_section(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for chip in snapshot.get("chips", []):
        txt = _norm_text(chip.get("text", ""))
        if txt and ZERO_COUNT_RE.search(txt):
            findings.append({
                "detector": "zero_count_chip_or_empty_section",
                "subtype": "zero_count_chip",
                "severity": "low",
                "detail": f"计数为 0 的筛选/标签芯片：「{txt}」",
            })
    for sec in snapshot.get("sections", []):
        title = _norm_text(sec.get("title", ""))
        body = _norm_text(sec.get("body_text", ""))
        if title and not body:
            findings.append({
                "detector": "zero_count_chip_or_empty_section",
                "subtype": "empty_section",
                "severity": "medium",
                "detail": f"只有标题没有内容的空区块：「{title}」",
            })
    return findings


def detect_oversized_panel(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    vp = snapshot.get("viewport") or {}
    vp_h = float(vp.get("height") or 900)
    limit = vp_h * 2.0
    findings: List[Dict[str, Any]] = []
    for panel in snapshot.get("panels", []):
        h = float(panel.get("rect_height") or 0)
        if h > limit:
            findings.append({
                "detector": "oversized_panel",
                "severity": "medium",
                "detail": f"面板「{panel.get('label') or panel.get('tag')}」高度 {int(h)}px 超过两屏上限（{int(limit)}px）",
            })
    return findings


def detect_scrollable_textarea_overflow(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for ta in snapshot.get("textareas", []):
        sh = float(ta.get("scroll_height") or 0)
        ch = float(ta.get("client_height") or 0)
        if ch > 0 and sh > ch + 2:
            findings.append({
                "detector": "scrollable_textarea_overflow",
                "severity": "low",
                "detail": f"文本框「{ta.get('label') or 'textarea'}」内容溢出出现滚动条（scrollHeight={int(sh)} > clientHeight={int(ch)}）",
            })
    return findings


def detect_unexplained_disabled_control(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for ctrl in snapshot.get("disabled_controls", []):
        has_explanation = any(
            _norm_text(ctrl.get(k, ""))
            for k in ("title", "aria_label", "described_by_text", "reason")
        )
        if not has_explanation:
            label = _norm_text(ctrl.get("text", "")) or ctrl.get("tag", "control")
            findings.append({
                "detector": "unexplained_disabled_control",
                "severity": "low",
                "detail": f"无说明的禁用控件：{ctrl.get('tag', 'button')}「{label}」",
            })
    return findings


STYLED_SELECT_CLASS_MARKERS = ("next-field-select", "next-pill-select")


def detect_unstyled_native_select(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    """UX-01: every visible `<select>` must use the shared `appearance: base-select` dropdown style.

    When the patrol browser cannot compute `base-select` (older Chromium) the shared class markers decide instead.
    """
    supports = snapshot.get("supports_base_select", True)
    findings: List[Dict[str, Any]] = []
    for sel in snapshot.get("native_selects", []):
        classes = sel.get("class_name", "") or ""
        if supports:
            styled = sel.get("appearance") == "base-select"
        else:
            styled = any(m in classes for m in STYLED_SELECT_CLASS_MARKERS)
        if styled:
            continue
        findings.append({
            "detector": "unstyled_native_select",
            "severity": "medium",
            "detail": f"UX-01：未定制样式的原生下拉框「{_norm_text(sel.get('label', '')) or 'select'}」"
                      f"（appearance={sel.get('appearance') or 'auto'}，class={_norm_text(classes) or '无'}）",
        })
    return findings


def detect_console_or_network_error(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for err in snapshot.get("console_errors", []):
        findings.append({
            "detector": "console_or_network_error",
            "severity": "high",
            "detail": f"控制台报错：{err}",
        })
    for req in snapshot.get("failed_requests", []):
        status = req.get("status")
        reason = req.get("error") or (f"HTTP {status}" if status else "请求失败")
        if not status and "ERR_ABORTED" in str(reason):
            continue  # 页面切换或重新加载时浏览器主动取消的请求，不是页面错误
        findings.append({
            "detector": "console_or_network_error",
            "severity": "high",
            "detail": f"失败请求：{req.get('url', '')}（{reason}）",
        })
    return findings


ALL_DETECTORS = (
    detect_duplicate_or_similar_text,
    detect_internal_token_leak,
    detect_zero_count_chip_or_empty_section,
    detect_oversized_panel,
    detect_scrollable_textarea_overflow,
    detect_unexplained_disabled_control,
    detect_unstyled_native_select,
    detect_console_or_network_error,
)


def run_all_detectors(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for fn in ALL_DETECTORS:
        findings.extend(fn(snapshot))
    return findings
