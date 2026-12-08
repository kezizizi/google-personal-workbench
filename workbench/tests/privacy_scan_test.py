"""公开版隐私门禁：已跟踪文件里不得出现作者的真实个人信息。

规则分两层：

1. **形态规则**：邮箱、真实 `wxid_` 串、本机用户目录路径、Google 日历 / Drive ID 形态；
2. **摘要表**：已经从公开版移除的真实串（作者姓名与邮箱、真实微信会话名、本机路径片段）
   只以 `(窗口长度, SHA-256, 说明)` 登记，源码里不出现这些字面量——与
   `scripts/package_release.py` 的发行包守卫同一思路。首字符只用来定位候选窗口；
   摘要表只认「独立出现」的串（前面是引号、括号、空白等非文字字符），
   这样不必对每个字符算一遍哈希。

测试与示例里故意使用的占位值必须显式登记在 `WHITELIST`；新增夹具先登记，不要放宽规则。

扫描对象是 `git ls-files` 列出的全部已跟踪文件，排除依赖锁文件 `package-lock.json`。
只看当前树，不碰 git 历史（历史清洗见 issue #2）。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
SELF = "workbench/tests/privacy_scan_test.py"

# 依赖锁文件体积大且不含个人数据，按工单要求排除。
# 排除本文件：它按设计内置「真实形态」的植入样本（全部是合成值），否则会扫到自己。
EXCLUDED_FILES = frozenset({"package-lock.json", SELF})
BINARY_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp",
    ".zip", ".mp4", ".mov", ".woff", ".woff2", ".ttf", ".otf",
})
# 没有 git 可执行文件时的兜底遍历：跳过生成物、依赖与测试临时目录。
SKIPPED_DIRECTORIES = frozenset({".git", "node_modules", "dist", "__pycache__"})
SKIPPED_PREFIXES = (".workbench-test",)

# 夹具白名单：测试与文档示例里故意使用的占位值。白名单按规则分组，
# 每一条都是中性占位（RFC 2606 保留域名、示例用户目录、夹具 wxid）。
WHITELIST = {
    "邮箱": frozenset({"git@github.com"}),
    "邮箱域名": frozenset({"example.com", "example.invalid", "example.org", "example.net"}),
    "wxid": frozenset({"wxid_a", "wxid_b", "wxid_c", "wxid_fixture", "wxid_m", "wxid_z"}),
    "本机用户目录": frozenset({"example"}),
    "日历 ID": frozenset(),
    "Drive ID": frozenset(),
}

EMAIL = re.compile(r"(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
WXID = re.compile(r"(?i)\bwxid_[a-z0-9_-]{2,}")
USER_HOME = re.compile(r"(?i)(?<![\w.])[a-z]:[\\/]+users[\\/]+([^\\/\s\"'<>|]+)")
CALENDAR_ID = re.compile(r"(?i)\b[A-Za-z0-9._%+-]+@group\.calendar\.google\.com\b")
DRIVE_ID = re.compile(r"(?i)drive\.google\.com/[^\s\"')]*(?:folders|file/d)/[A-Za-z0-9_-]{10,}")

# 已移除的真实串：只登记窗口长度、SHA-256 与说明。键是首字符，只用于定位候选窗口；
# 完整串不在源码里出现。新增一条 = 新增一个不能再进仓库的真实串。
MARKERS = {
    "高": ((3, "8409aea93252429074e8d47b47c501021937cdd5ba066ba1a7d8b48361ad5a30", "作者姓名"),),
    "李": ((3, "c2bdbde8b6f9402dc91a14b079e831ff0f31d2f5ad9caa67f8623723da30af0c", "真实私聊会话名"),),
    "照": ((4, "aaf3d1e7775d6bd77421f4c6b8ca487136750c1d10f87f9bef09d9e2baf36726", "真实私聊昵称"),),
    "z": ((8, "0377398d9dad332c37401170400db8d534a4f4a3f3e0be9f2fde6d7a1d86fd22", "真实仅归档子目录"),),
    "家": ((4, "a613133f4fa831fa3f7331e6d47767a8a7157abda63be49690e23e5698086dc6", "真实私聊会话名"),),
    "军": (
        (3, "e52d01e7726073c9db6518cf182d8c0e51e5776ee0d92ae6e40c16741cc06923", "真实群聊名"),
        (9, "5c849590133e68761f62164b50b41f89461765c42aef44ad8c012efb1deafd04", "真实群聊名"),
    ),
    "北": (
        (3, "d6eb008ebf517535570c9e6198cd0ee9591f19c26bcba2ac5014b7110b1d9929", "真实群聊关键词"),
        (9, "5e79b2d70b2370c363e6c375aeab0af689f89e8c5b8bde4c9123dc0408f3bdb3", "真实群聊名"),
    ),
    "【": ((10, "c889120f1f200d1b21f928ab5974f1e79b3ef0cf4735fd978be53d7d7d515c1d", "真实群聊名"),),
    "清": ((5, "566469aec14f6daedcd14ac50cebd7d102eb31aba9b57d2ec5b1257d3aa0a51a", "真实群聊名"),),
    "泡": ((9, "81726377e40faf468b3163e04847d88925cf8a295931dbd3f0202681fd4ded8a", "真实群聊名"),),
    "元": ((5, "ffae6793e6dcd48d177df376c418c1fa2a30e08bf27045eb05765ccf0256ad99", "真实群聊关键词"),),
    "支": ((5, "f41b2bc32c395aa41cbe48d3a3993b45d87ce586bf1e342cc13b83b61c2c933b", "真实群聊名"),),
    "4": (
        (20, "89bbf2eb81465fc2504f1aa35eb1037e55e084bd1c661bda277590f0c247449f", "真实群聊 ID"),
        (20, "79f4b74d0de157fa606a8487447f62c48d815a5346ba49061933f0f4e737dd41", "真实群聊 ID"),
    ),
    "e": (
        (7, "f0674f82e68acc2bfac6abf014a0c9021aeb8791373f28c623536244d11822f5", "作者本机路径片段"),
        (7, "f9edd1e2fe83cd04f60332e816004c11d62d73cd00a5d6c7e5aa3b484908ac7d", "作者本机路径片段"),
    ),
    "k": (
        (17, "92aa1f733c5964348065b809dfbfabda52d20fab620d0606788aaa23963e0519", "作者本机路径片段"),
        (17, "1b3480c99e203cb3064ca53839325ad0cce6ed40b7440b13b0f0fa762c2c9cf7", "作者本机路径片段"),
    ),
    "g": (
        (8, "20116eb8214ed72900aa6ffcc6d20558afba79718422c32a11276be47ede4cca", "作者邮箱前缀"),
        (22, "76e11d311b9ebb8fd8ee8ca277dc681382d15a6869f3bcbf0d78aa33f75075e4", "作者邮箱"),
    ),
    # 金丝雀：合成串，只用于自检摘要表这条规则真的会红，不是任何真实人名。
    "金": ((7, "1688b25c4e242d7bb33e3b6d4c3832e839dd273d3982f1e9ddf281b88c7dddd9", "金丝雀探针"),),
}
_MARKER_START = re.compile(
    r"(?<![0-9A-Za-z_\u3400-\u9fff])[" + re.escape("".join(MARKERS)) + "]"
)


class Finding(NamedTuple):
    """一处命中：文件相对路径、行号、规则说明、命中片段。"""

    path: str
    line: int
    label: str
    excerpt: str


def _variants(content):
    """同一段文本的写法变体，转义或双反斜杠书写的串也能命中。"""
    yield content

    def decode_escape(match):
        value = next(group for group in match.groups() if group is not None)
        codepoint = int(value, 16)
        if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
            return match.group(0)
        return chr(codepoint)

    unescaped = re.sub(r"\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|x([0-9a-fA-F]{2}))",
                       decode_escape, content)
    if unescaped != content:
        yield unescaped
    collapsed = content.replace(r"\\", "\\")
    if collapsed != content:
        yield collapsed


def _line_of(text, index):
    return text.count("\n", 0, index) + 1


def _marker_hits(text):
    lowered = text.lower()
    for match in _MARKER_START.finditer(lowered):
        for length, digest, label in MARKERS[match.group(0)]:
            window = lowered[match.start():match.start() + length]
            if len(window) == length and hashlib.sha256(window.encode("utf-8")).hexdigest() == digest:
                yield match.start(), label, window


def _keep(findings, name, variant, index, label, excerpt):
    findings.setdefault((index, label),
                        Finding(name, _line_of(variant, index), label, excerpt))


def scan_text(content, name="<文本>"):
    """扫描一段文本，返回按位置排序的命中列表。"""
    findings = {}
    for variant in _variants(content):
        for match in EMAIL.finditer(variant):
            value = match.group(0)
            if value in WHITELIST["邮箱"]:
                continue
            if value.rsplit("@", 1)[-1].lower() in WHITELIST["邮箱域名"]:
                continue
            _keep(findings, name, variant, match.start(), "邮箱地址", value)
        for match in WXID.finditer(variant):
            if match.group(0).lower() in WHITELIST["wxid"]:
                continue
            _keep(findings, name, variant, match.start(), "微信 wxid", match.group(0))
        for match in USER_HOME.finditer(variant):
            if match.group(1).lower() in WHITELIST["本机用户目录"]:
                continue
            _keep(findings, name, variant, match.start(), "本机用户目录路径", match.group(0))
        for pattern, label in ((CALENDAR_ID, "日历 ID"), (DRIVE_ID, "Drive ID")):
            for match in pattern.finditer(variant):
                if match.group(0) in WHITELIST[label]:
                    continue
                _keep(findings, name, variant, match.start(), label, match.group(0))
        for index, label, window in _marker_hits(variant):
            _keep(findings, name, variant, index, label, window)
    return [findings[key] for key in sorted(findings)]


def _is_text(path):
    if path.suffix.lower() in BINARY_SUFFIXES:
        return False
    try:
        with path.open("rb") as handle:
            return b"\0" not in handle.read(8192)
    except OSError:
        return False


def tracked_files():
    """已跟踪文件（排除 lock 文件）；没有 git 时退回遍历仓库。"""
    git = shutil.which("git")
    if git:
        result = subprocess.run([git, "-c", "core.quotepath=false", "ls-files", "-z"],
                                cwd=ROOT, capture_output=True, check=False)
        if result.returncode == 0:
            names = result.stdout.decode("utf-8").split("\0")
            return [ROOT / name for name in names
                    if name and name not in EXCLUDED_FILES and (ROOT / name).is_file()]
    found = []
    for path in ROOT.rglob("*"):
        relative = path.relative_to(ROOT)
        if not path.is_file() or relative.as_posix() in EXCLUDED_FILES:
            continue
        if any(part in SKIPPED_DIRECTORIES for part in relative.parts):
            continue
        if any(part.startswith(SKIPPED_PREFIXES) for part in relative.parts):
            continue
        found.append(path)
    return found


def read_text(path):
    """按仓库惯例读 UTF-8；旧文件可能是 GBK，最后退回 latin-1 保证字节逐一可见。"""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def scan_path(path):
    if not _is_text(path):
        return []
    return scan_text(read_text(path), path.relative_to(ROOT).as_posix())


def format_findings(findings):
    lines = [f"{finding.path}:{finding.line}: {finding.label}（{finding.excerpt[:80]}）"
             for finding in findings[:40]]
    if len(findings) > 40:
        lines.append(f"…其余 {len(findings) - 40} 处未列出")
    return "发现个人信息：\n" + "\n".join(lines)


class PrivacyScanTests(unittest.TestCase):
    def test_tracked_files_carry_no_personal_identifiers(self):
        findings = []
        for path in tracked_files():
            findings.extend(scan_path(path))
        self.assertEqual(findings, [], format_findings(findings))

    def test_planted_real_shaped_samples_are_detected(self):
        # 植入样本：形状与真实个人信息一致，值全部是合成的。
        samples = {
            "someone.private@gmail.com": "邮箱地址",
            "wxid_8k2m4n6p8q0r1s": "微信 wxid",
            r"D:\Users\zhangsan\Documents\archive": "本机用户目录路径",
            "C:/Users/zhangsan/AppData/Local": "本机用户目录路径",
            "abc123def456ghi789@group.calendar.google.com": "日历 ID",
            "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz012345": "Drive ID",
            "金丝雀探针会话": "金丝雀探针",
        }
        for sample, label in samples.items():
            with self.subTest(label=label, sample=sample):
                labels = {finding.label for finding in scan_text(sample)}
                self.assertIn(label, labels)

    def test_whitelisted_placeholders_stay_green(self):
        for value in sorted(WHITELIST["邮箱"] | {f"nobody@{domain}"
                                                 for domain in WHITELIST["邮箱域名"]}):
            self.assertEqual(scan_text(value), [], value)
        for value in sorted(WHITELIST["wxid"]):
            self.assertEqual(scan_text(value), [], value)
        for value in sorted(WHITELIST["本机用户目录"]):
            self.assertEqual(scan_text(rf"C:\Users\{value}\.personal-workbench"), [], value)


if __name__ == "__main__":
    unittest.main(verbosity=2)
