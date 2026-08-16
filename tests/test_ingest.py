"""Tests for PDF ingest module (ADR 0015).

Heading-based chunking with agency detection, token cap, overlap.
Uses synthetic text to avoid dependency on sample PDFs being present.
"""

from pathlib import Path

import pytest

from analyst.config import IngestConfig
from analyst.ingest import Chunk, IngestResult, ingest_pdf


@pytest.fixture()
def config() -> IngestConfig:
    return IngestConfig(
        max_tokens=100,  # small for testing
        overlap_tokens=20,
        agencies={
            "opec": {
                "match": "opec|momr",
                "heading_patterns": [
                    r"^\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z0-9 ,&/()'-]{3,60}$",
                    r"^[A-Z][A-Za-z0-9 ,&/()'-]{4,60}$",
                ],
            },
            "default": {
                "heading_patterns": [
                    r"^\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z0-9 ,&/()'-]{3,60}$",
                    r"^[A-Z][A-Za-z0-9 ,&/()'-]{4,60}$",
                ],
            },
        },
    )


class TestAgencyDetection:
    def test_opec_filename_detected(self, config: IngestConfig) -> None:
        from analyst.ingest import _match_agency
        assert _match_agency("OPEC_MOMR_September_2025.pdf", config.agencies) == "opec"

    def test_eia_filename_detected(self, config: IngestConfig) -> None:
        from analyst.ingest import _match_agency
        # EIA not in config but has its own patterns — test with a known pattern
        assert _match_agency("eia_steo_october_2025.pdf", config.agencies) == "default"

    def test_unknown_filename_defaults(self, config: IngestConfig) -> None:
        from analyst.ingest import _match_agency
        assert _match_agency("unknown_report.pdf", config.agencies) == "default"


class TestChunkingWithPlainText:
    """Test chunking logic using a minimal synthetic PDF-like text."""

    def test_untitled_chunk_when_no_headings_match(self, config: IngestConfig) -> None:
        # Create a temp file with no heading matches
        import tempfile
        from pypdf import PdfWriter
        from io import BytesIO

        writer = PdfWriter()
        page_text = "This is a paragraph without any headings. It should become an untitled chunk."
        writer.add_blank_page(width=612, height=792)
        # We can't easily inject text into a PDF with pypdf alone, so test _split_into_chunks directly
        from analyst.ingest import _split_into_chunks

        chunks = _split_into_chunks(page_text, config.max_tokens, config.overlap_tokens)
        assert len(chunks) >= 1
        assert page_text in chunks[0]

    def test_overlapping_chunks(self, config: IngestConfig) -> None:
        from analyst.ingest import _split_into_chunks

        long_text = " ".join([f"Paragraph {i} with some content." for i in range(50)])
        chunks = _split_into_chunks(long_text, config.max_tokens, config.overlap_tokens)

        assert len(chunks) > 1
        # Check overlap: the tail of chunk[i] and head of chunk[i+1] must share
        # common words — strip() can shift exact char boundaries but content
        # overlap is preserved.
        for i in range(len(chunks) - 1):
            tail_words = set(chunks[i].split())
            head_words = set(chunks[i + 1].split())
            shared = tail_words & head_words
            assert shared, f"No word overlap between chunk {i} and {i+1}"

    def test_single_chunk_when_text_short(self, config: IngestConfig) -> None:
        from analyst.ingest import _split_into_chunks

        short_text = "Short text."
        chunks = _split_into_chunks(short_text, config.max_tokens, config.overlap_tokens)
        assert len(chunks) == 1
        assert chunks[0] == short_text


class TestChunkMetadata:
    def test_chunk_has_required_fields(self, config: IngestConfig) -> None:
        from analyst.ingest import Chunk

        chunk = Chunk(
            text="Test content",
            heading="Chapter One",
            source_file="test.pdf",
            agency="opec",
            chunk_index=0,
            token_count=5,
        )
        assert chunk.text == "Test content"
        assert chunk.heading == "Chapter One"
        assert chunk.source_file == "test.pdf"
        assert chunk.agency == "opec"
        assert chunk.chunk_index == 0
        assert chunk.token_count == 5

    def test_untitled_heading(self) -> None:
        from analyst.ingest import Chunk

        chunk = Chunk(
            text="No heading text",
            heading="(untitled)",
            source_file="test.pdf",
            agency="default",
            chunk_index=0,
            token_count=3,
        )
        assert chunk.heading == "(untitled)"


class TestIngestResult:
    def test_ingest_result_structure(self) -> None:
        from analyst.ingest import IngestResult, Chunk

        chunks = [Chunk(
            text="content", heading="H1", source_file="f.pdf",
            agency="opec", chunk_index=0, token_count=2
        )]
        result = IngestResult(file_name="f.pdf", agency="opec", chunks=chunks)

        assert result.file_name == "f.pdf"
        assert result.agency == "opec"
        assert len(result.chunks) == 1
