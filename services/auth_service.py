from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from config import settings

_ph = PasswordHasher()
_signer = URLSafeTimedSerializer(settings.secret_key)
_SESSION_SALT = "ultra-store-session"


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_session_token(user_id: str) -> str:
    return _signer.dumps(user_id, salt=_SESSION_SALT)


def decode_session_token(token: str) -> str | None:
    """Return user_id or None if the token is invalid or expired."""
    try:
        return _signer.loads(
            token, salt=_SESSION_SALT, max_age=settings.session_ttl_seconds
        )
    except (BadSignature, SignatureExpired):
        return None
