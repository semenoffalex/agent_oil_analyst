from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb
from sentence_transformers import SentenceTransformer

from analyst.config import RAGConfig
from analyst.ingest import Chunk

logger = logging.getLogger(__name__)


@dataclass
class RetrievalResult:
    """A single chunk returned from retrieval."""

    chunk: Chunk
    score: float  # cosine similarity (higher = more similar)


class ChromaEmbeddingFunction:
    """Wrapper to make SentenceTransformer compatible with ChromaDB EmbeddingFunction protocol."""

    def __init__(self, model):
        self._model = model

    def __call__(self, input: list[str]) -> list[list[float]]:
        embeddings = self._model.encode(input, normalize_embeddings=True)
        return embeddings.tolist()


class RAGStore:
    """In-process Chroma vector store with multilingual-e5-base embeddings."""

    COLLECTION_NAME = "oil_gas_chunks"
    EMBEDDING_MODEL = "intfloat/multilingual-e5-base"

    def __init__(self, config: RAGConfig | None = None) -> None:
        self.config = config or RAGConfig()
        self._model: SentenceTransformer | None = None
        self._client: Any = None
        self._collection: Any = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _get_model(self) -> SentenceTransformer:
        if self._model is None:
            logger.info("Loading embedding model: %s", self.EMBEDDING_MODEL)
            self._model = SentenceTransformer(self.EMBEDDING_MODEL)
        return self._model

    def _get_client(self) -> Any:
        """Get or create the Chroma persistent client."""
        if self._client is None:
            db_path = Path(self.config.chroma_path).resolve()
            db_path.mkdir(parents=True, exist_ok=True)
            logger.info("Chroma DB path: %s", db_path)
            self._client = chromadb.PersistentClient(path=str(db_path))  # type: ignore[no-untyped-call]
        return self._client

    def _get_collection(self) -> Any:
        """Get or create the Chroma collection with correct embedding function."""
        if self._collection is None:
            client = self._get_client()
            # Always delete existing collection to avoid dimension mismatches
            try:
                client.delete_collection(name=self.COLLECTION_NAME)  # type: ignore[union-attr]
            except Exception:
                pass
            # Wrap SentenceTransformer in Chroma-compatible embedding function
            embedding_fn = ChromaEmbeddingFunction(self._get_model())  # type: ignore[no-untyped-call]
            self._collection = client.create_collection(  # type: ignore[union-attr]
                name=self.COLLECTION_NAME,
                embedding_function=embedding_fn,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    # ------------------------------------------------------------------
    # Chunk <-> dict conversion
    # ------------------------------------------------------------------

    @staticmethod
    def chunk_to_dict(chunk: Chunk) -> dict[str, Any]:
        """Convert a Chunk to the dict shape expected by Chroma."""
        return {
            "id": f"{chunk.source_file}:{chunk.chunk_index}",
            "document": chunk.text,
            "metadata": {
                "heading": chunk.heading,
                "source_file": chunk.source_file,
                "agency": chunk.agency,
                "chunk_index": str(chunk.chunk_index),
                "token_count": str(chunk.token_count),
            },
        }

    @staticmethod
    def dict_to_chunk(data: dict[str, Any]) -> Chunk:
        """Convert a Chroma doc back to a Chunk."""
        meta = data.get("metadata", {})
        return Chunk(
            text=data["document"],
            heading=meta.get("heading", "(untitled)"),
            source_file=meta.get("source_file", "unknown"),
            agency=meta.get("agency", "default"),
            chunk_index=int(meta.get("chunk_index", 0)),
            token_count=int(meta.get("token_count", 0)),
        )

    # ------------------------------------------------------------------
    # Ingestion
    # ------------------------------------------------------------------

    def ingest_chunks(self, chunks: list[Chunk]) -> int:
        """Add chunks to the vector store. Returns count of newly added."""
        collection = self._get_collection()
        existing_ids: set[str] = set()
        if collection.count() > 0:
            existing_ids = set(collection.get(include=[])["ids"])

        new_chunks = [
            c for c in chunks if f"{c.source_file}:{c.chunk_index}" not in existing_ids
        ]
        if not new_chunks:
            logger.info("No new chunks to ingest (all already present).")
            return 0

        docs: list[str] = []
        metadatas: list[dict[str, Any]] = []
        ids: list[str] = []
        for chunk in new_chunks:
            d = self.chunk_to_dict(chunk)
            docs.append(d["document"])
            metadatas.append(d["metadata"])
            ids.append(d["id"])

        collection.add(documents=docs, metadatas=metadatas, ids=ids)  # type: ignore[union-attr]
        logger.info("Ingested %d new chunks (total in store: %d).", len(new_chunks), collection.count())
        return len(new_chunks)

    def ingest_all_samples(self) -> int:
        """Ingest all PDFs from the samples directory."""
        from analyst.ingest import ingest_pdf

        samples_path = Path(self.config.samples_path)
        if not samples_path.exists():
            logger.warning("Samples path does not exist: %s", samples_path)
            return 0

        pdf_files = sorted(samples_path.glob("*.pdf"))
        total_added = 0
        for pdf_path in pdf_files:
            try:
                result = ingest_pdf(pdf_path)
                added = self.ingest_chunks(result.chunks)
                logger.info("Ingested %d chunks from %s", added, pdf_path.name)
                total_added += added
            except Exception as e:
                logger.error("Failed to ingest %s: %s", pdf_path.name, e)

        return total_added

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def retrieve(self, query: str, k: int | None = None) -> list[RetrievalResult]:
        """Retrieve the top-k most similar chunks for a query."""
        if k is None:
            k = self.config.retrieve_k

        collection = self._get_collection()
        count = collection.count()
        if count == 0:
            logger.warning("Chroma collection is empty -- no results for query.")
            return []

        embeddings = self._get_model().encode([query], normalize_embeddings=True)
        embedding_list = embeddings[0].tolist()

        results = collection.query(  # type: ignore[union-attr]
            query_embeddings=[embedding_list],
            n_results=min(k, count),
            include=["distances", "metadatas", "documents"],
        )

        retrieval_results: list[RetrievalResult] = []
        ids_list = results.get("ids", [[]])[0]
        docs_list = results.get("documents", [[]])[0]
        dists_list = results.get("distances", [[]])[0] if results.get("distances") else []
        metas_list = results.get("metadatas", [[]])[0] if results.get("metadatas") else []

        for i in range(len(ids_list)):
            meta: dict[str, Any] = {}
            if i < len(metas_list):
                meta = dict(metas_list[i]) if isinstance(metas_list[i], (dict,)) else {}
            chunk = self.dict_to_chunk({
                "id": ids_list[i],
                "document": docs_list[i] if i < len(docs_list) else "",
                "metadata": meta,
            })
            distance = dists_list[i] if i < len(dists_list) else 0.0
            score = 1.0 - distance
            retrieval_results.append(RetrievalResult(chunk=chunk, score=score))

        return retrieval_results

    def clear(self) -> None:
        """Drop the collection and recreate it."""
        client = self._get_client()
        try:
            client.delete_collection(name=self.COLLECTION_NAME)  # type: ignore[union-attr]
        except Exception:
            pass
        self._collection = None
        logger.info("Chroma collection cleared.")

    def __len__(self) -> int:
        """Number of chunks in the store."""
        collection = self._get_collection()
        return collection.count()

    def __repr__(self) -> str:
        return f"RAGStore(chunks={len(self)})"

