"""Client encryption-key management.

The user's raw 256-bit encryption key is never transmitted. Instead, a
key-encryption-key (KEK) is derived from the user's password via Argon2id,
and the raw key is stored encrypted (AES-256-GCM) on nodes.

Changing a password only requires re-encrypting the key blob — not re-encrypting
every file the user owns.
"""

import base64
import os

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_TIME_COST = 2
_MEMORY_COST = 65_536  # 64 MiB
_PARALLELISM = 2
_HASH_LEN = 32
_SALT_LEN = 16
_NONCE_LEN = 12


def _derive_kek(password: str, salt: bytes) -> bytes:
    return hash_secret_raw(
        secret=password.encode(),
        salt=salt,
        time_cost=_TIME_COST,
        memory_cost=_MEMORY_COST,
        parallelism=_PARALLELISM,
        hash_len=_HASH_LEN,
        type=Type.ID,
    )


def generate_raw_key() -> bytes:
    """Generate a random 256-bit encryption key."""
    return os.urandom(32)


def encrypt_key(raw_key: bytes, password: str) -> str:
    """Wrap raw_key with a KEK derived from password. Returns base64 payload."""
    salt = os.urandom(_SALT_LEN)
    nonce = os.urandom(_NONCE_LEN)
    kek = _derive_kek(password, salt)
    ct = AESGCM(kek).encrypt(nonce, raw_key, None)
    # Payload layout: salt || nonce || ciphertext+tag
    return base64.b64encode(salt + nonce + ct).decode()


def decrypt_key(encrypted_key: str, password: str) -> bytes:
    """Unwrap and return the raw 32-byte key. Raises on wrong password."""
    payload = base64.b64decode(encrypted_key)
    salt = payload[:_SALT_LEN]
    nonce = payload[_SALT_LEN : _SALT_LEN + _NONCE_LEN]
    ct = payload[_SALT_LEN + _NONCE_LEN :]
    kek = _derive_kek(password, salt)
    return AESGCM(kek).decrypt(nonce, ct, None)
