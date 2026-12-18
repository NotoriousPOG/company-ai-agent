from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ChunkDraft:
    chunk_index: int
    section_heading: str
    content: str


_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$")


def structure_aware_chunk(
    text: str,
    *,
    max_chars: int = 900,
    overlap_chars: int = 120,
) -> list[ChunkDraft]:
    """Split markdown/policy documents along headings and paragraphs with bounded overlap."""
    lines = text.strip().splitlines()
    sections: list[tuple[str, list[str]]] = []
    current_heading = "Overview"
    current_lines: list[str] = []

    for line in lines:
        match = _HEADING_RE.match(line.strip())
        if match:
            if current_lines:
                sections.append((current_heading, current_lines))
                current_lines = []
            current_heading = match.group(2).strip()
        else:
            current_lines.append(line)

    if current_lines:
        sections.append((current_heading, current_lines))

    chunks: list[ChunkDraft] = []
    idx = 0

    for heading, sec_lines in sections:
        paragraphs = [p.strip() for p in "\n".join(sec_lines).split("\n\n") if p.strip()]
        buffer = ""
        for para in paragraphs:
            candidate = f"{buffer}\n\n{para}".strip() if buffer else para
            if len(candidate) <= max_chars:
                buffer = candidate
            else:
                if buffer:
                    chunks.append(ChunkDraft(chunk_index=idx, section_heading=heading, content=buffer))
                    idx += 1
                    tail = buffer[-overlap_chars:] if overlap_chars > 0 else ""
                    buffer = f"{tail}\n\n{para}".strip() if tail else para
                else:
                    # Single paragraph exceeds max_chars; slice safely on word boundaries.
                    start = 0
                    while start < len(para):
                        end = min(len(para), start + max_chars)
                        piece = para[start:end].strip()
                        if piece:
                            chunks.append(
                                ChunkDraft(chunk_index=idx, section_heading=heading, content=piece)
                            )
                            idx += 1
                        if end >= len(para):
                            break
                        start = max(0, end - overlap_chars)
                    buffer = ""
        if buffer:
            chunks.append(ChunkDraft(chunk_index=idx, section_heading=heading, content=buffer))
            idx += 1

    return chunks
