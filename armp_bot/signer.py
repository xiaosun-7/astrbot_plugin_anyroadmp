"""AnyRoadMP Open API 的 Ed25519 请求签名。

协议来源：https://anyroadmp.com/developers/api
本模块为独立实现，只依赖 ``cryptography``。
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import quote, unquote_plus, urlsplit

from .errors import ConfigurationError

ALGORITHM = "ARMP-ED25519"
HEADER_KEY = "X-ARMP-Key"
HEADER_TIMESTAMP = "X-ARMP-Timestamp"
HEADER_NONCE = "X-ARMP-Nonce"
HEADER_SIGNATURE = "X-ARMP-Signature"
_KEY_ID_RE = re.compile(r"^ak_[0-9a-f]{16}$")
_NONCE_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"


def _pct(value: str) -> str:
    """RFC 3986 百分号编码：只保留非保留字符。"""

    return quote(value, safe="-._~")


def canonical_query(query: str | Mapping[str, object] | None) -> str:
    """把原始查询串规范化为签名所需形式。

    先解码再编码，避免原始串里 ``+``、空格或大小写百分号造成歧义；
    然后按编码后的名称、值排序。同名参数稳定保留，空值不丢弃。
    """

    if not query:
        return ""
    if isinstance(query, str):
        raw = query.lstrip("?")
        if not raw:
            return ""
        pairs: list[tuple[str, str]] = []
        for field in raw.split("&"):
            key, sep, value = field.partition("=")
            # 与 WHATWG URLSearchParams 一致：表单式查询串里的 ``+`` 表示空格。
            # 客户端自身始终用 %20 编码空格；这里同时兼容调用方传入的原始查询串。
            pairs.append((unquote_plus(key), unquote_plus(value) if sep else ""))
    else:
        pairs = [(str(key), str(value)) for key, value in query.items()]
    encoded = sorted((_pct(key), _pct(value)) for key, value in pairs)
    return "&".join(f"{key}={value}" for key, value in encoded)


@dataclass(frozen=True, slots=True)
class CanonicalRequest:
    key_id: str
    method: str
    host: str
    path: str
    query: str
    timestamp: int
    nonce: str
    body_sha256: str

    def signing_string(self) -> str:
        return "\n".join(
            (
                ALGORITHM,
                self.key_id,
                self.method,
                self.host,
                self.path,
                self.query,
                str(self.timestamp),
                self.nonce,
                self.body_sha256,
            )
        )


def build_canonical(
    *,
    key_id: str,
    method: str,
    url: str,
    body: bytes,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> CanonicalRequest:
    """根据协议第 2 节构造待签字符串的所有组成部分。"""

    if not _KEY_ID_RE.match(key_id):
        raise ConfigurationError("Key ID 格式有误，应形如 ak_ 开头的 16 位小写十六进制字符。")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ConfigurationError("「官方开放接口」的接口地址必须是带主机名的 HTTPS 地址。")
    if parts.username or parts.password or parts.fragment:
        raise ConfigurationError("「官方开放接口」的接口地址不能包含用户信息或片段。")
    method_upper = method.strip().upper()
    if not method_upper:
        raise ConfigurationError("HTTP 方法不能为空。")
    nonce_value = nonce or make_nonce()
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", nonce_value):
        raise ConfigurationError("nonce 必须由 16–64 位字母、数字、下划线或连字符组成。")
    host = parts.hostname.lower()
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    ts = int(time.time()) if timestamp is None else int(timestamp)
    return CanonicalRequest(
        key_id=key_id,
        method=method_upper,
        host=host,
        path=parts.path or "/",
        query=canonical_query(parts.query),
        timestamp=ts,
        nonce=nonce_value,
        body_sha256=hashlib.sha256(body).hexdigest(),
    )


def make_nonce() -> str:
    # 32 个字符来自 CSPRNG；不引入可预测的计数器或时间种子。
    return "".join(secrets.choice(_NONCE_ALPHABET) for _ in range(32))


def b64url_nopad(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


class Ed25519Signer:
    """从 PKCS#8 PEM 私钥加载的签名器。私钥不参与 repr，也不写入日志。"""

    def __init__(self, key_id: str, private_key_pem: bytes) -> None:
        if not _KEY_ID_RE.match(key_id):
            raise ConfigurationError("Key ID 格式有误，应形如 ak_ 开头的 16 位小写十六进制字符。")
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
        except ImportError as exc:  # pragma: no cover - 环境缺依赖时给出可操作提示
            raise ConfigurationError(
                "启用「官方开放接口」需要 cryptography 依赖，请先执行 pip install cryptography。"
            ) from exc
        try:
            key = load_pem_private_key(private_key_pem, password=None)
        except (ValueError, TypeError) as exc:
            raise ConfigurationError("Ed25519 私钥无法读取：请确认文件是未加密的 PKCS#8 PEM。") from exc
        if not isinstance(key, Ed25519PrivateKey):
            raise ConfigurationError("提供的私钥类型不是 Ed25519。")
        self._key_id = key_id
        self._key = key

    @classmethod
    def from_file(cls, key_id: str, path: object) -> Ed25519Signer:
        from pathlib import Path

        private_path = Path(path)  # type: ignore[arg-type]
        try:
            # 仅在加载瞬间读取，不缓存为模块级变量。
            return cls(key_id, private_path.read_bytes())
        except OSError as exc:
            raise ConfigurationError(
                "找不到「官方开放接口」的私钥文件，请检查插件设置里的「Ed25519 私钥路径」。"
            ) from exc

    def sign(self, canonical: CanonicalRequest) -> str:
        try:
            signature = self._key.sign(canonical.signing_string().encode("utf-8"))
        except Exception as exc:  # cryptography 的签名异常类型随版本略有差异
            raise ConfigurationError("生成请求签名失败，请检查私钥与 KeyId 是否匹配。") from exc
        return b64url_nopad(signature)

    def headers(
        self,
        *,
        method: str,
        url: str,
        body: bytes = b"",
        timestamp: int | None = None,
        nonce: str | None = None,
    ) -> dict[str, str]:
        canonical = build_canonical(
            key_id=self._key_id,
            method=method,
            url=url,
            body=body,
            timestamp=timestamp,
            nonce=nonce,
        )
        return {
            HEADER_KEY: self._key_id,
            HEADER_TIMESTAMP: str(canonical.timestamp),
            HEADER_NONCE: canonical.nonce,
            HEADER_SIGNATURE: self.sign(canonical),
        }

    def __repr__(self) -> str:
        return f"Ed25519Signer(key_id={self._key_id!r})"
