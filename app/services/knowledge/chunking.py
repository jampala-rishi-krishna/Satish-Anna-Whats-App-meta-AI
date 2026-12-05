"""Paragraph/sentence-aware chunking with overlap."""

from __future__ import annotations

import re

_PARA = re.compile(r"\n\s*\n")
_SENT = re.compile(r"(?<=[.!?।])\s+")


def chunk_text(text: str, max_chars: int = 900, overlap_chars: int = 150) -> list[str]:
    """Split into chunks <= max_chars, keeping paragraphs/headings together where possible.

    Markdown headings start a new chunk so each chunk stays on one topic. A short tail of the
    previous chunk is prepended (overlap) to keep context across boundaries.
    """
    text = (text or "").strip()
    if not text:
        return []
    blocks: list[str] = []
    for para in _PARA.split(text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_chars:
            blocks.append(para)
            continue
        current = ""
        for sentence in _SENT.split(para):
            if len(current) + len(sentence) + 1 > max_chars and current:
                blocks.append(current.strip())
                current = ""
            current += sentence + " "
            while len(current) > max_chars:  # pathological very long sentence
                blocks.append(current[:max_chars].strip())
                current = current[max_chars:]
        if current.strip():
            blocks.append(current.strip())

    chunks: list[str] = []
    current = ""
    for block in blocks:
        starts_section = block.startswith("#")
        if current and (starts_section or len(current) + len(block) + 2 > max_chars):
            chunks.append(current.strip())
            tail = current[-overlap_chars:] if overlap_chars and not starts_section else ""
            tail = tail[tail.find(" ") + 1:] if " " in tail else tail
            current = (tail + "\n\n" if tail else "") + block
        else:
            current = f"{current}\n\n{block}" if current else block
    if current.strip():
        chunks.append(current.strip())
    return chunks
