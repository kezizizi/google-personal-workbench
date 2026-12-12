#!/usr/bin/env python3
"""Playwright UI/UX patrol runner against the isolated synthetic fixture instance (19066).

Usage:
    py -3.15 workbench/patrol.py --start-fixture
    py -3.15 workbench/patrol.py --page board
    py -3.15 workbench/patrol.py --base-url http://127.0.0.1:19066 --out-dir .workbench-patrol
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import urllib.error
import urllib.request

WORKBENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = WORKBENCH_DIR.parent
if str(WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(WORKBENCH_DIR))

import fixture_instance  # noqa: E402
import patrol_detectors as det  # noqa: E402
from workbench_runtime import clock as runtime_clock  # noqa: E402

DEFAULT_BASE_URL = f"http://127.0.0.1:{fixture_instance.DEFAULT_FIXTURE_PORT}"
DEFAULT_STATES_FILE = REPO_ROOT / "docs" / "ux" / "patrol-states.json"
DEFAULT_OUT_DIR = REPO_ROOT / ".workbench-patrol"
AXE_JS_PATH = REPO_ROOT / "node_modules" / "axe-core" / "axe.min.js"

PAGE_VERSIONS_STORAGE_KEY = "workbench.ui.pageVersions"
PAGE_VERSION_IDS = ("shell", "board", "card", "dispatch", "calendar", "inbox", "settings")

VIEWPORTS = {
    "desktop": {"width": 1440, "height": 900},
    "mobile": {"width": 390, "height": 844},
}

DANGEROUS_EXPAND_KEYWORDS = (
    "删除", "清除", "清空", "移出", "移除", "采集", "发送", "派单",
    "确认", "提交", "保存", "创建", "新建", "安装", "重置", "停止",
    "退出", "恢复", "备份", "退回", "忽略", "完成", "取消",
)

DOM_COLLECTOR_JS = r"""
() => {
  const norm = (s) => (s || "").replace(/\s+/g, " ").trim();
  const isVisible = (el) => {
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity || "1") === 0) {
      return false;
    }
    // Content inside a closed <details> keeps a box (content-visibility: hidden) but is not on screen.
    if (typeof el.checkVisibility === "function" && !el.checkVisibility({ contentVisibilityAuto: true })) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const containers = [];
  document.querySelectorAll("section, article, aside, nav, ul, ol, main, [role='region'], [role='dialog']").forEach((el) => {
    if (!isVisible(el)) return;
    const items = [];
    Array.from(el.children).forEach((child) => {
      if (!isVisible(child)) return;
      const t = norm(child.innerText);
      if (t) items.push(t);
    });
    if (items.length >= 2) {
      containers.push({
        label: el.getAttribute("aria-label") || el.className || el.tagName.toLowerCase(),
        items,
      });
    }
  });

  const sections = [];
  const panels = [];
  const panelCandidates = new Set([
    ...document.querySelectorAll("section, article, [role='region'], [role='dialog'], .surface-panel, .surface-card"),
  ]);
  panelCandidates.forEach((el) => {
    if (!isVisible(el)) return;
    const rect = el.getBoundingClientRect();
    const heading = el.querySelector(":scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > header h1, :scope > header h2, :scope > header h3");
    const title = heading ? norm(heading.innerText) : (el.getAttribute("aria-label") || "");
    let bodyText = "";
    Array.from(el.children).forEach((child) => {
      if (child === heading) return;
      if (!isVisible(child)) return;
      bodyText += " " + norm(child.innerText);
    });
    bodyText = norm(bodyText);
    if (heading || el.tagName.toLowerCase() === "section" || el.getAttribute("role") === "region") {
      sections.push({
        title,
        body_text: bodyText,
        child_count: el.children.length - (heading ? 1 : 0),
        rect_height: rect.height,
        class_name: typeof el.className === "string" ? el.className : "",
      });
    }
    panels.push({
      label: title || (typeof el.className === "string" ? el.className : el.tagName.toLowerCase()),
      rect_height: rect.height,
      tag: el.tagName.toLowerCase(),
      class_name: typeof el.className === "string" ? el.className : "",
    });
  });

  const chips = [];
  document.querySelectorAll("[role='tab'], .chip, .badge, .pill").forEach((el) => {
    if (!isVisible(el)) return;
    chips.push({
      text: norm(el.innerText),
      role: el.getAttribute("role") || "",
      class_name: typeof el.className === "string" ? el.className : "",
      aria_label: el.getAttribute("aria-label") || "",
    });
  });

  const textareas = [];
  document.querySelectorAll("textarea").forEach((el) => {
    if (!isVisible(el)) return;
    textareas.push({
      label: el.getAttribute("aria-label") || el.getAttribute("placeholder") || "textarea",
      scroll_height: el.scrollHeight,
      client_height: el.clientHeight,
    });
  });

  const disabled_controls = [];
  document.querySelectorAll("button, input, select, textarea").forEach((el) => {
    if (!isVisible(el)) return;
    const isDisabled = el.disabled || el.getAttribute("aria-disabled") === "true";
    if (!isDisabled) return;
    const descId = el.getAttribute("aria-describedby") || "";
    const descEl = descId ? document.getElementById(descId) : null;
    disabled_controls.push({
      tag: el.tagName.toLowerCase(),
      text: norm(el.innerText || el.value || ""),
      title: el.getAttribute("title") || "",
      aria_label: el.getAttribute("aria-label") || "",
      described_by_text: descEl ? norm(descEl.innerText) : "",
      reason: el.getAttribute("data-disabled-reason") || "",
    });
  });

  const supports_base_select = Boolean(window.CSS && CSS.supports && CSS.supports("appearance", "base-select"));
  const native_selects = [];
  document.querySelectorAll("select").forEach((el) => {
    if (!isVisible(el)) return;
    const labelEl = el.id ? document.querySelector(`label[for="${el.id}"]`) : null;
    native_selects.push({
      label: el.getAttribute("aria-label") || (labelEl ? norm(labelEl.innerText) : "") || el.getAttribute("name") || el.id || "select",
      class_name: typeof el.className === "string" ? el.className : "",
      appearance: window.getComputedStyle(el).appearance || "",
      multiple: Boolean(el.multiple) || (el.size || 0) > 1,
    });
  });

  // Text inside an opened disclosure whose title contains 「详情」 (「详情」「查看详情」): the user's own paths are allowed to show there (see patrol_detectors).
  const detail_texts = [];
  document.querySelectorAll("details").forEach((el) => {
    const summary = el.querySelector(":scope > summary");
    if (!summary || !norm(summary.innerText).includes("详情")) return;
    const body = Array.from(el.children).filter((c) => c !== summary).map((c) => norm(c.innerText)).join(" ");
    if (norm(body)) detail_texts.push(norm(body));
  });

  const data_features = Array.from(document.querySelectorAll("[data-feature]"))
    .map((el) => el.getAttribute("data-feature"))
    .filter(Boolean);

  return {
    viewport: { width: window.innerWidth, height: window.innerHeight },
    visible_text: norm(document.body ? document.body.innerText : ""),
    containers,
    sections,
    chips,
    panels,
    textareas,
    disabled_controls,
    native_selects,
    detail_texts,
    supports_base_select,
    horizontal_overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
    data_features: Array.from(new Set(data_features)).sort(),
  };
}
"""


def validate_patrol_target(base_url: str, *, data_dir: Optional[Path | str] = None) -> Dict[str, Any]:
    """Validate that patrol only targets a loopback synthetic fixture port (never 19065 or real Data Dir)."""
    parsed = urlparse(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"无效的目标地址：{base_url}")
    host = parsed.hostname.lower()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError(f"拒绝巡检：只允许本机回环地址，禁止访问 {host}")
    port = parsed.port
    if port is None:
        raise ValueError(f"拒绝巡检：目标地址必须显式指定端口：{base_url}")
    fixture_instance.validate_fixture_port(port)

    resolved_data_dir: Optional[Path] = None
    if data_dir is not None:
        resolved_data_dir = fixture_instance.validate_fixture_data_dir(data_dir)

    normalized = f"{parsed.scheme}://{host}:{port}"
    return {"base_url": normalized, "host": host, "port": port, "data_dir": resolved_data_dir}


def page_versions_init_script(versions: str) -> Optional[str]:
    """Init script that pins `workbench.ui.pageVersions` before every page load (None = leave the default)."""
    if versions == "default":
        return None
    if versions not in {"next", "legacy"}:
        raise ValueError(f"未知的界面版本：{versions}（可选 default / next / legacy）")
    payload = json.dumps({pid: versions for pid in PAGE_VERSION_IDS})
    return (
        "try { window.localStorage.setItem("
        f"{json.dumps(PAGE_VERSIONS_STORAGE_KEY)}, {json.dumps(payload)}); }} catch (e) {{}}"
    )


def _verify_live_health(base_url: str) -> Dict[str, Any]:
    url = f"{base_url}/api/health"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status != 200:
                raise RuntimeError(f"健康检查返回异常状态码 {resp.status}")
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接合成数据实例 {base_url}（请先运行 py -3.15 workbench/fixture_instance.py 或传 --start-fixture）：{exc}") from exc
    if payload.get("mode") != "test" or payload.get("port") in fixture_instance.RESERVED_PORTS:
        raise ValueError(f"拒绝巡检：目标实例 {base_url} 不是测试/合成模式（health={payload}）")
    return payload



def _deep_merge(base: Any, patch: Any) -> Any:
    """Recursively merge `patch` into `base` (dicts merge, everything else is replaced)."""
    if isinstance(base, dict) and isinstance(patch, dict):
        merged = dict(base)
        for key, value in patch.items():
            merged[key] = _deep_merge(base.get(key), value) if key in base else value
        return merged
    return patch


def _install_routes(page: Any, state: Dict[str, Any], blocked: List[Any]) -> None:
    """Install per-state response stubs and (optionally) block un-stubbed writes.

    `stubs`: [{"url": substring of path+query, "method": "GET" (default), "body_contains": substring of the
    request body (optional), "json": body | "patch": partial body, "status": 200}]. `block_writes`: abort every un-stubbed non-GET /api request so a state can never mutate data.
    """
    stubs = state.get("stubs") or []
    block_writes = bool(state.get("block_writes"))
    if not stubs and not block_writes:
        return

    def handler(route: Any) -> None:
        request = route.request
        method = request.method.upper()
        path = request.url.split("://", 1)[-1].split("/", 1)[-1]
        path = "/" + path
        for stub in stubs:
            if stub["url"] not in path or stub.get("method", "GET").upper() != method:
                continue
            if stub.get("body_contains") and stub["body_contains"] not in (request.post_data or ""):
                continue
            if "json" in stub:
                body = stub["json"]
            else:
                try:
                    response = route.fetch()
                except Exception:  # page closed while the request was in flight
                    return
                body = _deep_merge(response.json(), stub.get("patch", {}))
            route.fulfill(status=int(stub.get("status", 200)), content_type="application/json",
                          body=json.dumps(body, ensure_ascii=False))
            return
        if block_writes and method != "GET":
            blocked.append(request)
            route.abort()
            return
        route.continue_()

    page.route("**/api/**", handler)


def _action_locator(page: Any, act: Dict[str, Any]) -> Any:
    target_name = act.get("name", "")
    if act.get("regex"):
        target_name = re.compile(str(target_name))
    if act.get("selector"):
        loc = page.locator(act["selector"])
    elif act.get("role"):
        loc = page.get_by_role(act["role"], name=target_name, exact=bool(act.get("exact", False)))
    else:
        loc = page.get_by_text(target_name, exact=bool(act.get("exact", False)))
    if act.get("first"):
        loc = loc.first
    return loc


def _perform_action(page: Any, act: Dict[str, Any], timeout: int = 5000) -> None:
    kind = act.get("type")
    if kind == "click":
        _action_locator(page, act).click(timeout=timeout)
    elif kind == "check":
        _action_locator(page, act).check(timeout=timeout)
    elif kind == "fill":
        _action_locator(page, act).fill(str(act.get("value", "")), timeout=timeout)
    elif kind == "type":
        loc = _action_locator(page, act)
        loc.click(timeout=timeout)
        loc.press_sequentially(str(act.get("text", "")), delay=25)
    elif kind == "press":
        page.keyboard.press(act["key"])
    elif kind == "select_index":
        page.locator(act["selector"]).first.select_option(index=int(act.get("index", 1)), timeout=timeout)
    elif kind == "select_value":
        _action_locator(page, act).select_option(value=str(act.get("value", "")), timeout=timeout)
    elif kind == "select_label":
        _action_locator(page, act).select_option(label=str(act.get("label", "")), timeout=timeout)
    elif kind == "wait":
        page.wait_for_timeout(int(act.get("ms", 200)))
    elif kind == "expect_text":
        # Fails loudly when a state silently landed somewhere else (wrong tab, stub URL typo, ...).
        page.get_by_text(str(act["text"]), exact=bool(act.get("exact", False))).first.wait_for(
            state="visible", timeout=int(act.get("timeout", timeout)))
    else:
        raise ValueError(f"未知的状态动作类型：{kind}")


def _perform_actions(page: Any, actions: List[Dict[str, Any]]) -> None:
    for act in actions:
        if act.get("optional"):
            # Optional steps only apply to some viewports (e.g. a section that is collapsed on mobile).
            # They go through the normal dispatch (any action type); only a failure to perform them is swallowed.
            try:
                _perform_action(page, act, timeout=1500)
            except Exception:
                pass
            page.wait_for_timeout(150)
            continue
        _perform_action(page, act)
        page.wait_for_timeout(150)


def _safe_auto_expand(page: Any) -> int:
    expanded_count = 0
    summaries = page.locator("details:not([open]) > summary")
    for idx in range(summaries.count()):
        item = summaries.nth(idx)
        try:
            if item.is_visible():
                item.click(timeout=1500)
                expanded_count += 1
        except Exception:
            pass

    toggles = page.locator("[aria-expanded='false']")
    for idx in range(toggles.count()):
        item = toggles.nth(idx)
        try:
            if not item.is_visible():
                continue
            label = ((item.inner_text() or "") + " " + (item.get_attribute("aria-label") or "")).strip()
            if any(bad in label for bad in DANGEROUS_EXPAND_KEYWORDS):
                continue
            item.click(timeout=1500)
            expanded_count += 1
        except Exception:
            pass
    if expanded_count:
        page.wait_for_timeout(150)
    return expanded_count


def _run_axe(page: Any) -> Dict[str, Any]:
    if not AXE_JS_PATH.is_file():
        return {"error": f"未找到 {AXE_JS_PATH}，请先运行 npm ci", "violations": []}
    already = page.evaluate("() => Boolean(window.axe)")
    if not already:
        page.add_script_tag(path=str(AXE_JS_PATH))
    result = page.evaluate("async () => await window.axe.run(document)")
    violations = []
    for v in result.get("violations", []):
        violations.append({
            "id": v.get("id"),
            "impact": v.get("impact"),
            "description": v.get("description"),
            "help": v.get("help"),
            "nodes_count": len(v.get("nodes", [])),
            "targets": [" ".join(map(str, n.get("target", []))) for n in v.get("nodes", [])[:5]],
        })
    return {
        "passes_count": len(result.get("passes", [])),
        "violations_count": len(violations),
        "violations": violations,
    }


def _patrol_state_viewport(
    context: Any,
    base_url: str,
    state: Dict[str, Any],
    vp_name: str,
    vp_size: Dict[str, int],
    out_dir: Path,
    versions: str = "default",
) -> Dict[str, Any]:
    init_script = page_versions_init_script(versions)
    if init_script:
        context.add_init_script(init_script)
    page = context.new_page()
    page.set_viewport_size(vp_size)
    console_errors: List[str] = []
    failed_requests: List[Dict[str, Any]] = []

    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: console_errors.append(str(exc)))
    blocked_requests: List[Any] = []
    page.on(
        "requestfailed",
        lambda req: failed_requests.append({"url": req.url, "status": None, "error": req.failure or "requestfailed"})
        if req not in blocked_requests else None,
    )
    page.on(
        "response",
        lambda resp: failed_requests.append({"url": resp.url, "status": resp.status, "error": None})
        if resp.status >= 400 else None,
    )

    state_id = state["id"]
    state_dir = out_dir / "states" / state_id / vp_name
    state_dir.mkdir(parents=True, exist_ok=True)
    screenshot_rel = f"states/{state_id}/{vp_name}/screenshot.png"
    screenshot_path = out_dir / screenshot_rel

    try:
        _install_routes(page, state, blocked_requests)
        route = (state.get("next_route") if versions == "next" else None) or state.get("route", "#/")
        url = f"{base_url}/{route.lstrip('/')}"
        page.goto(url, wait_until="domcontentloaded", timeout=15000)
        page.wait_for_selector("main, [role='main'], #root > div", timeout=10000)
        page.wait_for_timeout(300)

        actions = state.get("next_actions") if versions == "next" and state.get("next_actions") is not None else state.get("actions")
        if actions:
            _perform_actions(page, actions)
            page.wait_for_timeout(200)

        expanded = _safe_auto_expand(page) if state.get("safe_expand", True) else 0

        page.screenshot(path=str(screenshot_path), full_page=True)
        aria_text = page.locator("body").aria_snapshot()
        (state_dir / "aria_snapshot.txt").write_text(aria_text, encoding="utf-8")

        axe_result = _run_axe(page)
        (state_dir / "axe.json").write_text(json.dumps(axe_result, ensure_ascii=False, indent=2), encoding="utf-8")

        snapshot = page.evaluate(DOM_COLLECTOR_JS)
        if blocked_requests:
            # Aborted writes log a generic "ERR_FAILED" console line; that is the harness, not the page.
            console_errors[:] = [m for m in console_errors if m != "Failed to load resource: net::ERR_FAILED"]
        snapshot["blocked_writes"] = len(blocked_requests)
        snapshot["console_errors"] = console_errors
        snapshot["failed_requests"] = failed_requests
        (state_dir / "snapshot.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

        findings = det.run_all_detectors(snapshot)
        return {
            "viewport": vp_name,
            "size": vp_size,
            "screenshot": screenshot_rel,
            "expanded_controls": expanded,
            "horizontal_overflow": bool(snapshot.get("horizontal_overflow")),
            "data_features": snapshot.get("data_features", []),
            "axe_violations_count": axe_result.get("violations_count", 0),
            "axe_violations": axe_result.get("violations", []),
            "findings": findings,
        }
    except Exception:
        try:
            page.screenshot(path=str(screenshot_path), full_page=True)
        except Exception:
            pass
        raise
    finally:
        page.close()


def _unreachable_result(vp_name: str, vp_size: Dict[str, int], state_id: str, error: str) -> Dict[str, Any]:
    """Result row for a state whose steps failed (wrong control, missing text, timeout)."""
    return {
        "viewport": vp_name,
        "size": vp_size,
        "screenshot": f"states/{state_id}/{vp_name}/screenshot.png",
        "expanded_controls": 0,
        "horizontal_overflow": False,
        "data_features": [],
        "axe_violations_count": 0,
        "axe_violations": [],
        "findings": [],
        "unreachable": True,
        "error": error,
    }


def _write_reports(out_dir: Path, base_url: str, states_results: List[Dict[str, Any]], versions: str = "default") -> None:
    by_page: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_detector: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    all_features: set[str] = set()
    total_findings = 0
    total_axe = 0
    unreachable: List[Dict[str, Any]] = []

    for item in states_results:
        page_name = item["page"]
        by_page[page_name].append(item)
        for vp_name, vp_data in item["viewports"].items():
            if vp_data.get("error"):
                unreachable.append({"state_id": item["id"], "title": item["title"], "viewport": vp_name,
                                    "error": vp_data["error"], "screenshot": vp_data["screenshot"]})
            all_features.update(vp_data.get("data_features", []))
            total_axe += vp_data.get("axe_violations_count", 0)
            for f in vp_data.get("findings", []):
                total_findings += 1
                by_detector[f["detector"]].append({
                    "state_id": item["id"],
                    "page": page_name,
                    "title": item["title"],
                    "viewport": vp_name,
                    "screenshot": vp_data["screenshot"],
                    **f,
                })

    report = {
        "generated_at": runtime_clock().now().astimezone(dt.timezone.utc).isoformat(),
        "target": base_url,
        "versions": versions,
        "states_count": len(states_results),
        "total_findings": total_findings,
        "total_axe_violations": total_axe,
        "unreachable_states": unreachable,
        "unreachable_state_ids": sorted({u["state_id"] for u in unreachable}),
        "collected_data_features": sorted(all_features),
        "by_detector": dict(by_detector),
        "states": states_results,
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# UI/UX 巡检报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 巡检目标：`{base_url}`（合成数据实例）",
        f"- 页面版本：{ {'next': '全部新版', 'legacy': '全部旧版'}.get(versions, '默认（读取浏览器存储）') }",
        f"- 覆盖状态：{len(states_results)} 个（桌面 1440×900 + 手机 390×844）",
        f"- 确定性检测器发现：{total_findings} 条",
        f"- axe-core 违规：{total_axe} 项",
        f"- 未能到达的状态：{len(unreachable)} 个（状态 × 尺寸）",
        f"- 采集到 `data-feature` 标记：{len(all_features)} 个",
        "",
        "## 按检测器分组",
        "",
    ]
    if not by_detector:
        lines.append("- 未发现确定性检测器问题。")
    else:
        for det_name, items in sorted(by_detector.items()):
            lines.append(f"### `{det_name}`（{len(items)} 条）")
            lines.append("")
            for entry in items:
                lines.append(
                    f"- **[{entry['severity']}]** `{entry['state_id']}` ({entry['viewport']}) · {entry['title']}："
                    f"{entry['detail']} · 截图：[{entry['screenshot']}]({entry['screenshot']})"
                )
            lines.append("")

    if unreachable:
        lines.append("## 未能到达的状态")
        lines.append("")
        for entry in unreachable:
            lines.append(f"- `{entry['state_id']}` ({entry['viewport']}) · {entry['title']}：{entry['error']}")
        lines.append("")

    lines.append("## 按页面分组")
    lines.append("")
    for page_name, items in by_page.items():
        lines.append(f"### 页面：`{page_name}`（{len(items)} 个状态）")
        lines.append("")
        for item in items:
            d = item["viewports"]["desktop"]
            m = item["viewports"]["mobile"]
            def _cell(label: str, vp: Dict[str, Any]) -> str:
                # A state that could not be reached has no findings to count: never print it as "0 / 0".
                counts = "未能到达" if vp.get("unreachable") else f"检测 {len(vp['findings'])} / axe {vp['axe_violations_count']}"
                return f"{label}{counts}（[{vp['screenshot']}]({vp['screenshot']})）"

            lines.append(f"- `{item['id']}` {item['title']}（`{item['route']}`） · {_cell('桌面', d)} · {_cell('手机', m)}")
        lines.append("")

    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run_patrol(
    *,
    base_url: str = DEFAULT_BASE_URL,
    states_file: Path = DEFAULT_STATES_FILE,
    out_dir: Path = DEFAULT_OUT_DIR,
    page_filter: Optional[str] = None,
    start_fixture: bool = False,
    data_dir: Optional[Path] = None,
    versions: str = "default",
    state_ids: Optional[str] = None,
) -> Dict[str, Any]:
    page_versions_init_script(versions)  # fail fast on an unknown value
    target = validate_patrol_target(base_url, data_dir=data_dir)
    port = target["port"]
    resolved_url = target["base_url"]

    raw_states = json.loads(states_file.read_text(encoding="utf-8"))
    states = raw_states.get("states", [])
    if page_filter:
        wanted = {p.strip().lower() for p in page_filter.split(",") if p.strip()}
        states = [s for s in states if s.get("page", "").lower() in wanted]
    wanted_ids = {i.strip().upper() for i in (state_ids or "").split(",") if i.strip()}
    if versions != "next":
        skipped_next_only = [s["id"] for s in states if s.get("next_only")]
        states = [s for s in states if not s.get("next_only")]
        named = sorted(i for i in skipped_next_only if i.upper() in wanted_ids)
        if named:
            message = f"状态 {'、'.join(named)} 只在新版跑，当前 --versions {versions} 已跳过；加 --versions next 才会执行。"
            print(message, file=sys.stderr)
            if len(named) == len(wanted_ids) and not any(s["id"].upper() in wanted_ids for s in states):
                raise ValueError(message)
    if wanted_ids:
        states = [s for s in states if s["id"].upper() in wanted_ids]
    if not states:
        raise ValueError(f"没有匹配的状态可执行（page={page_filter}，ids={state_ids}）")

    fixture_proc: Optional[subprocess.Popen[bytes]] = None
    fixture_dir: Optional[Path] = None
    try:
        if start_fixture:
            fixture_dir = target["data_dir"] or fixture_instance.default_fixture_dir(port)
            fixture_instance.prepare_fixture_dir(fixture_dir)
            env = fixture_instance._server_env(port, fixture_dir)
            log_path = fixture_dir / "patrol_fixture_server.log"
            with open(log_path, "wb") as log_file:
                fixture_proc = subprocess.Popen(
                    [sys.executable, str(WORKBENCH_DIR / "server.py")],
                    cwd=str(REPO_ROOT),
                    env=env,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                )
            fixture_instance._wait_for_health(port, fixture_proc, log_path)

        _verify_live_health(resolved_url)
        out_dir.mkdir(parents=True, exist_ok=True)

        from playwright.sync_api import sync_playwright

        states_results: List[Dict[str, Any]] = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for state in states:
                    vp_results = {}
                    for vp_name, vp_size in VIEWPORTS.items():
                        context = browser.new_context(bypass_csp=True)
                        try:
                            vp_results[vp_name] = _patrol_state_viewport(
                                context, resolved_url, state, vp_name, vp_size, out_dir, versions
                            )
                        except Exception as exc:  # noqa: BLE001 - one unreachable state must not stop the whole patrol
                            first_line = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
                            vp_results[vp_name] = _unreachable_result(vp_name, vp_size, state["id"], first_line)
                        finally:
                            context.close()
                    states_results.append({
                        "id": state["id"],
                        "page": state["page"],
                        "title": (state.get("next_title") if versions == "next" else None) or state["title"],
                        "route": state.get("route", "#/"),
                        "viewports": vp_results,
                    })
            finally:
                browser.close()

        _write_reports(out_dir, resolved_url, states_results, versions)
        return json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    finally:
        if fixture_proc is not None and fixture_proc.poll() is None:
            fixture_proc.terminate()
            try:
                fixture_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                fixture_proc.kill()
                fixture_proc.wait(timeout=5)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="在 19066 合成数据实例上运行 UI/UX 巡检")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"目标合成实例地址（默认 {DEFAULT_BASE_URL}，禁止 19065）")
    parser.add_argument("--page", default="", help="只跑指定页的状态（如 board、calendar、settings，逗号分隔）")
    parser.add_argument("--ids", default="", help="只跑指定编号的状态（如 BOARD-04,CAL-02，逗号分隔）")
    parser.add_argument("--states-file", default=str(DEFAULT_STATES_FILE), help="状态清单 JSON 路径")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="巡检输出目录（不入 git）")
    parser.add_argument("--start-fixture", action="store_true", help="自动启动并清理隔离的合成数据实例")
    parser.add_argument("--data-dir", default="", help="可选的合成数据目录（禁止真实目录）")
    parser.add_argument("--versions", default="default", choices=["default", "next", "legacy"],
                        help="加载每个页面前写入 workbench.ui.pageVersions：next=全部新版，legacy=全部旧版，default=不写入（默认）")
    args = parser.parse_args(argv)

    try:
        report = run_patrol(
            base_url=args.base_url,
            states_file=Path(args.states_file),
            out_dir=Path(args.out_dir),
            page_filter=args.page or None,
            start_fixture=args.start_fixture,
            data_dir=Path(args.data_dir) if args.data_dir else None,
            versions=args.versions,
            state_ids=args.ids or None,
        )
    except Exception as exc:
        print(f"巡检失败：{exc}", file=sys.stderr)
        return 1

    print(
        f"PATROL_DONE states={report['states_count']} findings={report['total_findings']} "
        f"axe_violations={report['total_axe_violations']} unreachable={len(report['unreachable_states'])} report={Path(args.out_dir) / 'report.md'}"
    )
    return 1 if report["unreachable_states"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
