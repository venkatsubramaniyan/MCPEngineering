"""Reusable password verification utilities.

Standard-library only. Operates on a caller-supplied credential
record; never reads data files, never logs passwords or hashes.
"""

import hashlib
import hmac

SUPPORTED_ALGORITHM = "pbkdf2_sha256"


def verify_password(password: str, credential_record: dict) -> bool:
    """Verify a password against a stored credential record.

    Args:
        password: The user-entered password.
        credential_record: A credential record containing
            password_hash, salt, algorithm and iterations.

    Returns:
        True only when the password matches the stored hash.
        Malformed or unsupported records are safely rejected
        with False; no sensitive details are exposed or logged.
    """
    if not isinstance(password, str) or not password:
        return False

    if not isinstance(credential_record, dict):
        return False

    algorithm = credential_record.get("algorithm")
    iterations = credential_record.get("iterations")
    stored_salt = credential_record.get("salt")
    stored_hash = credential_record.get("password_hash")

    if algorithm != SUPPORTED_ALGORITHM:
        return False

    if not isinstance(iterations, int) or iterations <= 0:
        return False

    if not isinstance(stored_salt, str) or not isinstance(stored_hash, str):
        return False

    try:
        salt_bytes = bytes.fromhex(stored_salt)
        hash_bytes = bytes.fromhex(stored_hash)
    except ValueError:
        return False

    if not salt_bytes or not hash_bytes:
        return False

    computed_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        iterations,
    )

    return hmac.compare_digest(computed_hash, hash_bytes)
