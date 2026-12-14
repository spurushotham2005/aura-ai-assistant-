"""Document upload, inspection, and deletion endpoints."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.core.config import Settings
from app.core.exceptions import AuraError
from app.db.repository import AuraRepository
from app.routers.deps import get_app_settings, get_current_user, get_repo
from app.schemas.document import DocumentChunkOut, DocumentDetailOut, DocumentOut
from app.services.doc_parser import extract_text_from_file, validate_upload
from app.services.doc_rag import chunk_document

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    conversation_id: str | None = Query(default=None),
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> list[DocumentOut]:
    rows = await repo.list_documents(user_id=current_user["id"], conversation_id=conversation_id)
    return [DocumentOut(**r) for r in rows]


@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    conversation_id: str | None = Form(default=None),
    current_user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
    repo: AuraRepository = Depends(get_repo),
) -> DocumentOut:
    raw_bytes = await file.read(settings.max_upload_bytes + 1)
    safe_name = validate_upload(
        file.filename or "document.txt",
        len(raw_bytes),
        settings.max_upload_bytes,
    )

    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    disk_path = settings.upload_dir / f"{uuid.uuid4().hex}_{safe_name}"
    disk_path.write_bytes(raw_bytes)

    try:
        extracted_text = extract_text_from_file(disk_path)
    except Exception:
        disk_path.unlink(missing_ok=True)
        raise

    chunks = chunk_document(extracted_text)
    inferred_mime = (file.content_type or "").strip().lower()
    ext = Path(safe_name).suffix.lower()
    ext_mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }
    if ext in ext_mime_map and (not inferred_mime or inferred_mime == "application/octet-stream"):
        inferred_mime = ext_mime_map[ext]
    elif not inferred_mime:
        inferred_mime = "application/octet-stream"

    try:
        row = await repo.create_document(
            user_id=current_user["id"],
            conversation_id=conversation_id or None,
            filename=safe_name,
            mime_type=inferred_mime,
            size_bytes=len(raw_bytes),
            storage_path=str(disk_path),
            extracted_text=extracted_text,
            chunks=chunks,
        )
    except Exception:
        disk_path.unlink(missing_ok=True)
        raise
    return DocumentOut(
        id=row["id"],
        conversation_id=row["conversation_id"],
        filename=row["filename"],
        mime_type=row["mime_type"],
        size_bytes=row["size_bytes"],
        char_count=row["char_count"],
        chunk_count=row["chunk_count"],
        created_at=row["created_at"],
    )


@router.get("/{document_id}", response_model=DocumentDetailOut)
async def get_document(
    document_id: str,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> DocumentDetailOut:
    row = await repo.get_document(document_id, user_id=current_user["id"])
    text = row.get("extracted_text") or ""
    preview = text[:4000] + ("\n..." if len(text) > 4000 else "")
    chunks = await repo.get_document_chunks(document_id)
    return DocumentDetailOut(
        id=row["id"],
        conversation_id=row["conversation_id"],
        filename=row["filename"],
        mime_type=row["mime_type"],
        size_bytes=row["size_bytes"],
        char_count=row["char_count"],
        chunk_count=row.get("chunk_count", len(chunks)),
        created_at=row["created_at"],
        preview_text=preview,
        summary=row.get("summary") or "",
        chunks=[
            DocumentChunkOut(
                chunk_index=c["chunk_index"],
                page_label=c.get("page_label") or "",
                content=c["content"],
                token_estimate=c.get("token_estimate", 0),
            )
            for c in chunks[:40]
        ],
    )


@router.get("/{document_id}/file")
async def get_document_file(
    document_id: str,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> FileResponse:
    """Serve stored document or image bytes to its verified owner for inline chat previews."""
    row = await repo.get_document(document_id, user_id=current_user["id"])
    path = Path(str(row.get("storage_path") or ""))
    if not path.is_file():
        raise AuraError("Uploaded file not found.", code="DOCUMENT_FILE_MISSING", status_code=404)
    return FileResponse(
        path=path,
        media_type=row.get("mime_type") or "application/octet-stream",
        filename=row.get("filename") or path.name,
        content_disposition_type="inline",
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_document(
    document_id: str,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> Response:
    deleted = await repo.delete_document(document_id, user_id=current_user["id"])
    storage_path = deleted.get("storage_path")
    if storage_path:
        Path(storage_path).unlink(missing_ok=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
