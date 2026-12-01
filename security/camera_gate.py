"""Camera save/upload permission gate (Master Plan 2 v3, Phase 13, §15).

Re-audit List 2 item 35: the camera preview existed (Phase 9) but there
was no gate at all — ``frontend/app.js`` said "no capture path at all.
Saving or uploading would need your explicit permission first, and that
step is not built yet."

This module IS that step. It is a deny-by-default record of the owner's
explicit grants:

- No grant recorded  ->  save/upload is DENIED.
- ``grant`` (owner taps Grant in the Camera drawer)  ->  allowed.
- ``revoke``  ->  denied again.

The gate itself does NOT capture anything: there is still no photo or
video capture path (no canvas, no MediaRecorder). The gate is the choke
point a future capture path must consult first, via
``requireCameraSavePermission`` in ``frontend/app.js`` — nothing may
save or upload camera media without a recorded grant.

Storage: one small JSON file (``camera-permissions.json``) under the
workspace dir — no new DB table (the 15-table pin forbids one) and no
edit to ``backend/main.py``. The file holds, per user id, the list of
granted kinds (``"photo"`` / ``"video"``). A missing or unreadable file
means no grants (deny-by-default, never fail-open).

The router is built by a factory so this module never imports
``backend.main`` (no circular import): the parent app passes its auth
dependencies in. Mount snippet (NOT applied here — ``backend/main.py``
is owned by another package this phase)::

    from security.camera_gate import (
        CameraPermissionStore,
        create_camera_gate_router,
    )
    app.include_router(create_camera_gate_router(
        CameraPermissionStore(settings.workspace_dir),
        _current_owner,
        _mutating_owner,
    ))
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

CAMERA_SAVE_KINDS = ("photo", "video")

_STORE_FILENAME = "camera-permissions.json"


class CameraPermissionStore:
    """Deny-by-default record of explicit camera save/upload grants."""

    def __init__(self, base_dir: str | Path):
        self._path = Path(base_dir) / _STORE_FILENAME
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"grants": {}}
        except OSError:
            # Unreadable store must never fail open: no grants.
            return {"grants": {}}
        try:
            data = json.loads(raw)
        except ValueError:
            return {"grants": {}}
        if not isinstance(data, dict) or not isinstance(data.get("grants"), dict):
            return {"grants": {}}
        return data

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    def grants_for(self, user_id: int) -> dict[str, bool]:
        """Current grant state for one user: {kind: granted}."""
        stored = self._read()["grants"].get(str(user_id), [])
        granted = set(stored) if isinstance(stored, list) else set()
        return {kind: kind in granted for kind in CAMERA_SAVE_KINDS}

    def is_allowed(self, user_id: int, kind: str) -> bool:
        """Deny-by-default: only a recorded grant allows a kind."""
        if kind not in CAMERA_SAVE_KINDS:
            return False
        return self.grants_for(user_id)[kind]

    def grant(self, user_id: int, kind: str) -> dict[str, bool]:
        if kind not in CAMERA_SAVE_KINDS:
            raise ValueError(f"Unknown camera save kind {kind!r}.")
        with self._lock:
            data = self._read()
            grants = data.setdefault("grants", {})
            current = grants.get(str(user_id), [])
            if not isinstance(current, list):
                current = []
            if kind not in current:
                current.append(kind)
            grants[str(user_id)] = sorted(current)
            self._write(data)
        return self.grants_for(user_id)

    def revoke(self, user_id: int, kind: str) -> dict[str, bool]:
        if kind not in CAMERA_SAVE_KINDS:
            raise ValueError(f"Unknown camera save kind {kind!r}.")
        with self._lock:
            data = self._read()
            grants = data.setdefault("grants", {})
            current = grants.get(str(user_id), [])
            if isinstance(current, list) and kind in current:
                current.remove(kind)
            grants[str(user_id)] = sorted(current) if isinstance(current, list) else []
            self._write(data)
        return self.grants_for(user_id)


class _KindBody(BaseModel):
    kind: str


def create_camera_gate_router(
    store: CameraPermissionStore,
    current_owner: Callable,
    mutating_owner: Callable,
) -> APIRouter:
    """Camera permission endpoints (owner-only; mutations are Master
    Lock-gated through ``mutating_owner``, like every other mutation).

    - GET  /api/v1/camera/permission        -> {"photo": bool, "video": bool}
    - GET  /api/v1/camera/permission/check?kind=photo -> {"kind", "allowed"}
    - POST /api/v1/camera/permission/grant  {"kind"} -> updated grants
    - POST /api/v1/camera/permission/revoke {"kind"} -> updated grants
    """
    router = APIRouter(prefix="/api/v1/camera", tags=["camera"])

    @router.get("/permission")
    def get_permission(user=Depends(current_owner)):
        return store.grants_for(user.id)

    @router.get("/permission/check")
    def check_permission(kind: str, user=Depends(current_owner)):
        if kind not in CAMERA_SAVE_KINDS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"kind must be one of {', '.join(CAMERA_SAVE_KINDS)}.",
            )
        return {"kind": kind, "allowed": store.is_allowed(user.id, kind)}

    @router.post("/permission/grant")
    def grant_permission(body: _KindBody, user=Depends(mutating_owner)):
        try:
            return store.grant(user.id, body.kind)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    @router.post("/permission/revoke")
    def revoke_permission(body: _KindBody, user=Depends(mutating_owner)):
        try:
            return store.revoke(user.id, body.kind)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    return router
