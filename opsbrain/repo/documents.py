"""Documents and chunks storage. The caller owns the session and commits it.

Each write runs in a savepoint, so a failed call leaves the previous version intact.
All functions raise StorageError.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from opsbrain.db.session import StorageError
from opsbrain.db.tables import Chunk, Document
from opsbrain.models import (
    ChunkDraft,
    DocumentIndexEntry,
    ParsedDocument,
    SourceFileRef,
    SourceType,
    UpsertOutcome,
)


@contextmanager
def _storage_errors() -> Iterator[None]:
    try:
        yield
    except SQLAlchemyError as exc:
        raise StorageError(f"database error ({type(exc).__name__})") from exc


def _find(session: Session, ref: SourceFileRef) -> Document | None:
    return session.scalar(
        select(Document).where(
            Document.source == SourceType(ref.source).value,
            Document.source_id == ref.source_id,
        )
    )


def _apply_ref(doc: Document, ref: SourceFileRef) -> None:
    doc.title = ref.title
    doc.url = ref.url
    doc.folder_path = list(ref.folder_path)
    doc.mime_type = ref.mime_type
    doc.source_modified_at = ref.modified_at
    doc.last_synced_at = func.now()


def _new_document(ref: SourceFileRef) -> Document:
    return Document(source=SourceType(ref.source).value, source_id=ref.source_id)


def get_document_index(session: Session, source: SourceType) -> dict[str, DocumentIndexEntry]:
    with _storage_errors():
        rows = session.execute(
            select(
                Document.id,
                Document.source_id,
                Document.source_modified_at,
                Document.content_hash,
                Document.status,
            ).where(Document.source == SourceType(source).value)
        ).all()
    return {
        row.source_id: DocumentIndexEntry(
            document_id=row.id,
            source_id=row.source_id,
            source_modified_at=row.source_modified_at,
            content_hash=row.content_hash,
            status=row.status,
        )
        for row in rows
    }


def upsert_document(
    session: Session,
    parsed: ParsedDocument,
    chunks: list[ChunkDraft],
    embeddings: list[list[float]],
) -> UpsertOutcome:
    """Insert or replace a document. Unchanged content keeps its chunks."""
    if len(chunks) != len(embeddings):
        raise StorageError("chunk and embedding counts differ")
    ref = parsed.ref
    with _storage_errors(), session.begin_nested():
        doc = _find(session, ref)
        if doc is not None and doc.status == "ok" and doc.content_hash == parsed.content_hash:
            _apply_ref(doc, ref)
            doc.parse_warnings = list(parsed.warnings)
            session.flush()
            return UpsertOutcome(
                document_id=doc.id, action="unchanged", chunk_count=doc.chunk_count
            )

        action = "inserted" if doc is None else "updated"
        if doc is None:
            doc = _new_document(ref)
            session.add(doc)
        else:
            session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
        _apply_ref(doc, ref)
        doc.content_hash = parsed.content_hash
        doc.status = "ok"
        doc.parse_warnings = list(parsed.warnings)
        doc.chunk_count = len(chunks)
        session.flush()
        session.add_all(
            Chunk(
                document_id=doc.id,
                ordinal=c.ordinal,
                text=c.text,
                section_header=c.section_header,
                heading_path=list(c.heading_path),
                deep_url=c.deep_url,
                locator=c.locator,
                token_count=c.token_count,
                embedding=vector,
            )
            for c, vector in zip(chunks, embeddings, strict=True)
        )
        session.flush()
        return UpsertOutcome(document_id=doc.id, action=action, chunk_count=len(chunks))


def mark_parse_failed(session: Session, ref: SourceFileRef, warnings: list[str]) -> UUID:
    """Record a file that cannot be parsed and drop any chunks it had."""
    with _storage_errors(), session.begin_nested():
        doc = _find(session, ref)
        if doc is None:
            doc = _new_document(ref)
            session.add(doc)
        else:
            session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
        _apply_ref(doc, ref)
        doc.content_hash = ""
        doc.status = "parse_failed"
        doc.parse_warnings = list(warnings)
        doc.chunk_count = 0
        session.flush()
        return doc.id


def delete_documents(session: Session, source: SourceType, source_ids: list[str]) -> int:
    """Delete documents; their chunks go with them (FK cascade)."""
    if not source_ids:
        return 0
    with _storage_errors(), session.begin_nested():
        deleted = session.scalars(
            delete(Document)
            .where(
                Document.source == SourceType(source).value,
                Document.source_id.in_(source_ids),
            )
            .returning(Document.id)
        ).all()
    return len(deleted)


def get_document_counts(session: Session) -> tuple[int, int]:
    with _storage_errors():
        documents = session.scalar(select(func.count()).select_from(Document))
        chunks = session.scalar(select(func.count()).select_from(Chunk))
    return documents or 0, chunks or 0
