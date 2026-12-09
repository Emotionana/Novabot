"""把模型回复拆成像手机聊天那样的一条条消息。

不是固定回几句：按句子、分句、换行和显式 ||| 拆；短句合并，长句才在
逗号/分号处断开发送。URL、代码块、@ 和数字不拆。
"""

from __future__ import annotations

import re

STRONG = "。！？!?…~～"
WEAK = "，、；：,;:"
CLOSERS = "”’」』）)]】》"


def _clean(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text or "")
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    return text.strip()


def _protect(text: str) -> bool:
    return (
        "```" in text
        or "http://" in text
        or "https://" in text
        or "<!--" in text
        or "<sticker:" in text
        or "<file:" in text
    )


def _split_long_piece(piece: str, target: int) -> list[str]:
    """只有一句话真的过长时才拆；普通句子整句保留。"""
    hard = max(80, int(target) * 2)
    if len(piece) <= hard:
        return [piece]
    if _protect(piece):
        return [piece]
    chunks: list[str] = []
    buf = ""
    soft = max(12, int(target))
    for ch in piece:
        buf += ch
        if (ch in WEAK and len(buf) >= soft) or len(buf) >= hard:
            chunks.append(buf.strip())
            buf = ""
    if buf.strip():
        chunks.append(buf.strip())
    return [c for c in chunks if c]


def split_natural(
    text: str,
    max_chars: int = 38,
    max_parts: int = 4,
    *,
    min_chars: int = 4,
    merge_short: bool = True,
    clean_md: bool = True,
) -> list[str]:
    """按完整句子和段落装箱；不在一句话中间按逗号硬切。"""
    text = _clean(text) if clean_md else (text or "").strip()
    if not text:
        return []
    max_chars = max(8, int(max_chars or 38))
    max_parts = max(1, int(max_parts or 4))

    # 作者/人格卡显式写的 ||| 优先
    if "|||" in text:
        pieces = [p.strip() for p in re.split(r"\s*\|\|\|\s*", text) if p.strip()]
        return pieces[:max_parts]

    # 代码/链接整段发，避免拆坏
    if _protect(text):
        return [text][:max_parts]

    # 段落是语义边界：空行强制分段，单换行也当句子边界。
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text]

    def sentences_of(paragraph: str) -> list[str]:
        rows = re.split(r"(?<=[。！？!?…~～])\s*|\n+", paragraph)
        return [r.strip() for r in rows if r.strip()]

    def pack(units: list[str]) -> list[str]:
        out: list[str] = []
        buf = ""
        for unit in units:
            if not buf:
                buf = unit
            elif len(buf) + len(unit) <= max_chars:
                # 模型换行后，英文/数字词可能被拼成 Helloworld。
                # 只在边界确实是文字字符时补一个空格；中文和标点不受影响。
                left = buf[-1]
                right = unit[0]
                punctuation = "，。！？、；：,.!?;:"
                if (left not in punctuation and right not in punctuation
                        and left != " " and right != " "
                        and ((left.isascii() and left.isalnum()) or (right.isascii() and right.isalnum()))):
                    buf += " "
                buf += unit
            else:
                out.append(buf)
                buf = unit
        if buf:
            out.append(buf)
        return out

    merged: list[str] = []
    for paragraph in paragraphs:
        units: list[str] = []
        for sentence in sentences_of(paragraph):
            units.extend(_split_long_piece(sentence, max_chars))
        if not units:
            continue
        # 段落之间不合并；段内按句子装箱。
        merged.extend(pack(units))

    # 段内短句合并，避免“嗯。”“哦。”各占一条。
    if merge_short:
        compact: list[str] = []
        for part in merged:
            if compact and len(part) <= 3 and len(compact[-1]) + len(part) <= max_chars:
                compact[-1] += part
            else:
                compact.append(part)
        merged = compact

    # 超过最大条数时，合并最短的相邻两条（不丢内容）。
    while len(merged) > max_parts:
        idx = min(range(len(merged) - 1), key=lambda i: len(merged[i]) + len(merged[i + 1]))
        merged[idx] = (merged[idx] + merged[idx + 1]).strip()
        merged.pop(idx + 1)

    out: list[str] = []
    for p in merged:
        p = p.strip()
        if not p or not re.search(r"[\w\u4e00-\u9fff]", p):
            continue
        out.append(p)
    return out[:max_parts] or [text]
