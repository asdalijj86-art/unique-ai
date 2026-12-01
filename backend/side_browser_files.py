"""Side Browser file operations (Master Plan 2 v3, Phase 13, §14).

Re-audit List 2 item 32: upload/attach paths existed at the agent
workspace level (Phase 6 — ``/api/v1/agents/{agent}/workspace/upload``)
but there was no separate Side Browser file-operation proof: the Side
Browser's own USER workspace had no upload endpoint at all (the agent
route 404s for ``USER`` — ``is_valid_agent("USER")`` is False), and no
test ever exercised a file landing in the USER workspace uploads dir.

This module adds that missing surface for the Side Browser, reusing the
Phase 6 machinery (``browser/manager.py``: ``_safe_filename``,
``register_upload``, ``attach_file``) against the dedicated USER
workspace (``studios/side_browser.py``):

- POST /api/v1/side-browser/upload — multipart file into the USER
  workspace ``uploads/`` dir. Allowlisted extensions only (deny by
  default — executables and scripts are never attachable), 10 MB cap
  enforced while reading (same cap as the agent route).
- POST /api/v1/side-browser/attach — attach an already-uploaded file
  to a ``<input type=file>`` on the Side Browser's current page.

The router is built by a factory so this module never imports
``backend.main`` (no circular import): the parent app passes its auth
dependencies in. Mount snippet (NOT applied here — ``backend/main.py``
is owned by another package this phase)::

    from backend.side_browser_files import create_side_browser_files_router
    app.include_router(create_side_browser_files_router(
        get_db, _current_owner, _mutating_owner,
    ))
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from pydantic import BaseModel

from browser.manager import (
    USER_WORKSPACE_NAME,
    WorkspaceError,
    WorkspaceValidationError,
    _safe_filename,
)
from security.audit import write_audit_log

# Files the Side Browser may upload/attach to a web form. Deny by
# default: anything not listed here (executables, scripts, installers)
# is refused with 400. Documents, images, audio/video, archives and
# plain data — the kinds of files a form actually accepts.
SIDE_BROWSER_ALLOWED_EXTENSIONS = frozenset({
    ".pdf", ".txt", ".md", ".csv", ".json", ".xml",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp",
    ".mp4", ".webm", ".mov", ".mkv", ".mp3", ".wav", ".ogg", ".m4a",
    ".zip",
})

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB, same cap as the agent route.


class _AttachBody(BaseModel):
    selector: str
    filename: str


def create_side_browser_files_router(
    get_db: Callable,
    current_owner: Callable,
    mutating_owner: Callable,
) -> APIRouter:
    """Side Browser upload/attach endpoints (owner-only; mutations are
    Master Lock-gated through ``mutating_owner``, like the agent route).

    - POST /api/v1/side-browser/upload -> {"workspace": "USER", "filename", "size_bytes"}
    - POST /api/v1/side-browser/attach {"selector", "filename"} -> attach outcome
    """
    router = APIRouter(prefix="/api/v1/side-browser", tags=["side-browser"])

    def _error_to_http(exc: Exception) -> HTTPException:
        if isinstance(exc, WorkspaceValidationError):
            return HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        )

    @router.post("/upload")
    async def side_browser_upload_route(
        request: Request,
        file: UploadFile = File(...),
        user=Depends(mutating_owner),
        db=Depends(get_db),
    ):
        manager = request.app.state.workspace_manager
        try:
            name = _safe_filename(file.filename)
        except WorkspaceValidationError as exc:
            raise _error_to_http(exc) from exc
        ext = Path(name).suffix.lower()
        if ext not in SIDE_BROWSER_ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Unsupported file type {ext!r}. Side Browser uploads "
                    "must be a document, image, audio/video file or zip — "
                    "executables and scripts are never accepted."
                ),
            )
        # 10 MB cap, enforced while reading (chunked, so an oversize
        # upload is refused before its bytes are all in memory).
        data = bytearray()
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Upload is too large: maximum 10 MB.",
                )
        uploads_dir = manager.base_dir / USER_WORKSPACE_NAME / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        (uploads_dir / name).write_bytes(bytes(data))
        try:
            recorded = manager.register_upload(USER_WORKSPACE_NAME, name)
        except WorkspaceError as exc:
            raise _error_to_http(exc) from exc
        write_audit_log(
            db,
            "side_browser.upload",
            user_id=user.id,
            detail=(
                f"Side Browser: uploaded {name} "
                f"({recorded['size_bytes']} bytes)."
            ),
            ip_address=request.client.host if request.client else None,
        )
        return {
            "workspace": USER_WORKSPACE_NAME,
            "filename": name,
            "size_bytes": recorded["size_bytes"],
        }

    @router.post("/attach")
    def side_browser_attach_route(
        body: _AttachBody,
        request: Request,
        user=Depends(mutating_owner),
        db=Depends(get_db),
    ):
        manager = request.app.state.workspace_manager
        try:
            outcome = manager.attach_file(
                USER_WORKSPACE_NAME, body.selector, body.filename
            )
        except WorkspaceError as exc:
            raise _error_to_http(exc) from exc
        write_audit_log(
            db,
            "side_browser.attach",
            user_id=user.id,
            detail=(
                f"Side Browser: attached {body.filename} "
                f"to {body.selector!r}."
            ),
            ip_address=request.client.host if request.client else None,
        )
        return outcome

    return router
