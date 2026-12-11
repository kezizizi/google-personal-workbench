"""Verify WCAG AA contrast and pairwise Delta-E separation from tokens.css.

Stdlib only (Python 3.15). Exits non-zero if any check fails.
"""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path

TOKENS_PATH = Path(__file__).resolve().parent / "tokens.css"
NEXT_TOKENS_PATH = Path(__file__).resolve().parents[3] / "src" / "styles" / "next-tokens.css"


def parse_tokens(css_text: str, selector: str = r":root") -> dict[str, str]:
    block_match = re.search(rf"{selector}\s*\{{([^}}]*)\}}", css_text, re.DOTALL)
    scope = block_match.group(1) if block_match else css_text
    tokens: dict[str, str] = {}
    for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", scope, re.IGNORECASE):
        tokens[m.group(1).strip()] = m.group(2).strip()
    return tokens


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    h = value.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        raise ValueError(f"Unsupported color format: {value}")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def chan(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def contrast_ratio(c1: str, c2: str) -> float:
    l1 = relative_luminance(hex_to_rgb(c1))
    l2 = relative_luminance(hex_to_rgb(c2))
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def rgb_to_lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    def lin(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = lin(rgb[0]), lin(rgb[1]), lin(rgb[2])
    # sRGB to XYZ (D65)
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.00000
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else (7.787 * t) + (16 / 116)

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e_76(c1: str, c2: str) -> float:
    l1, a1, b1 = rgb_to_lab(hex_to_rgb(c1))
    l2, a2, b2 = rgb_to_lab(hex_to_rgb(c2))
    return math.sqrt((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)


def delta_e_2000(c1: str, c2: str) -> float:
    l1, a1, b1 = rgb_to_lab(hex_to_rgb(c1))
    l2, a2, b2 = rgb_to_lab(hex_to_rgb(c2))
    c_1 = math.hypot(a1, b1)
    c_2 = math.hypot(a2, b2)
    c_bar = 0.5 * (c_1 + c_2)
    c_bar7 = c_bar ** 7
    g = 0.5 * (1 - math.sqrt(c_bar7 / (c_bar7 + 25 ** 7)))
    a1_p = (1 + g) * a1
    a2_p = (1 + g) * a2
    c1_p = math.hypot(a1_p, b1)
    c2_p = math.hypot(a2_p, b2)

    def hp(b_val: float, a_p: float) -> float:
        if b_val == 0 and a_p == 0:
            return 0.0
        ang = math.degrees(math.atan2(b_val, a_p))
        return ang + 360 if ang < 0 else ang

    h1_p = hp(b1, a1_p)
    h2_p = hp(b2, a2_p)
    dl_p = l2 - l1
    dc_p = c2_p - c1_p
    if c1_p * c2_p == 0:
        dh_p = 0.0
    elif abs(h2_p - h1_p) <= 180:
        dh_p = h2_p - h1_p
    elif h2_p - h1_p > 180:
        dh_p = h2_p - h1_p - 360
    else:
        dh_p = h2_p - h1_p + 360
    dH_p = 2 * math.sqrt(c1_p * c2_p) * math.sin(math.radians(dh_p / 2))

    l_bar_p = 0.5 * (l1 + l2)
    c_bar_p = 0.5 * (c1_p + c2_p)
    if c1_p * c2_p == 0:
        h_bar_p = h1_p + h2_p
    elif abs(h1_p - h2_p) <= 180:
        h_bar_p = 0.5 * (h1_p + h2_p)
    elif h1_p + h2_p < 360:
        h_bar_p = 0.5 * (h1_p + h2_p + 360)
    else:
        h_bar_p = 0.5 * (h1_p + h2_p - 360)

    t = (
        1
        - 0.17 * math.cos(math.radians(h_bar_p - 30))
        + 0.24 * math.cos(math.radians(2 * h_bar_p))
        + 0.32 * math.cos(math.radians(3 * h_bar_p + 6))
        - 0.20 * math.cos(math.radians(4 * h_bar_p - 63))
    )
    dtheta = 30 * math.exp(-(((h_bar_p - 275) / 25) ** 2))
    c_bar_p7 = c_bar_p ** 7
    r_c = 2 * math.sqrt(c_bar_p7 / (c_bar_p7 + 25 ** 7))
    l_term = (l_bar_p - 50) ** 2
    s_l = 1 + (0.015 * l_term) / math.sqrt(20 + l_term)
    s_c = 1 + 0.045 * c_bar_p
    s_h = 1 + 0.015 * c_bar_p * t
    r_t = -math.sin(math.radians(2 * dtheta)) * r_c
    return math.sqrt(
        (dl_p / s_l) ** 2
        + (dc_p / s_c) ** 2
        + (dH_p / s_h) ** 2
        + r_t * (dc_p / s_c) * (dH_p / s_h)
    )


def main() -> int:
    css_text = TOKENS_PATH.read_text(encoding="utf-8")
    tokens = parse_tokens(css_text, r":root")
    celadon_overrides = parse_tokens(css_text, r'\[data-theme="celadon"\]')
    celadon_tokens = {**tokens, **celadon_overrides}
    failures: list[str] = []

    print("=== 1. Text & Surface Contrast Checks ===")
    text_checks = [
        ("text-primary on bg-surface", "--text-primary", "--bg-surface", 4.5),
        ("text-primary on bg-canvas", "--text-primary", "--bg-canvas", 4.5),
        ("text-secondary on bg-surface", "--text-secondary", "--bg-surface", 4.5),
        ("text-secondary on bg-canvas", "--text-secondary", "--bg-canvas", 4.5),
        ("text-muted on bg-surface", "--text-muted", "--bg-surface", 4.5),
        ("text-muted on bg-canvas", "--text-muted", "--bg-canvas", 4.5),
        ("text-placeholder on bg-surface", "--text-placeholder", "--bg-surface", 4.5),
        ("text-disabled on bg-surface-soft", "--text-disabled", "--bg-surface-soft", 3.0),
        ("text-on-anchor on bg-anchor", "--text-on-anchor", "--bg-anchor", 4.5),
        ("text-on-anchor on bg-anchor-hover", "--text-on-anchor", "--bg-anchor-hover", 4.5),
        ("text-on-anchor on bg-anchor-active", "--text-on-anchor", "--bg-anchor-active", 4.5),
        ("text-primary on bg-selected", "--text-primary", "--bg-selected", 4.5),
        ("text-link on bg-surface", "--text-link", "--bg-surface", 4.5),
        ("text-link on bg-canvas", "--text-link", "--bg-canvas", 4.5),
        ("danger-text on danger-bg", "--danger-text", "--danger-bg", 4.5),
        ("danger-text on bg-surface", "--danger-text", "--bg-surface", 4.5),
        ("bg-surface on danger-solid", "--bg-surface", "--danger-solid", 4.5),
    ]
    for label, fg_k, bg_k, target in text_checks:
        ratio = contrast_ratio(tokens[fg_k], tokens[bg_k])
        ok = ratio >= target
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}: {ratio:.2f}:1 (min {target}:1)")
        if not ok:
            failures.append(f"{label} ({ratio:.2f}:1 < {target}:1)")

    print("\n=== 2. Control & Focus Border Contrast Checks (min 3.0:1) ===")
    border_checks = [
        ("border-control on bg-surface", "--border-control", "--bg-surface", 3.0),
        ("border-control on bg-canvas", "--border-control", "--bg-canvas", 3.0),
        ("border-focus on bg-surface", "--border-focus", "--bg-surface", 3.0),
        ("border-focus on bg-canvas", "--border-focus", "--bg-canvas", 3.0),
        ("border-selected-bar on bg-selected", "--border-selected-bar", "--bg-selected", 3.0),
    ]
    for label, fg_k, bg_k, target in border_checks:
        ratio = contrast_ratio(tokens[fg_k], tokens[bg_k])
        ok = ratio >= target
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}: {ratio:.2f}:1 (min {target}:1)")
        if not ok:
            failures.append(f"{label} ({ratio:.2f}:1 < {target}:1)")

    print("\n=== 3. Status Text (>=4.5:1) & Icon (>=3.0:1) Contrast Checks ===")
    statuses = [
        "in-progress",
        "pending",
        "blocked",
        "needs-verification",
        "needs-decision",
        "done",
        "overdue",
        "archived",
    ]
    for st in statuses:
        bg = tokens[f"--status-{st}-bg"]
        tx = tokens[f"--status-{st}-text"]
        ic = tokens[f"--status-{st}-icon"]
        r_tx = contrast_ratio(tx, bg)
        r_ic = contrast_ratio(ic, bg)
        ok_tx = r_tx >= 4.5
        ok_ic = r_ic >= 3.0
        print(
            f"  [{'PASS' if ok_tx else 'FAIL'}] {st} text: {r_tx:.2f}:1 | "
            f"[{'PASS' if ok_ic else 'FAIL'}] icon: {r_ic:.2f}:1"
        )
        if not ok_tx:
            failures.append(f"{st} text ({r_tx:.2f}:1 < 4.5:1)")
        if not ok_ic:
            failures.append(f"{st} icon ({r_ic:.2f}:1 < 3.0:1)")

    print("\n=== 4. 8-Status Soft Background Pairwise Delta-E Matrix (min 8.0) ===")
    short = {
        "in-progress": "prog",
        "pending": "pend",
        "blocked": "blok",
        "needs-verification": "veri",
        "needs-decision": "decs",
        "done": "done",
        "overdue": "over",
        "archived": "arch",
    }
    header = "      " + " ".join(f"{short[s]:>6}" for s in statuses)
    print(header)
    for i, s1 in enumerate(statuses):
        row = [f"{short[s1]:>5} "]
        for j, s2 in enumerate(statuses):
            if j <= i:
                row.append(f"{'--':>6}")
            else:
                de = delta_e_76(tokens[f"--status-{s1}-bg"], tokens[f"--status-{s2}-bg"])
                de2k = delta_e_2000(tokens[f"--status-{s1}-bg"], tokens[f"--status-{s2}-bg"])
                val = min(de, de2k)
                row.append(f"{val:6.1f}")
                if val < 8.0:
                    failures.append(f"Delta-E({s1}, {s2}) = {val:.2f} < 8.0")
        print(" ".join(row))

    print("\n=== 5. Neutral Surface Pairwise Delta-E Checks (DE76 min 5.5) ===")
    neutral_pairs = [
        ("--bg-fill", "--bg-selected", 5.5),
        ("--bg-weekend", "--status-archived-bg", 5.5),
    ]
    for k1, k2, target in neutral_pairs:
        de = delta_e_76(tokens[k1], tokens[k2])
        de2k = delta_e_2000(tokens[k1], tokens[k2])
        ok = de >= target
        print(f"  [{'PASS' if ok else 'FAIL'}] {k1} vs {k2}: DE76 = {de:.2f} (DE2000 = {de2k:.2f}, min {target})")
        if not ok:
            failures.append(f"Neutral DE76({k1}, {k2}) = {de:.2f} < {target}")

    print("\n=== 6. 8-Category Contrast (>=3.0:1) & Pairwise Delta-E (DE76 min 10.0) ===")
    categories = ["slate", "teal", "sky", "indigo", "plum", "ochre", "terracotta", "olive"]
    for cat in categories:
        c_val = tokens[f"--cat-{cat}"]
        r_surf = contrast_ratio(c_val, tokens["--bg-surface"])
        r_canv = contrast_ratio(c_val, tokens["--bg-canvas"])
        ok = r_surf >= 3.0 and r_canv >= 3.0
        print(f"  [{'PASS' if ok else 'FAIL'}] cat-{cat}: surface {r_surf:.2f}:1 | canvas {r_canv:.2f}:1 (min 3.0:1)")
        if not ok:
            failures.append(f"cat-{cat} contrast (surface {r_surf:.2f}:1, canvas {r_canv:.2f}:1 < 3.0:1)")
    min_cat_de = float("inf")
    for i, c1 in enumerate(categories):
        for c2 in categories[i + 1 :]:
            de = delta_e_76(tokens[f"--cat-{c1}"], tokens[f"--cat-{c2}"])
            min_cat_de = min(min_cat_de, de)
            if de < 10.0:
                failures.append(f"Category DE76({c1}, {c2}) = {de:.2f} < 10.0")
    print(f"  [{'PASS' if min_cat_de >= 10.0 else 'FAIL'}] 8-category min pairwise DE76: {min_cat_de:.2f} (min 10.0)")

    print("\n=== 7. Global Themes (v1.2 Butter-Cream & Celadon): Contrast, Neutral & 8-Status Separation ===")
    for theme_label, th in [("Butter-Cream (default)", tokens), ("Celadon ([data-theme='celadon'])", celadon_tokens)]:
        print(f"  -- Theme: {theme_label} --")
        theme_text_checks = [
            ("text-primary on bg-canvas", "--text-primary", "--bg-canvas", 4.5),
            ("text-primary on bg-surface", "--text-primary", "--bg-surface", 4.5),
            ("text-secondary on bg-canvas", "--text-secondary", "--bg-canvas", 4.5),
            ("text-secondary on bg-surface", "--text-secondary", "--bg-surface", 4.5),
            ("text-muted on bg-canvas", "--text-muted", "--bg-canvas", 4.5),
            ("text-muted on bg-surface", "--text-muted", "--bg-surface", 4.5),
            ("text-placeholder on bg-surface", "--text-placeholder", "--bg-surface", 4.5),
            ("text-disabled on bg-surface-soft", "--text-disabled", "--bg-surface-soft", 3.0),
            ("text-primary on bg-selected", "--text-primary", "--bg-selected", 4.5),
            ("border-control on bg-canvas", "--border-control", "--bg-canvas", 3.0),
            ("border-control on bg-surface", "--border-control", "--bg-surface", 3.0),
            ("border-selected-bar on bg-selected", "--border-selected-bar", "--bg-selected", 3.0),
        ]
        for lbl, fg_k, bg_k, target in theme_text_checks:
            ratio = contrast_ratio(th[fg_k], th[bg_k])
            ok = ratio >= target
            if not ok:
                failures.append(f"[{theme_label}] {lbl} ({ratio:.2f}:1 < {target}:1)")
            print(f"    [{'PASS' if ok else 'FAIL'}] {lbl}: {ratio:.2f}:1 (min {target}:1)")

        for surf_k in ["--bg-canvas", "--bg-surface"]:
            min_de = min(delta_e_76(th[surf_k], th[f"--status-{st}-bg"]) for st in statuses)
            ok_de = min_de >= 8.0
            if not ok_de:
                failures.append(f"[{theme_label}] {surf_k} min status DE76 = {min_de:.2f} < 8.0")
            print(f"    [{'PASS' if ok_de else 'FAIL'}] {surf_k} ({th[surf_k]}) min status DE76 = {min_de:.2f} (min 8.0)")

        for lbl, k1, k2 in [
            ("fill vs selected", "--bg-fill", "--bg-selected"),
            ("weekend vs archived", "--bg-weekend", "--status-archived-bg"),
        ]:
            de = delta_e_76(th[k1], th[k2])
            ok_n = de >= 5.5
            if not ok_n:
                failures.append(f"[{theme_label}] {lbl} DE76 = {de:.2f} < 5.5")
            print(f"    [{'PASS' if ok_n else 'FAIL'}] {lbl}: DE76 = {de:.2f} (min 5.5)")

    print("\n=== 8. Sync Check: tokens.css vs src/styles/next-tokens.css ===")
    next_tokens = parse_tokens(NEXT_TOKENS_PATH.read_text(encoding="utf-8"))
    # v1.2 global surface tokens await implementation PR to sync into src/styles/next-tokens.css
    v12_surface_tokens = {
        "--bg-canvas", "--bg-surface", "--bg-surface-soft",
        "--bg-fill", "--bg-selected", "--bg-weekend",
        "--bg-graph-canvas", "--border-panel",
    }
    color_keys = [
        k for k, v in tokens.items()
        if (v.startswith("#") or v.startswith("rgba("))
        and k not in v12_surface_tokens
    ]
    missing_in_next: list[str] = []
    mismatched_in_next: list[str] = []
    for k in color_keys:
        nk = f"--next-{k.lstrip('-')}"
        if nk not in next_tokens:
            missing_in_next.append(nk)
        elif next_tokens[nk].lower() != tokens[k].lower():
            mismatched_in_next.append(f"{nk}: {next_tokens[nk]} != {tokens[k]}")
    if missing_in_next or mismatched_in_next:
        for item in missing_in_next:
            failures.append(f"Missing in next-tokens.css: {item}")
        for item in mismatched_in_next:
            failures.append(f"Mismatch in next-tokens.css: {item}")
        print(f"  [FAIL] {len(missing_in_next)} missing, {len(mismatched_in_next)} mismatched")
    else:
        print(f"  [PASS] All {len(color_keys)} color/backdrop tokens match next-tokens.css")

    if failures:
        print("\nFAILED CHECKS:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("\nALL TOKEN CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
