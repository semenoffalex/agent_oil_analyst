"""PDF ingest: heading-based chunking (ADR 0015).

Reads PDFs from samples/, splits on agency-specific heading regexes,
caps each chunk at 512 tokens with 50-token overlap, attaches metadata.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from pathlib import Path

from pypdf import PdfReader

from analyst.config import IngestConfig


@dataclass(frozen=True)
class Chunk:
    """A single heading-bounded chunk from a PDF."""

    text: str
    heading: str
    source_file: str
    agency: str
    chunk_index: int
    token_count: int


def _match_agency(filename: str, agencies: dict[str, dict[str, Any]]) -> str:
    """Determine the agency from the filename using the 'match' pattern."""
    lower = filename.lower()
    for agency_name, cfg in agencies.items():
        if agency_name == "default":
            continue
        pattern = cfg.get("match", "")
        if re.search(pattern, lower):
            return agency_name
    return "default"


def _split_into_chunks(
    text: str,
    max_tokens: int,
    overlap_tokens: int,
) -> list[str]:
    """Split text into overlapping chunks capped at max_tokens."""
    char_per_token = 4
    chunk_size = max_tokens * char_per_token
    overlap = overlap_tokens * char_per_token

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            for sep in ["\n\n", ". ", "! ", "? ", "\n"]:
                idx = text.rfind(sep, start, end)
                if idx > start:
                    end = idx + len(sep)
                    break

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break
        start = end - overlap

    return chunks


@dataclass(frozen=True)
class IngestResult:
    """All chunks from a single PDF."""

    file_name: str
    agency: str
    chunks: list[Chunk]


def ingest_pdf(
    pdf_path: Path,
    config: IngestConfig | None = None,
) -> IngestResult:
    """Ingest a single PDF using heading-based chunking.

    Returns an IngestResult with all chunks from the file. Each chunk has:
    - text: the content between headings (or full text if no headings matched)
    - heading: the matched heading line, or "(untitled)" for unmatched text
    - source_file: the PDF filename
    - agency: detected agency name
    - chunk_index: 0-based index within this file
    - token_count: approximate token count (char_count / 4)
    """
    if config is None:
        config = IngestConfig()

    reader = PdfReader(str(pdf_path))
    text_parts: list[str] = []
    for page in reader.pages:
        page_text = page.extract_text()
        if page_text:
            text_parts.append(page_text)
    full_text = "\n".join(text_parts)

    agency = _match_agency(pdf_path.name, config.agencies)
    agency_cfg = config.agencies.get(agency, {})
    patterns: list[str] = agency_cfg.get("heading_patterns", [])
    compiled = [re.compile(p) for p in patterns] if patterns else []

    lines = full_text.split("\n")
    pieces: list[tuple[str, str]] = []
    current_heading = "(untitled)"
    current_text_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        matched = any(p.match(stripped) for p in compiled)
        if matched and len(stripped) > 2:
            if current_text_lines:
                pieces.append((current_heading, "\n".join(current_text_lines)))
            current_heading = stripped
            current_text_lines = []
        else:
            current_text_lines.append(line)

    if current_text_lines:
        pieces.append((current_heading, "\n".join(current_text_lines)))

    if not pieces:
        pieces = [("(untitled)", full_text)]

    all_chunks: list[Chunk] = []
    chunk_idx = 0
    for heading, piece_text in pieces:
        sub_chunks = _split_into_chunks(piece_text, config.max_tokens, config.overlap_tokens)
        for sub_chunk in sub_chunks:
            char_count = len(sub_chunk)
            token_count = max(1, char_count // 4)
            all_chunks.append(Chunk(
                text=sub_chunk,
                heading=heading,
                source_file=pdf_path.name,
                agency=agency,
                chunk_index=chunk_idx,
                token_count=token_count,
            ))
            chunk_idx += 1

    return IngestResult(
        file_name=pdf_path.name,
        agency=agency,
        chunks=all_chunks,
    )
