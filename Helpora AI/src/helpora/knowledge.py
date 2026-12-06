import json
import logging
import math
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from helpora.schemas import (
    KnowledgeDocumentRequest,
    KnowledgePassage,
)

logger = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class KnowledgeEmbeddingError(RuntimeError):
    """Raised when the configured embedding provider cannot process a request."""


class KnowledgeBase:
    def __init__(
        self,
        database_path: str | Path,
        embeddings: EmbeddingProvider | None = None,
    ) -> None:
        self._database_path = str(database_path)
        self._embeddings = embeddings
        if self._database_path != ":memory:":
            Path(self._database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS knowledge_documents (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_uri TEXT,
                    source_updated_at TEXT,
                    freshness_days INTEGER,
                    locale TEXT,
                    product TEXT,
                    customer_segment TEXT,
                    status TEXT NOT NULL,
                    ingestion_error TEXT,
                    indexed_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_knowledge_documents_tenant
                    ON knowledge_documents (tenant_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS knowledge_chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL
                        REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                    tenant_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    embedding TEXT,
                    locale TEXT,
                    product TEXT,
                    customer_segment TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_knowledge_chunks_tenant
                    ON knowledge_chunks (tenant_id, document_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
                    chunk_id UNINDEXED,
                    tenant_id UNINDEXED,
                    document_id UNINDEXED,
                    content
                );
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _chunk_text(content: str, *, size: int = 1200, overlap: int = 180) -> list[str]:
        chunks: list[str] = []
        start = 0
        while start < len(content):
            end = min(start + size, len(content))
            if end < len(content):
                boundary = content.rfind(" ", start + size // 2, end)
                if boundary > start:
                    end = boundary
            chunk = content[start:end].strip()
            if chunk:
                chunks.append(chunk)
            if end == len(content):
                break
            start = max(end - overlap, start + 1)
        return chunks

    @staticmethod
    def _valid_vectors(vectors: list[list[float]], expected: int) -> bool:
        if len(vectors) != expected or not vectors:
            return False
        dimensions = len(vectors[0])
        return dimensions > 0 and all(
            len(vector) == dimensions
            and all(math.isfinite(value) for value in vector)
            for vector in vectors
        )

    def _embed_documents(self, chunks: list[str]) -> list[list[float]] | None:
        if self._embeddings is None:
            return None
        try:
            vectors = self._embeddings.embed_documents(chunks)
        except Exception as exc:
            raise KnowledgeEmbeddingError(
                "The embedding provider could not index this document."
            ) from exc
        if not self._valid_vectors(vectors, len(chunks)):
            raise KnowledgeEmbeddingError(
                "The embedding provider returned invalid document vectors."
            )
        return vectors

    def _embed_query(self, query: str) -> list[float] | None:
        if self._embeddings is None:
            return None
        try:
            vector = self._embeddings.embed_query(query)
        except Exception as exc:
            raise KnowledgeEmbeddingError(
                "The embedding provider could not process this search."
            ) from exc
        if not vector or not all(math.isfinite(value) for value in vector):
            raise KnowledgeEmbeddingError(
                "The embedding provider returned an invalid query vector."
            )
        return vector

    @staticmethod
    def _document_view(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["is_stale"] = KnowledgeBase._is_stale(
            result["source_updated_at"], result["freshness_days"]
        )
        return result

    @staticmethod
    def _is_stale(source_updated_at: str | None, freshness_days: int | None) -> bool:
        if not source_updated_at or freshness_days is None:
            return False
        try:
            updated = datetime.fromisoformat(source_updated_at.replace("Z", "+00:00"))
        except ValueError:
            return True
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - updated).total_seconds()
        return age_seconds > freshness_days * 86400

    def create_document(self, payload: KnowledgeDocumentRequest) -> dict[str, Any]:
        document_id = uuid.uuid4().hex
        now = self._now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO knowledge_documents (
                    id, tenant_id, title, content, source_uri, source_updated_at,
                    freshness_days, locale, product, customer_segment, status,
                    ingestion_error, indexed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, ?)
                """,
                (
                    document_id,
                    payload.tenant_id,
                    payload.title,
                    payload.content,
                    payload.source_uri,
                    payload.source_updated_at,
                    payload.freshness_days,
                    payload.locale,
                    payload.product,
                    payload.customer_segment,
                    now,
                ),
            )
        self._index_document(document_id, payload)
        document = self.get_document(payload.tenant_id, document_id)
        if document is None:
            raise RuntimeError("Indexed knowledge document could not be retrieved.")
        return document

    def update_document(
        self, tenant_id: str, document_id: str, payload: KnowledgeDocumentRequest
    ) -> dict[str, Any] | None:
        now = self._now()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE knowledge_documents
                SET title = ?, content = ?, source_uri = ?, source_updated_at = ?,
                    freshness_days = ?, locale = ?, product = ?, customer_segment = ?,
                    status = 'pending', ingestion_error = NULL, indexed_at = NULL,
                    updated_at = ?
                WHERE tenant_id = ? AND id = ?
                """,
                (
                    payload.title,
                    payload.content,
                    payload.source_uri,
                    payload.source_updated_at,
                    payload.freshness_days,
                    payload.locale,
                    payload.product,
                    payload.customer_segment,
                    now,
                    tenant_id,
                    document_id,
                ),
            )
        if cursor.rowcount == 0:
            return None
        self._index_document(document_id, payload)
        return self.get_document(tenant_id, document_id)

    def _index_document(
        self, document_id: str, payload: KnowledgeDocumentRequest
    ) -> None:
        chunks = self._chunk_text(payload.content)
        try:
            vectors = self._embed_documents(chunks)
        except KnowledgeEmbeddingError as exc:
            logger.error(
                "Knowledge indexing failed for tenant=%s document=%s: %s",
                payload.tenant_id,
                document_id,
                type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__,
            )
            with self._connect() as connection:
                connection.execute(
                    """
                    UPDATE knowledge_documents
                    SET status = 'failed', ingestion_error = ?, updated_at = ?
                    WHERE tenant_id = ? AND id = ?
                    """,
                    (
                        str(exc),
                        self._now(),
                        payload.tenant_id,
                        document_id,
                    ),
                )
            raise

        with self._connect() as connection:
            connection.execute(
                "DELETE FROM knowledge_chunks_fts WHERE document_id = ?",
                (document_id,),
            )
            connection.execute(
                "DELETE FROM knowledge_chunks WHERE document_id = ?",
                (document_id,),
            )
            for index, chunk in enumerate(chunks):
                chunk_id = uuid.uuid4().hex
                vector = vectors[index] if vectors is not None else None
                connection.execute(
                    """
                    INSERT INTO knowledge_chunks (
                        id, document_id, tenant_id, content, embedding, locale,
                        product, customer_segment
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk_id,
                        document_id,
                        payload.tenant_id,
                        chunk,
                        json.dumps(vector) if vector is not None else None,
                        payload.locale,
                        payload.product,
                        payload.customer_segment,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO knowledge_chunks_fts
                        (chunk_id, tenant_id, document_id, content)
                    VALUES (?, ?, ?, ?)
                    """,
                    (chunk_id, payload.tenant_id, document_id, chunk),
                )
            connection.execute(
                """
                UPDATE knowledge_documents
                SET status = 'indexed', ingestion_error = NULL, indexed_at = ?,
                    updated_at = ?
                WHERE tenant_id = ? AND id = ?
                """,
                (self._now(), self._now(), payload.tenant_id, document_id),
            )

    def get_document(
        self, tenant_id: str, document_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, tenant_id, title, source_uri, source_updated_at,
                       freshness_days, locale, product, customer_segment, status,
                       ingestion_error, indexed_at, updated_at
                FROM knowledge_documents
                WHERE tenant_id = ? AND id = ?
                """,
                (tenant_id, document_id),
            ).fetchone()
        return self._document_view(row) if row is not None else None

    def list_documents(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, tenant_id, title, source_uri, source_updated_at,
                       freshness_days, locale, product, customer_segment, status,
                       ingestion_error, indexed_at, updated_at
                FROM knowledge_documents
                WHERE tenant_id = ?
                ORDER BY updated_at DESC, id DESC
                """,
                (tenant_id,),
            ).fetchall()
        return [self._document_view(row) for row in rows]

    def delete_document(self, tenant_id: str, document_id: str) -> bool:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM knowledge_chunks_fts WHERE tenant_id = ? AND document_id = ?",
                (tenant_id, document_id),
            )
            cursor = connection.execute(
                "DELETE FROM knowledge_documents WHERE tenant_id = ? AND id = ?",
                (tenant_id, document_id),
            )
        return cursor.rowcount > 0

    @staticmethod
    def _fts_query(query: str) -> str:
        terms = re.findall(r"\w+", query, flags=re.UNICODE)
        return " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        if len(left) != len(right):
            return -1.0
        left_norm = math.sqrt(sum(value * value for value in left))
        right_norm = math.sqrt(sum(value * value for value in right))
        if left_norm == 0 or right_norm == 0:
            return -1.0
        return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)

    def search(
        self,
        *,
        tenant_id: str,
        query: str,
        limit: int = 5,
        locale: str | None = None,
        product: str | None = None,
        customer_segment: str | None = None,
        include_stale: bool = False,
    ) -> tuple[list[KnowledgePassage], str]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.document_id, c.content, c.embedding,
                       d.title, d.source_uri, d.source_updated_at, d.freshness_days
                FROM knowledge_chunks AS c
                JOIN knowledge_documents AS d ON d.id = c.document_id
                WHERE c.tenant_id = ? AND d.status = 'indexed'
                  AND (? IS NULL OR c.locale IS NULL OR c.locale = ?)
                  AND (? IS NULL OR c.product IS NULL OR c.product = ?)
                  AND (? IS NULL OR c.customer_segment IS NULL
                       OR c.customer_segment = ?)
                """,
                (
                    tenant_id,
                    locale,
                    locale,
                    product,
                    product,
                    customer_segment,
                    customer_segment,
                ),
            ).fetchall()
            fts_query = self._fts_query(query)
            lexical_rows: list[sqlite3.Row] = []
            if fts_query:
                lexical_rows = connection.execute(
                    """
                    SELECT f.chunk_id
                    FROM knowledge_chunks_fts AS f
                    JOIN knowledge_documents AS d ON d.id = f.document_id
                    WHERE knowledge_chunks_fts MATCH ?
                      AND f.tenant_id = ? AND d.status = 'indexed'
                      AND (? IS NULL OR d.locale IS NULL OR d.locale = ?)
                      AND (? IS NULL OR d.product IS NULL OR d.product = ?)
                      AND (? IS NULL OR d.customer_segment IS NULL
                           OR d.customer_segment = ?)
                    ORDER BY bm25(knowledge_chunks_fts)
                    LIMIT ?
                    """,
                    (
                        fts_query,
                        tenant_id,
                        locale,
                        locale,
                        product,
                        product,
                        customer_segment,
                        customer_segment,
                        max(limit * 4, 20),
                    ),
                ).fetchall()

        eligible_rows = [
            row
            for row in rows
            if include_stale
            or not self._is_stale(row["source_updated_at"], row["freshness_days"])
        ]
        by_id = {row["id"]: row for row in eligible_rows}
        lexical_rank = {
            row["chunk_id"]: rank
            for rank, row in enumerate(lexical_rows, start=1)
            if row["chunk_id"] in by_id
        }

        query_vector = self._embed_query(query)
        semantic_rank: dict[str, int] = {}
        if query_vector is not None:
            scored_rows: list[tuple[float, str]] = []
            for row in eligible_rows:
                if row["embedding"] is None:
                    continue
                embedding = json.loads(row["embedding"])
                score = self._cosine(query_vector, embedding)
                if score >= 0:
                    scored_rows.append((score, row["id"]))
            scored_rows.sort(reverse=True)
            semantic_rank = {
                chunk_id: rank
                for rank, (_, chunk_id) in enumerate(scored_rows[: max(limit * 4, 20)], start=1)
            }

        mode = (
            "hybrid"
            if semantic_rank and lexical_rank
            else "semantic"
            if semantic_rank
            else "lexical"
        )
        candidate_ids = set(lexical_rank) | set(semantic_rank)
        ranked_ids = sorted(
            candidate_ids,
            key=lambda chunk_id: (
                (1 / (60 + lexical_rank[chunk_id]) if chunk_id in lexical_rank else 0)
                + (
                    1 / (60 + semantic_rank[chunk_id])
                    if chunk_id in semantic_rank
                    else 0
                )
            ),
            reverse=True,
        )

        results: list[KnowledgePassage] = []
        for chunk_id in ranked_ids[:limit]:
            row = by_id[chunk_id]
            score = (
                (1 / (60 + lexical_rank[chunk_id]) if chunk_id in lexical_rank else 0)
                + (
                    1 / (60 + semantic_rank[chunk_id])
                    if chunk_id in semantic_rank
                    else 0
                )
            )
            results.append(
                KnowledgePassage(
                    document_id=row["document_id"],
                    title=row["title"],
                    source_uri=row["source_uri"],
                    snippet=row["content"][:600],
                    score=score,
                    source_updated_at=row["source_updated_at"],
                    is_stale=self._is_stale(
                        row["source_updated_at"], row["freshness_days"]
                    ),
                )
            )
        return results, mode
