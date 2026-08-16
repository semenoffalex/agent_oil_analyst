from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from analyst.rag import RAGStore, RetrievalResult
from analyst.ingest import Chunk
from analyst.config import RAGConfig

logging.basicConfig(level=logging.INFO)


class TestRetrievalResult:
    """Tests for the RetrievalResult dataclass."""

    def test_retrieval_result_creation(self):
        chunk = Chunk(
            text="Test chunk content",
            heading="Test Section",
            source_file="test.pdf",
            agency="EIA",
            chunk_index=0,
            token_count=50,
        )
        result = RetrievalResult(chunk=chunk, score=0.85)
        assert result.chunk.text == "Test chunk content"
        assert result.score == 0.85

    def test_retrieval_result_defaults(self):
        chunk = Chunk(
            text="Minimal chunk",
            heading="(untitled)",
            source_file="default.pdf",
            agency="default",
            chunk_index=0,
            token_count=0,
        )
        result = RetrievalResult(chunk=chunk, score=1.0)
        assert result.chunk.heading == "(untitled)"
        assert result.chunk.agency == "default"


class TestRAGStoreConfig:
    """Tests for RAGStore configuration."""

    def test_default_config(self):
        store = RAGStore()
        assert store.config.retrieve_k == 5
        assert store.config.embedding_model == "intfloat/multilingual-e5-base"

    def test_custom_config(self):
        config = RAGConfig(retrieve_k=10, chroma_path="/tmp/test_chroma")
        store = RAGStore(config=config)
        assert store.config.retrieve_k == 10
        assert store.config.chroma_path == "/tmp/test_chroma"


class TestRAGStoreChunkConversion:
    """Tests for chunk-to-dict and dict-to-chunk conversions."""

    def test_chunk_to_dict(self):
        chunk = Chunk(
            text="Sample text content here",
            heading="Market Overview",
            source_file="OPEC_MOMR.pdf",
            agency="OPEC",
            chunk_index=3,
            token_count=128,
        )
        d = RAGStore.chunk_to_dict(chunk)
        assert d["id"] == "OPEC_MOMR.pdf:3"
        assert d["document"] == "Sample text content here"
        assert d["metadata"]["heading"] == "Market Overview"
        assert d["metadata"]["source_file"] == "OPEC_MOMR.pdf"
        assert d["metadata"]["agency"] == "OPEC"
        assert d["metadata"]["chunk_index"] == "3"
        assert d["metadata"]["token_count"] == "128"

    def test_dict_to_chunk(self):
        data = {
            "id": "EIA_STEO.pdf:5",
            "document": "WTI prices rose 2%",
            "metadata": {
                "heading": "Price Forecast",
                "source_file": "EIA_STEO.pdf",
                "agency": "EIA",
                "chunk_index": "5",
                "token_count": "96",
            },
        }
        chunk = RAGStore.dict_to_chunk(data)
        assert chunk.text == "WTI prices rose 2%"
        assert chunk.heading == "Price Forecast"
        assert chunk.source_file == "EIA_STEO.pdf"
        assert chunk.agency == "EIA"
        assert chunk.chunk_index == 5
        assert chunk.token_count == 96

    def test_dict_to_chunk_missing_metadata(self):
        data = {"id": "test:0", "document": "bare text"}
        chunk = RAGStore.dict_to_chunk(data)
        assert chunk.heading == "(untitled)"
        assert chunk.source_file == "unknown"
        assert chunk.agency == "default"
        assert chunk.chunk_index == 0
        assert chunk.token_count == 0

    def test_roundtrip(self):
        original = Chunk(
            text="Round-trip test content",
            heading="Test Heading",
            source_file="roundtrip.pdf",
            agency="TestAgency",
            chunk_index=7,
            token_count=200,
        )
        d = RAGStore.chunk_to_dict(original)
        restored = RAGStore.dict_to_chunk(d)
        assert restored.text == original.text
        assert restored.heading == original.heading
        assert restored.source_file == original.source_file
        assert restored.agency == original.agency
        assert restored.chunk_index == original.chunk_index
        assert restored.token_count == original.token_count


class TestRAGStoreLifecycle:
    """Tests for RAGStore lifecycle with real Chroma (no embeddings)."""

    @pytest.fixture
    def store(self, tmp_path):
        config = RAGConfig(chroma_path=str(tmp_path / "chroma"))
        store = RAGStore(config=config)
        yield store
        store.clear()

    def test_collection_creation(self, store):
        collection = store._get_collection()
        assert collection is not None
        assert len(store) == 0

    def test_repr(self, store):
        assert repr(store) == "RAGStore(chunks=0)"

    def test_clear(self, store):
        # Add a chunk first
        chunks = [
            Chunk(
                text="Test content",
                heading="Test",
                source_file="test.pdf",
                agency="Test",
                chunk_index=0,
                token_count=10,
            )
        ]
        with patch.object(store, "_get_model") as mock_model:
            # Mock the model to avoid loading it during ingest
            pass
        # We can test clear on empty store
        store.clear()
        assert len(store) == 0


class TestRAGStoreIngestion:
    """Tests for chunk ingestion into Chroma."""

    @pytest.fixture
    def store(self, tmp_path):
        config = RAGConfig(chroma_path=str(tmp_path / "chroma"))
        store = RAGStore(config=config)
        yield store
        store.clear()

    def test_ingest_single_chunk(self, store):
        chunks = [
            Chunk(
                text="Brent crude prices increased",
                heading="Price Update",
                source_file="EIA_STEO.pdf",
                agency="EIA",
                chunk_index=0,
                token_count=64,
            )
        ]
        added = store.ingest_chunks(chunks)
        assert added == 1
        assert len(store) == 1

    def test_ingest_multiple_chunks(self, store):
        chunks = [
            Chunk(
                text=f"Chunk {i} content about oil markets",
                heading="Section",
                source_file="OPEC_MOMR.pdf",
                agency="OPEC",
                chunk_index=i,
                token_count=50 + i * 10,
            )
            for i in range(5)
        ]
        added = store.ingest_chunks(chunks)
        assert added == 5
        assert len(store) == 5

    def test_ingest_no_duplicates(self, store):
        chunks = [
            Chunk(
                text="Duplicate chunk",
                heading="Test",
                source_file="test.pdf",
                agency="Test",
                chunk_index=0,
                token_count=20,
            )
        ]
        first = store.ingest_chunks(chunks)
        second = store.ingest_chunks(chunks)
        assert first == 1
        assert second == 0
        assert len(store) == 1

    def test_ingest_empty_list(self, store):
        added = store.ingest_chunks([])
        assert added == 0
        assert len(store) == 0


class TestRAGStoreRetrieval:
    """Tests for retrieval from Chroma (mocks embeddings to avoid model download)."""

    @pytest.fixture
    def store_with_data(self, tmp_path):
        config = RAGConfig(chroma_path=str(tmp_path / "chroma"), retrieve_k=3)
        store = RAGStore(config=config)
        chunks = [
            Chunk(
                text="Brent crude spot price is $78 per barrel",
                heading="Spot Prices",
                source_file="EIA_STEO.pdf",
                agency="EIA",
                chunk_index=0,
                token_count=48,
            ),
            Chunk(
                text="OPEC+ agrees to extend production cuts through Q2 2026",
                heading="Production Policy",
                source_file="OPEC_MOMR.pdf",
                agency="OPEC",
                chunk_index=1,
                token_count=56,
            ),
            Chunk(
                text="WTI inventory dropped by 2.5 million barrels last week",
                heading="Inventory Data",
                source_file="EIA_STEO.pdf",
                agency="EIA",
                chunk_index=2,
                token_count=52,
            ),
        ]
        store.ingest_chunks(chunks)
        yield store

    def test_retrieve_returns_results(self, store_with_data):
        results = store_with_data.retrieve("Brent crude price")
        assert len(results) > 0
        for r in results:
            assert isinstance(r, RetrievalResult)
            assert isinstance(r.chunk, Chunk)
            assert 0.0 <= r.score <= 1.0

    def test_retrieve_respects_k(self, store_with_data):
        results = store_with_data.retrieve("OPEC production", k=1)
        assert len(results) == 1

    def test_retrieve_empty_store(self, tmp_path):
        config = RAGConfig(chroma_path=str(tmp_path / "empty_chroma"))
        store = RAGStore(config=config)
        results = store.retrieve("any query")
        assert results == []

    def test_retrieve_chunk_metadata_preserved(self, store_with_data):
        results = store_with_data.retrieve("inventory")
        for r in results:
            assert r.chunk.source_file in ("EIA_STEO.pdf", "OPEC_MOMR.pdf")
            assert r.chunk.agency in ("EIA", "OPEC")

    def test_retrieve_default_k(self, store_with_data):
        # Default k=5 from config, but only 3 chunks exist
        results = store_with_data.retrieve("oil market")
        assert len(results) <= 3  # capped by actual chunk count


class TestRAGStoreIntegration:
    """End-to-end integration test with real embeddings."""

    def test_full_pipeline(self, tmp_path):
        config = RAGConfig(chroma_path=str(tmp_path / "chroma"))
        store = RAGStore(config=config)

        # Ingest chunks
        chunks = [
            Chunk(
                text="Global oil demand growth slows to 1.2 million bpd in 2026",
                heading="Demand Forecast",
                source_file="OPEC_MOMR.pdf",
                agency="OPEC",
                chunk_index=0,
                token_count=64,
            ),
            Chunk(
                text="US crude exports reach record 4.2 million bpd",
                heading="Exports",
                source_file="EIA_STEO.pdf",
                agency="EIA",
                chunk_index=1,
                token_count=48,
            ),
        ]
        added = store.ingest_chunks(chunks)
        assert added == 2

        # Retrieve with real embeddings (may take time for model download)
        results = store.retrieve("oil demand", k=2)
        assert len(results) >= 1
        assert isinstance(results[0], RetrievalResult)
        assert results[0].chunk.source_file == "OPEC_MOMR.pdf"

        # Verify score ordering (first result should be most similar)
        if len(results) > 1:
            assert results[0].score >= results[1].score
