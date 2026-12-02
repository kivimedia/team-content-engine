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
from tce.hooks.formats import BY_ID as FORMATS
from tce.settings import settings

HOOK_IDS = frozenset(hook.id for hook in NEW_OPENINGS)


@dataclass(frozen=True)
class OwnerProof:
    folder: Path
    version: str
    source_label: str
    observation: str
    status: str
    mechanism: str
    remaining: str

    def card(self, resource: str) -> dict[str, str]:
        base = f"hooks/{resource}/owner-proof/{self.version}"
        card = {
            "status": self.status,
            "source_label": self.source_label,
            "observation": self.observation,
            "source_url": f"{base}/source",
            "edited_url": f"{base}/edited",
        }
        if self.mechanism:
            card["mechanism"] = self.mechanism
        if self.remaining:
            card["remaining"] = self.remaining
        return card


@lru_cache(maxsize=64)
def _digest(path: Path, file_identity: tuple[int, int, int, int]) -> str:
    """Re-hash an immutable clip only when the underlying file changes."""
    with path.open("rb") as file:
        if file.read(12)[4:8] != b"ftyp":
            return ""
        file.seek(0)
        return hashlib.file_digest(file, "sha256").hexdigest()


async def read(ws: uuid.UUID, item_id: str, *, is_format: bool = False) -> OwnerProof | None:
    # A newly published take can be large. Its first verification must not hold the API loop.
    return await asyncio.to_thread(_read, ws, item_id, is_format)


def _read(ws: uuid.UUID, item_id: str, is_format: bool) -> OwnerProof | None:
    if item_id not in (FORMATS if is_format else HOOK_IDS):
        return None
    root = Path(settings.evidence_upload_dir) / "studio-owner-proofs" / str(ws)
    folder = (root / "formats" if is_format else root) / item_id
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            return None
        status = manifest.get("status")
        if status not in (("verified", "partial") if is_format else ("verified",)):
            return None
        mechanism = manifest.get("mechanism", "") if is_format else ""
        remaining = manifest.get("remaining", "") if status == "partial" else ""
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
        required = [name, observation]
        if is_format:
            required.append(mechanism)
        if status == "partial":
            required.append(remaining)
        if not all(isinstance(value, str) and value.strip() for value in required):
            return None
        files = folder / version
        for variant in ("source", "edited"):
            path = files / f"{variant}.mp4"
            stat = path.stat()
            identity = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            if not stat.st_size or _digest(path, identity) != manifest[f"{variant}_sha256"]:
                return None
        return OwnerProof(files, version, name, observation, status, mechanism, remaining)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def allowed(ws: uuid.UUID, scoped_workspace: uuid.UUID | None) -> bool:
    return scoped_workspace is None and ws in owner_workspace_ids()


async def attach(ws: uuid.UUID, rows: list[dict[str, Any]], *, is_format: bool = False) -> None:
    for row in rows:
        item_id = row["id"]
        if item_id not in (FORMATS if is_format else HOOK_IDS):
            continue
        proof = await read(ws, item_id, is_format=is_format)
        resource = f"formats/{item_id}" if is_format else item_id
        row["owner_proof"] = proof.card(resource) if proof else {"status": "needs_footage"}
        if not is_format:
            row["has_example_footage"] = proof is not None
            row["preview_url"] = row["owner_proof"].get("edited_url")
