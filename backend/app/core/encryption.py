"""
敏感信息加密服务
使用 Fernet 对称加密算法加密 API Key 等敏感信息
"""

import base64
import hashlib
import json
import logging
from functools import lru_cache
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings

logger = logging.getLogger(__name__)


def _derived_key(passphrase: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(passphrase.encode()).digest())


@lru_cache(maxsize=1)
def _keyring(configured_keys: str, legacy_secret: str) -> MultiFernet:
    ciphers = []
    for key in configured_keys.split(","):
        key = key.strip()
        if key:
            try:
                cipher = Fernet(key.encode())
            except ValueError:
                cipher = Fernet(_derived_key(key))
            ciphers.append(cipher)
    ciphers.append(Fernet(_derived_key(legacy_secret)))
    return MultiFernet(ciphers)


class EncryptionService:
    """加密服务 - 用于加密和解密敏感信息"""

    _instance: Optional["EncryptionService"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    @property
    def keyring(self) -> MultiFernet:
        return _keyring(settings.ENCRYPTION_KEYS, settings.SECRET_KEY)

    def encrypt(self, plaintext: str) -> str:
        """
        加密明文字符串

        Args:
            plaintext: 要加密的明文

        Returns:
            加密后的密文（base64编码）
        """
        if not plaintext:
            return ""

        encrypted = self.keyring.encrypt(plaintext.encode("utf-8"))
        return encrypted.decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        """
        解密密文字符串

        Args:
            ciphertext: 要解密的密文（base64编码）

        Returns:
            解密后的明文
        """
        if not ciphertext:
            return ""

        try:
            decrypted = self.keyring.decrypt(ciphertext.encode("utf-8"))
            return decrypted.decode("utf-8")
        except InvalidToken:
            if ciphertext.startswith("gAAAAA"):
                logger.warning(
                    "Cannot decrypt Fernet credential: invalid token or missing encryption key"
                )
            return ciphertext

    def is_encrypted(self, value: str) -> bool:
        """
        检查值是否已加密

        Args:
            value: 要检查的值

        Returns:
            是否已加密
        """
        if not value:
            return False

        try:
            # 尝试解密，如果成功说明是加密的
            self.keyring.decrypt(value.encode("utf-8"))
            return True
        except InvalidToken:
            return False


# 全局加密服务实例
encryption_service = EncryptionService()


def encrypt_sensitive_data(data: str) -> str:
    """加密敏感数据的便捷函数"""
    return encryption_service.encrypt(data)


def decrypt_sensitive_data(data: str) -> str:
    """解密敏感数据的便捷函数"""
    return encryption_service.decrypt(data)


def reencrypt_value(value: str) -> str:
    """Rotate a credential onto the primary key, preserving its Fernet timestamp."""
    if not value:
        return ""
    try:
        return encryption_service.keyring.rotate(value.encode()).decode()
    except InvalidToken:
        if value.startswith("gAAAAA"):
            logger.warning(
                "Cannot rotate Fernet credential: invalid token or missing encryption key"
            )
            raise
        return encrypt_sensitive_data(value)


def protect_embedding_key(other_config: dict) -> dict:
    """Encrypt the embedding credential in a saved configuration or legacy backup."""
    embedding = other_config.get("embedding_config")
    key = embedding.get("api_key") if isinstance(embedding, dict) else None
    if not key or encryption_service.is_encrypted(key):
        return other_config
    return {**other_config, "embedding_config": {**embedding, "api_key": reencrypt_value(key)}}


def without_embedding_key(other_config: dict) -> dict:
    embedding = other_config.get("embedding_config")
    if not isinstance(embedding, dict) or "api_key" not in embedding:
        return other_config
    return {
        **other_config,
        "embedding_config": {k: v for k, v in embedding.items() if k != "api_key"},
    }


# 需要加密的敏感字段列表
SENSITIVE_LLM_FIELDS = [
    "llmApiKey",
    "geminiApiKey",
    "openaiApiKey",
    "claudeApiKey",
    "qwenApiKey",
    "deepseekApiKey",
    "zhipuApiKey",
    "moonshotApiKey",
    "baiduApiKey",
    "minimaxApiKey",
    "doubaoApiKey",
    "openrouterApiKey",
    "siliconflowApiKey",
    "xaiApiKey",
    "mistralApiKey",
    "groqApiKey",
    "togetherApiKey",
    "fireworksApiKey",
    "azureApiKey",
    "llmCustomHeaders",
]
SENSITIVE_OTHER_FIELDS = [
    "githubToken",
    "gitlabToken",
    "giteaToken",
    "bitbucketToken",
    "gitblitToken",
]


def encrypt_config(config: dict, sensitive_fields: list, *, accept_encrypted: bool = False) -> dict:
    """加密配置中的敏感字段"""
    encrypted = config.copy()
    for field in sensitive_fields:
        if field in encrypted and encrypted[field]:
            value = encrypted[field]
            if field == "llmCustomHeaders" and isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False)
            encrypted[field] = (
                reencrypt_value(value) if accept_encrypted else encrypt_sensitive_data(value)
            )
    return encrypted


def decrypt_config(config: dict, sensitive_fields: list) -> dict:
    """解密配置中的敏感字段"""
    decrypted = config.copy()
    for field in sensitive_fields:
        if isinstance(decrypted.get(field), str) and decrypted[field]:
            decrypted[field] = decrypt_sensitive_data(decrypted[field])
    return decrypted
