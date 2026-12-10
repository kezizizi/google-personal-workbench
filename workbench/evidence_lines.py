"""归档证据行与“原文”（ADR 0042）：把模型引用的行对回归档里的真实行，并渲染进卡片。

`resolve_evidence_index` 等函数原在 llm_service，这里是它们的新家（llm_service 仍再导出）。
原文（source_text）只存归档里的原行：对不上的引用丢弃，绝不保留模型改写或编造的文字。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, List

SOURCE_TEXT_LIMIT = 3000
TRUNCATED_NOTE = "…（其余见归档）"
_STAMP = re.compile(r"\b(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2})?)")


def _evidence_key(line: str) -> str:
    """证据行的比对口径：NFKC 归一、去掉行首列表符、压缩空白，其余必须逐字一致。"""
    text = unicodedata.normalize("NFKC", str(line or ""))
    return re.sub(r"\s+", " ", re.sub(r"^\s*[-*•·]\s*", "", text)).strip()


def resolve_evidence_index(lines: List[str], quote: Any) -> int:
    """把模型引用的证据对回输入里的那一行，返回行号；对不上或有歧义返回 -1。

    模型常常去掉行首的「- 」或改动空白，逐字比对会把这类提案的证据清空，
    后面的审核就会把整条提案当作无证据丢掉。这里只放宽格式，不放宽内容。
    逐字相同的行优先；否则归一后必须恰好对上一行，几行都对得上（不同会话里
    同一分钟的同一句话）就当作无法确认，宁可没有证据也不张冠李戴。
    """
    text = str(quote or "")
    exact = [index for index, line in enumerate(lines) if line == text] if text.strip() else []
    if exact:
        return exact[0] if len(exact) == 1 else -1
    key = _evidence_key(text)
    if not key:
        return -1
    hits = [index for index, line in enumerate(lines) if _evidence_key(line) == key]
    return hits[0] if len(hits) == 1 else -1


def resolve_evidence_line(lines: List[str], quote: Any) -> str:
    index = resolve_evidence_index(lines, quote)
    return lines[index] if index >= 0 else ""


def resolve_source_lines(lines: List[str], quotes: Any) -> List[str]:
    """模型给的 source_text 逐行对回归档，返回归档里的原行（去重、按时间排序）；对不上或有歧义的丢弃。"""
    if not isinstance(quotes, list):
        return []
    found = [resolve_evidence_line(lines, quote) for quote in quotes[:200] if isinstance(quote, str)]
    return merge_source_lines([], [line for line in found if line.strip()])


def merge_source_lines(*groups: Iterable[str]) -> List[str]:
    """合并多批的原文行：逐字去重，按消息时间稳定排序；没有时间戳的行跟在它前一行之后。"""
    ordered = list(dict.fromkeys(line for group in groups for line in group if line))
    keyed, carry = [], ""
    for position, line in enumerate(ordered):
        stamp = _STAMP.search(line)
        carry = f"{stamp[1]} {stamp[2][:5]}" if stamp else carry
        keyed.append((carry, position, line))
    return [line for _, _, line in sorted(keyed)]


def clip_source_text(text: str, limit: int = SOURCE_TEXT_LIMIT) -> str:
    """原文总长不超过 limit：整行保留，放不下的从行尾截断并注明“其余见归档”。"""
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    kept: List[str] = []
    size = 0
    for line in text.splitlines():
        if size + len(line) + 1 > limit:
            room = limit - size - 1
            if not kept and room > 0:
                kept.append(line[:room])
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join(kept).rstrip() + "\n" + TRUNCATED_NOTE


def background_with_source(background: str, source_text: str) -> str:
    """新卡背景：已有的概括在前，“原文”段落在后。"""
    clipped = clip_source_text(source_text)
    if not clipped:
        return background
    return "\n\n".join(part for part in (background, "原文：\n" + clipped) if part)


def progress_with_source(progress: str, source_text: str) -> str:
    """追加的进展：摘要在前，原文引用块在后（每行带发言人与时间）。"""
    clipped = clip_source_text(source_text)
    if not clipped:
        return progress
    quote = "\n".join(f"> {line}" for line in clipped.splitlines())
    return f"{progress}\n{quote}" if progress else quote
