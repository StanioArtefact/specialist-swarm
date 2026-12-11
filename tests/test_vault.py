import os
import stat
from datetime import timedelta

import pytest

import tools.vault as vault_mod
from tools.vault import (
    ConsentRequired,
    IntegrityError,
    ItemExpired,
    ItemNotFound,
    Vault,
)

SECRET = b"John Smith - john.smith@example.com - 555 0100 - Data Scientist"
KEY = bytes(range(32))


@pytest.fixture
def v(tmp_path):
    vault = Vault(tmp_path / "vault", key_provider=lambda: KEY)
    vault.record_consent("cv_parsing")
    return vault


# ------------------------------------------------------------ encryption

def test_roundtrip(v):
    item_id = v.put(SECRET, "cv")
    assert v.get(item_id) == SECRET


def test_plaintext_not_on_disk(v):
    item_id = v.put(SECRET, "cv")
    raw = (v.dir / f"{item_id}.enc").read_bytes()
    assert b"Smith" not in raw and b"example.com" not in raw


def test_two_puts_have_distinct_ids_and_ciphertexts(v):
    a, b = v.put(SECRET, "cv"), v.put(SECRET, "cv")
    assert a != b
    assert (v.dir / f"{a}.enc").read_bytes() != (v.dir / f"{b}.enc").read_bytes()


def test_wrong_key_is_rejected(v):
    item_id = v.put(SECRET, "cv")
    other = Vault(v.dir, key_provider=lambda: bytes(32))
    with pytest.raises(IntegrityError):
        other.get(item_id)


def test_tampered_ciphertext_is_rejected(v):
    item_id = v.put(SECRET, "cv")
    path = v.dir / f"{item_id}.enc"
    blob = bytearray(path.read_bytes())
    blob[-1] ^= 0x01
    path.write_bytes(bytes(blob))
    with pytest.raises(IntegrityError):
        v.get(item_id)


def test_tampered_expiry_header_is_rejected(v):
    """Pushing back the expiry date must invalidate the file."""
    item_id = v.put(SECRET, "cv", ttl_days=1)
    path = v.dir / f"{item_id}.enc"
    blob = path.read_bytes()
    year = str(v.info(item_id).expires_at.year).encode()
    assert year in blob
    path.write_bytes(blob.replace(year, str(int(year) + 5).encode(), 1))
    with pytest.raises(IntegrityError):
        v.get(item_id)


def test_bad_key_length_rejected(tmp_path):
    vault = Vault(tmp_path / "v", key_provider=lambda: b"short")
    vault.record_consent("cv_parsing")
    with pytest.raises(vault_mod.VaultError):
        vault.put(SECRET, "cv")


# ------------------------------------------------------------------- TTL

def test_default_ttl_is_90_days(v):
    info = v.info(v.put(SECRET, "cv"))
    assert info.expires_at - info.created_at == timedelta(days=90)


def test_expired_item_is_refused_and_deleted(v, monkeypatch):
    item_id = v.put(SECRET, "cv", ttl_days=1)
    real_now = vault_mod._now
    monkeypatch.setattr(vault_mod, "_now", lambda: real_now() + timedelta(days=2))
    with pytest.raises(ItemExpired):
        v.get(item_id)
    assert not (v.dir / f"{item_id}.enc").exists()


def test_purge_expired_only_removes_expired(v, monkeypatch):
    short = v.put(SECRET, "cv", ttl_days=1)
    long = v.put(SECRET, "cv", ttl_days=90)
    real_now = vault_mod._now
    monkeypatch.setattr(vault_mod, "_now", lambda: real_now() + timedelta(days=2))
    assert v.purge_expired() == 1
    assert [i.id for i in v.list()] == [long]
    assert short not in [i.id for i in v.list()]


def test_non_positive_ttl_rejected(v):
    with pytest.raises(vault_mod.VaultError):
        v.put(SECRET, "cv", ttl_days=0)


# ----------------------------------------------------------- deletion

def test_delete_removes_file(v):
    item_id = v.put(SECRET, "cv")
    assert v.delete(item_id) is True
    assert not (v.dir / f"{item_id}.enc").exists()
    with pytest.raises(ItemNotFound):
        v.get(item_id)


def test_delete_missing_returns_false(v):
    assert v.delete("0" * 32) is False


def test_delete_all(v):
    v.put(SECRET, "cv")
    v.put(SECRET, "master_cv")
    assert v.delete_all() == 2
    assert v.list() == []


def test_no_temp_files_left(v):
    v.put(SECRET, "cv")
    assert not list(v.dir.glob("*.tmp"))


# ----------------------------------------------------------- consent

def test_put_without_consent_is_refused(tmp_path):
    vault = Vault(tmp_path / "v", key_provider=lambda: KEY)
    with pytest.raises(ConsentRequired):
        vault.put(SECRET, "cv")
    assert vault.list() == []


def test_consent_is_logged_with_date_and_scope(v):
    entry = v.consent_log()[0]
    assert entry["scope"] == "cv_parsing" and entry["granted"] is True and entry["at"]


def test_revoked_consent_blocks_new_puts(v):
    v.record_consent("cv_parsing", granted=False)
    assert v.has_consent("cv_parsing") is False
    with pytest.raises(ConsentRequired):
        v.put(SECRET, "cv")


def test_consent_is_per_scope(v):
    assert v.has_consent("other_scope") is False


def test_consent_log_survives_item_deletion(v):
    v.put(SECRET, "cv")
    v.delete_all()
    assert len(v.consent_log()) == 1


# ------------------------------------------------------------- security

def test_path_traversal_ids_rejected(v):
    for bad in ["../../etc/passwd", "x" * 32, "", "A" * 32]:
        with pytest.raises(ItemNotFound):
            v.get(bad)


def test_file_permissions_are_private(v):
    item_id = v.put(SECRET, "cv")
    assert stat.S_IMODE(os.stat(v.dir).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(v.dir / f"{item_id}.enc").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(v.dir / vault_mod.CONSENT_FILE).st_mode) == 0o600


def test_errors_never_contain_cv_content(v):
    item_id = v.put(SECRET, "cv")
    path = v.dir / f"{item_id}.enc"
    blob = bytearray(path.read_bytes())
    blob[-1] ^= 0x01
    path.write_bytes(bytes(blob))
    with pytest.raises(IntegrityError) as exc:
        v.get(item_id)
    assert b"Smith".decode() not in str(exc.value)


def test_list_exposes_metadata_only(v):
    item_id = v.put(SECRET, "cv")
    info = v.list()[0]
    assert info.id == item_id and info.kind == "cv"
    assert "Smith" not in repr(info)
