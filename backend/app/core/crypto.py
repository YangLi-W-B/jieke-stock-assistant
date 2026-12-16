from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet


def _derive_fernet_key(secret_key: str) -> bytes:
    digest = hashlib.sha256(secret_key.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


class SecretBox:
    """Symmetric Fernet encryption for locally persisted provider and LLM secrets."""

    def __init__(self, secret_key: str) -> None:
        self._fernet = Fernet(_derive_fernet_key(secret_key))

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")

    def encrypt_dict(self, data: dict[str, Any]) -> str:
        return self.encrypt(json.dumps(data, ensure_ascii=False))

    def decrypt_dict(self, ciphertext: str) -> dict[str, Any]:
        if not ciphertext:
            return {}
        return json.loads(self.decrypt(ciphertext))


def mask_secret(value: str) -> str:
    """Mask secret values for safe display in API responses."""
    if not value:
        return ""
    if len(value) <= 6:
        return "****"
    prefix = value[:3] if len(value) >= 10 else ""
    return f"{prefix}****{value[-4:]}"


def mask_config_dict(config: dict[str, Any]) -> dict[str, Any]:
    sensitive_tokens = ("key", "token", "secret", "password", "webhook")
    masked: dict[str, Any] = {}
    for k, v in config.items():
        if isinstance(v, str) and any(tok in k.lower() for tok in sensitive_tokens):
            masked[k] = mask_secret(v)
        else:
            masked[k] = v
    return masked
