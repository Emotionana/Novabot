"""把模型回复拆成像手机聊天那样的一条条消息。

原则：
- 显式 ||| 优先拆条；代码/链接/标签整段保护不拆；
- 模型主动换行的每一行视为一条自然消息，不再拆完又硬粘回一行；
- 只有单行过长时才按句末标点/弱标点拆分；
- 超出 max_parts 或合并极短碎片时，用换行符 \\n 连接，确保始终保留清晰断句。
"""

from __future__ import annotations

import re

STRONG = "。！？!?…~～"
WEAK = "，、；：,;:"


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
    if len(piece) <= hard or _protect(piece):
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


def _split_line(line: str, max_chars: int) -> list[str]:
    """单行未超长直接整行保留；超长时先按句末标点拆，再按长度装箱。"""
    if len(line) <= max_chars or _protect(line):
        return [line]
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?…~～])\s*", line) if s.strip()]
    units: list[str] = []
    for sentence in sentences:
        units.extend(_split_long_piece(sentence, max_chars))
    if not units:
        return [line]

    out: list[str] = []
    buf = ""
    for unit in units:
        if not buf:
            buf = unit
        elif len(buf) + len(unit) <= max_chars:
            buf += unit
        else:
            out.append(buf)
            buf = unit
    if buf:
        out.append(buf)
    return out


def split_natural(
    text: str,
    max_chars: int = 38,
    max_parts: int = 4,
    *,
    min_chars: int = 4,
    merge_short: bool = True,
    clean_md: bool = True,
) -> list[str]:
    """按模型自然换行与句子长度拆条，合并时始终保留 \\n 断句。"""
    _ = min_chars
    text = _clean(text) if clean_md else (text or "").strip()
    if not text:
        return []
    max_chars = max(8, int(max_chars or 38))
    max_parts = max(1, int(max_parts or 4))

    # 显式 ||| 优先
    if "|||" in text:
        pieces = [p.strip() for p in re.split(r"\s*\|\|\|\s*", text) if p.strip()]
        return pieces[:max_parts]

    # 代码/链接/标记整段发，避免拆坏
    if _protect(text):
        return [text][:max_parts]

    # 尊重模型换行：每一行是一条自然消息，仅对超长单行再细分
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    merged: list[str] = []
    for ln in lines:
        merged.extend(_split_line(ln, max_chars))

    # 极短碎片合并（如单独一行“嗯”），用 \n 保留断句而不是粘连
    if merge_short:
        compact: list[str] = []
        for part in merged:
            if compact and len(part) <= 3 and len(compact[-1]) + 1 + len(part) <= max_chars:
                compact[-1] = f"{compact[-1]}\n{part}"
            else:
                compact.append(part)
        merged = compact

    # 超过最大条数时，合并最短的相邻两条，同样用 \n 保留断句
    while len(merged) > max_parts:
        idx = min(range(len(merged) - 1), key=lambda i: len(merged[i]) + len(merged[i + 1]))
        merged[idx] = f"{merged[idx]}\n{merged[idx + 1]}".strip()
        merged.pop(idx + 1)

    out: list[str] = []
    for p in merged:
        p = p.strip()
        if not p or not re.search(r"[\w\u4e00-\u9fff]", p):
            continue
        out.append(p)
    return out[:max_parts] or [text]
