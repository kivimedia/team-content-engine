"""Reject sensitive material before a repository proof reaches TCE storage or extraction."""
import json
from pathlib import Path
import re

from tce.editorial.safety import _CREDENTIAL, _TOKEN_URL
from tce.settings import settings

# File names are inspected in memory only. A rejected source records a category,
# SHA and numeric metadata, never the path, value, commit message or diff.
_PRIVATE_PATH = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]*)?|\.netrc|\.npmrc|\.pypirc|id_(?:rsa|ed25519)(?:\.pub)?|"
    r"(?:[\w.-]*[-_.])?(?:creds|credential|secret|password|private[-_]?key|service[-_]?account)[^/]*)(?:/|$)|"
    r"\.(?:pem|p12|pfx|key|kdbx|env)$", re.I,
)
_PRIVATE_TEXT = re.compile(
    r"-----BEGIN [^\n]*PRIVATE KEY-----|"
    r"(?:https?|postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?)://[^\s/]+:[^\s/@]+@|"
    r"(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|authorization)"
    r"[\s'\"-]*[:=][\s'\"]*(?:bearer\s+)?[^\s'\";,)}]{4,}|"
    r"\b(?:bearer\s+[a-z0-9._~+/-]{12,}|sb_secret_[a-z0-9_-]{12,}|[rs]k_(?:live|test)_[a-z0-9]{12,})|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}", re.I,
)


POLICY_FILE = Path.home() / "state/tce/github-privacy.json"


def repo_policy() -> dict | None:
    """None means no trustworthy policy: only metadata for any private repo."""
    try:
        values = json.loads(POLICY_FILE.read_text(encoding="utf-8"))["repositories"]
        if not isinstance(values, dict) or not values:
            return None
        result = {}
        for key, config in values.items():
            if not (key.isascii() and key.isdecimal() and isinstance(config, dict)):
                return None
            shas = config.get("withhold_commits")
            if not isinstance(shas, list) or not all(
                isinstance(v, str) and re.fullmatch(r"[a-f0-9]{40}", v) for v in shas
            ):
                return None
            approved = {}
            for sha, blob in config.get("reviewed_readmes", {}).items():
                if sha not in shas or not isinstance(blob, str) or not re.fullmatch(r"[a-f0-9]{40}", blob):
                    return None
                approved[sha] = {"README.md": blob}
            for sha, entries in config.get("reviewed_files", {}).items():
                if sha not in shas or not isinstance(entries, dict) or len(entries) > 2:
                    return None
                for path, blob in entries.items():
                    if (not re.fullmatch(r"[A-Za-z0-9][\w./-]{0,199}\.(?:md|py|tsx?|jsx?|php|css)", path, re.I)
                            or ".." in path.split("/") or _PRIVATE_PATH.search(path) or sensitive_text(path)
                            or not isinstance(blob, str) or not re.fullmatch(r"[a-f0-9]{40}", blob)):
                        return None
                    approved.setdefault(sha, {})[path] = blob
            result[key] = {"withhold": sorted(set(shas)), "files": approved}
        # Legacy private setting still protects an ID if its file entry is absent.
        for value in (settings.github_metadata_only_repo_ids or "").split(","):
            key = value.strip()
            if key:
                if not (key.isascii() and key.isdecimal()):
                    return None
                result.setdefault(key, {"withhold": [], "files": {}})
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def protection(repo: dict, policy: dict | None) -> tuple[bool, list[str]]:
    if policy is None:
        return bool(repo.get("private")), []
    shas = policy.get(str(repo.get("id")), {}).get("withhold")
    return shas == [], shas or []


def sensitive_text(value: str) -> bool:
    return any(rule.search(value) for rule in (_CREDENTIAL, _TOKEN_URL, _PRIVATE_TEXT))


def sensitive_field(kind: str, value: str) -> bool:
    if kind == "path":
        return bool(_PRIVATE_PATH.search(value)) or sensitive_text(value)
    if kind != "message":
        return sensitive_text(value)
    # Git's generated revert trailer contains a real object ID, often the only
    # evidence linking a reversal to the earlier change during grouping.
    return sensitive_text(re.sub(r"(?im)^This reverts commit [a-f0-9]{40}\.?$", "", value))


def sensitive_detail(detail: dict) -> bool:
    if sensitive_field("message", (detail.get("commit") or {}).get("message") or ""):
        return True
    for file in detail.get("files") or []:
        paths = (file.get("filename") or "", file.get("previous_filename") or "")
        if any(sensitive_field("path", path) for path in paths):
            return True
        if sensitive_text(file.get("patch") or ""):
            return True
    return False
