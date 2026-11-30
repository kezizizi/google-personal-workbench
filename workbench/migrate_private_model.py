#!/usr/bin/env python3
"""把旧的私用主力模型配置迁移到设置页 section#settings-panel-model。

只在本机私用档位手动执行；商业包与隔离预览会直接拒绝。命令可审计、幂等：

    python workbench/migrate_private_model.py --dry-run --json   # 只预览
    python workbench/migrate_private_model.py --json             # 执行迁移

写入边界：
- 接口地址 / 模型名 -> 01_state/preferences/settings.json（私用，已被 .gitignore 忽略）
- API 密钥         -> 01_state/preferences/credentials.dpapi.json（Windows DPAPI 密封）

报告只包含脱敏指纹（sha256 前 10 位）与长度，不含明文密钥。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import onboarding  # noqa: E402


def stored_key_fingerprint(provider: str) -> str:
    """Re-read the sealed credential locally and return its non-reversible fingerprint."""
    if not provider:
        return ""
    try:
        value = onboarding.credential(provider)
    except Exception:
        return ""
    return onboarding._key_fingerprint(value)


def human_report(report: dict) -> str:
    state = report.get("state")
    title = {
        "already_configured": "目标已有有效配置，保持原样（未改动）",
        "migrate": "发现旧私用配置，可迁移",
        "no_legacy": "未发现旧的私用模型配置",
        "unsupported_profile": "当前不是私用档位，拒绝执行",
        "unsupported_mode": "隔离预览不读写私用凭据，拒绝执行",
    }.get(state, state or "未知状态")
    lines = [f"状态：{title}"]
    if report.get("provider"):
        lines.append(f"服务商：{report['provider']}")
    if report.get("model"):
        lines.append(f"模型名：{report['model']}")
    if report.get("custom_api"):
        lines.append(f"接口地址：{report['custom_api']}")
    if report.get("key_fingerprint"):
        lines.append(f"密钥指纹（sha256 前 10 位）：{report['key_fingerprint']}")
    if report.get("stored_key_fingerprint"):
        lines.append(f"落盘后复核指纹：{report['stored_key_fingerprint']}")
    if report.get("target_settings"):
        lines.append(f"设置写入：{report['target_settings']}")
    if report.get("target_credentials"):
        lines.append(f"密钥写入：{report['target_credentials']}")
    if report.get("dry_run"):
        lines.append("本次为 --dry-run，未写入任何内容。")
    if report.get("error"):
        lines.append(f"错误：{report['error']}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="迁移旧私用主力模型配置到设置页（可审计、幂等）")
    parser.add_argument("--dry-run", action="store_true", help="只输出将要写入的内容，不落盘")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出，便于脚本核对")
    args = parser.parse_args(argv)

    report = onboarding.migrate_private_model(dry_run=args.dry_run)
    if report.get("applied"):
        report["stored_key_fingerprint"] = stored_key_fingerprint(report.get("provider", ""))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(human_report(report))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
