"""Verified before/after media deposited in the owner's private evidence storage."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from tce.db.workspace_filter import owner_workspace_ids
from tce.hooks.catalog import NEW_OPENINGS
from tce.settings import settings

HOOK_IDS = frozenset(hook.id for hook in NEW_OPENINGS)


@dataclass(frozen=True)
class OwnerProof:
    folder: Path
    version: str
    source_label: str
    observation: str

    def card(self, hook_id: str) -> dict[str, str]:
        base = f"hooks/{hook_id}/owner-proof/{self.version}"
        return {
            "status": "verified",
            "source_label": self.source_label,
            "observation": self.observation,
            "source_url": f"{base}/source",
            "edited_url": f"{base}/edited",
        }


@lru_cache(maxsize=64)
def _digest(path: Path, file_identity: tuple[int, int, int, int]) -> str:
    """Re-hash an immutable clip only when the underlying file changes."""
    with path.open("rb") as file:
        if file.read(12)[4:8] != b"ftyp":
            return ""
        file.seek(0)
        return hashlib.file_digest(file, "sha256").hexdigest()


async def read(ws: uuid.UUID, hook_id: str) -> OwnerProof | None:
    # A newly published take can be large. Its first verification must not hold the API loop.
    return await asyncio.to_thread(_read, ws, hook_id)


def _read(ws: uuid.UUID, hook_id: str) -> OwnerProof | None:
    if hook_id not in HOOK_IDS:
        return None
    folder = Path(settings.evidence_upload_dir) / "studio-owner-proofs" / str(ws) / hook_id
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or manifest.get("status") != "verified":
            return None
        version = manifest["version"]
        if not isinstance(version, str) or not re.fullmatch(r"[a-f0-9]{16}", version):
            return None
        source_hash, edited_hash = manifest["source_sha256"], manifest["edited_sha256"]
        if not all(
            isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)
            for value in (source_hash, edited_hash)
        ):
            return None
        if source_hash == edited_hash or edited_hash[:16] != version:
            return None
        name, observation = manifest["source_label"], manifest["observation"]
        if not all(isinstance(value, str) and value.strip() for value in (name, observation)):
            return None
        files = folder / version
        for variant in ("source", "edited"):
            path = files / f"{variant}.mp4"
            stat = path.stat()
            identity = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            if not stat.st_size or _digest(path, identity) != manifest[f"{variant}_sha256"]:
                return None
        return OwnerProof(files, version, name, observation)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def allowed(ws: uuid.UUID, scoped_workspace: uuid.UUID | None) -> bool:
    return scoped_workspace is None and ws in owner_workspace_ids()


async def attach(ws: uuid.UUID, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        hook_id = row["id"]
        if hook_id in HOOK_IDS:
            proof = await read(ws, hook_id)
            row["owner_proof"] = proof.card(hook_id) if proof else {"status": "needs_footage"}
            row["has_example_footage"] = proof is not None
            row["preview_url"] = row["owner_proof"].get("edited_url")
