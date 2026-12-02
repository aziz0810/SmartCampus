"""Argon2 password hashing and verification (matches seed loader & architecture spec)."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()
# Pre-computed valid Argon2id hash used to equalize timing on unknown-email logins.
_DUMMY_HASH = _hasher.hash("smartcampus-dummy-timing-equalizer")


def hash_password(plain: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    try:
        return _hasher.verify(hashed, plain)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy(plain: str) -> None:
    """Perform a dummy Argon2 verification when the account does not exist."""
    verify_password(plain, _DUMMY_HASH)


def needs_rehash(hashed: str) -> bool:
    """Return True if the stored hash should be upgraded to current Argon2 parameters."""
    try:
        return _hasher.check_needs_rehash(hashed)
    except InvalidHashError:
        return False
