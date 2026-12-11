"""
Local encrypted vault for the CV and the master CV.

Guarantees:
- Authenticated encryption (AES-256-GCM). The header (id, kind, dates) is
  authenticated: tampering with the expiry date invalidates the file.
- The key lives in the OS keychain (via `keyring`), never on disk, never in
  the repository.
- Access by opaque identifier; limited retention (90 days by default);
  deletion on demand.
- No CV content in exceptions or logs.
- Storing a CV requires a recorded consent (date + scope).

This module never calls an LLM: it is deterministic code.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DEFAULT_DIR = Path(".vault")
DEFAULT_TTL_DAYS = 90
KEYRING_SERVICE = "job-search-swarm"
KEYRING_USER = "vault-key"
CONSENT_FILE = "consent.jsonl"
MAGIC = b"JSV1"  # format version
NONCE_LEN = 12


class VaultError(Exception):
    """Vault error. The message never contains CV content."""


class ConsentRequired(VaultError):
    pass


class ItemNotFound(VaultError):
    pass


class ItemExpired(VaultError):
    pass


class IntegrityError(VaultError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------- key

def keyring_key_provider() -> bytes:
    """Get (or create) the 32-byte key in the OS keychain."""
    import keyring

    stored = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    if stored:
        return base64.b64decode(stored)
    key = AESGCM.generate_key(bit_length=256)
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, base64.b64encode(key).decode())
    return key


# ------------------------------------------------------------------ models

@dataclass(frozen=True)
class ItemInfo:
    """Item metadata. Never contains content."""

    id: str
    kind: str
    created_at: datetime
    expires_at: datetime


# -------------------------------------------------------------------- vault

class Vault:
    def __init__(
        self,
        directory: Path | str = DEFAULT_DIR,
        key_provider: Callable[[], bytes] = keyring_key_provider,
    ) -> None:
        self.dir = Path(directory)
        self._key_provider = key_provider
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)

    # -- consent -----------------------------------------------------------

    def record_consent(self, scope: str, granted: bool = True) -> None:
        """Log a consent (or its withdrawal): date, scope, decision."""
        entry = {"at": _now().isoformat(), "scope": scope, "granted": granted}
        path = self.dir / CONSENT_FILE
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        os.chmod(path, 0o600)

    def consent_log(self) -> list[dict]:
        path = self.dir / CONSENT_FILE
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]

    def has_consent(self, scope: str) -> bool:
        """The latest event for this scope decides."""
        state = False
        for entry in self.consent_log():
            if entry["scope"] == scope:
                state = entry["granted"]
        return state

    # -- write / read -------------------------------------------------------

    def put(
        self,
        data: bytes,
        kind: str,
        *,
        ttl_days: int = DEFAULT_TTL_DAYS,
        consent_scope: str | None = "cv_parsing",
    ) -> str:
        """Encrypt and store `data`. Returns the opaque identifier.

        `consent_scope=None` disables the check (e.g. non-personal items).
        For a CV, keep the default value.
        """
        if consent_scope is not None and not self.has_consent(consent_scope):
            raise ConsentRequired(f"Missing consent for scope '{consent_scope}'.")
        if ttl_days <= 0:
            raise VaultError("ttl_days must be positive.")

        item_id = uuid.uuid4().hex
        created = _now()
        header = {
            "id": item_id,
            "kind": kind,
            "created_at": created.isoformat(),
            "expires_at": (created + timedelta(days=ttl_days)).isoformat(),
        }
        header_bytes = json.dumps(header, sort_keys=True).encode()
        nonce = secrets.token_bytes(NONCE_LEN)
        ciphertext = AESGCM(self._key()).encrypt(nonce, data, header_bytes)

        blob = MAGIC + len(header_bytes).to_bytes(4, "big") + header_bytes + nonce + ciphertext
        self._write_atomic(self._path(item_id), blob)
        return item_id

    def get(self, item_id: str) -> bytes:
        """Decrypt the item. An expired item is deleted and refused."""
        header, nonce, ciphertext, header_bytes = self._read(item_id)
        if _now() >= datetime.fromisoformat(header["expires_at"]):
            self.delete(item_id)
            raise ItemExpired(f"Item {item_id} expired and deleted.")
        try:
            return AESGCM(self._key()).decrypt(nonce, ciphertext, header_bytes)
        except InvalidTag:
            raise IntegrityError(
                f"Item {item_id} unreadable: wrong key or tampered file."
            ) from None

    # -- management -----------------------------------------------------------

    def info(self, item_id: str) -> ItemInfo:
        header, *_ = self._read(item_id)
        return self._info(header)

    def list(self) -> list[ItemInfo]:
        infos = []
        for path in sorted(self.dir.glob("*.enc")):
            try:
                header, *_ = self._read(path.stem)
            except VaultError:
                continue
            infos.append(self._info(header))
        return infos

    def delete(self, item_id: str) -> bool:
        """Delete the item (best-effort overwrite of the bytes first)."""
        path = self._path(item_id)
        if not path.exists():
            return False
        size = path.stat().st_size
        with open(path, "r+b") as f:
            f.write(secrets.token_bytes(size))
            f.flush()
            os.fsync(f.fileno())
        path.unlink()
        return True

    def delete_all(self) -> int:
        count = sum(self.delete(p.stem) for p in list(self.dir.glob("*.enc")))
        return count

    def purge_expired(self) -> int:
        """Delete every item whose retention period has elapsed."""
        count = 0
        for info in self.list():
            if _now() >= info.expires_at:
                count += self.delete(info.id)
        return count

    # -- internals ------------------------------------------------------------

    def _key(self) -> bytes:
        key = self._key_provider()
        if len(key) != 32:
            raise VaultError("The vault key must be 32 bytes long.")
        return key

    def _path(self, item_id: str) -> Path:
        # Prevent path traversal: the id must be 32 lowercase hex characters.
        if len(item_id) != 32 or any(c not in "0123456789abcdef" for c in item_id):
            raise ItemNotFound("Invalid identifier.")
        return self.dir / f"{item_id}.enc"

    def _read(self, item_id: str) -> tuple[dict, bytes, bytes, bytes]:
        path = self._path(item_id)
        if not path.exists():
            raise ItemNotFound(f"Item {item_id} not found.")
        blob = path.read_bytes()
        if not blob.startswith(MAGIC):
            raise IntegrityError(f"Item {item_id}: unknown format.")
        pos = len(MAGIC)
        hlen = int.from_bytes(blob[pos : pos + 4], "big")
        pos += 4
        header_bytes = blob[pos : pos + hlen]
        pos += hlen
        nonce = blob[pos : pos + NONCE_LEN]
        ciphertext = blob[pos + NONCE_LEN :]
        try:
            header = json.loads(header_bytes)
        except ValueError:
            raise IntegrityError(f"Item {item_id}: corrupted header.") from None
        return header, nonce, ciphertext, header_bytes

    @staticmethod
    def _info(header: dict) -> ItemInfo:
        return ItemInfo(
            id=header["id"],
            kind=header["kind"],
            created_at=datetime.fromisoformat(header["created_at"]),
            expires_at=datetime.fromisoformat(header["expires_at"]),
        )

    @staticmethod
    def _write_atomic(path: Path, blob: bytes) -> None:
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:  # the temp file only ever holds ciphertext
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
