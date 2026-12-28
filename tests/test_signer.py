"""开放 API 签名与官方 Node.js 示例的语义核对。"""

from __future__ import annotations

import base64
import hashlib
import unittest

from armp_bot.errors import ConfigurationError
from armp_bot.signer import (
    ALGORITHM,
    HEADER_KEY,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    Ed25519Signer,
    b64url_nopad,
    build_canonical,
    canonical_query,
    make_nonce,
)

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:  # pragma: no cover - 缺少可选运行依赖时保留其他测试
    Ed25519PrivateKey = None  # type: ignore[assignment,misc]


KEY_ID = "ak_0123456789abcdef"
NONCE = "fixed_nonce_0123456789abcdefghij"
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


class CanonicalRequestTests(unittest.TestCase):
    def test_query_matches_rfc3986_sorting_and_keeps_duplicates(self) -> None:
        raw = "b=last&a=two&a=first&q=%E8%B4%A7%E8%BF%90%20A%2BB%21&empty=&flag&utf8=%e4%b8%ad"
        expected = "a=first&a=two&b=last&empty=&flag=&q=%E8%B4%A7%E8%BF%90%20A%2BB%21&utf8=%E4%B8%AD"
        self.assertEqual(canonical_query(raw), expected)
        self.assertEqual(canonical_query("?" + raw), expected)

    def test_plus_is_decoded_as_space_like_urlsearchparams(self) -> None:
        self.assertEqual(canonical_query("q=hello+world"), "q=hello%20world")
        self.assertEqual(canonical_query("a+b=c+d"), "a%20b=c%20d")
        # Mapping 值被视为尚未编码的原始文本，加号本身应保留为 %2B。
        self.assertEqual(canonical_query({"q": "hello+world"}), "q=hello%2Bworld")

    def test_reserved_characters_follow_encodeuricomponent(self) -> None:
        self.assertEqual(canonical_query({"x": "!*'()~ -._"}), "x=%21%2A%27%28%29~%20-._")

    def test_nine_line_string_has_no_trailing_newline_and_hashes_body(self) -> None:
        canonical = build_canonical(
            key_id=KEY_ID,
            method="get",
            url="https://ANYROADMP.COM:443/open/v1/vtcs?tag=a%20b&tag=a",
            body=b'{"note":"\\u8d27\\u8fd0"}',
            timestamp=1_795_000_000,
            nonce=NONCE,
        )
        # 直接按官方示例的字段顺序独立拼出期望值，避免复用实现里的 signing_string。
        body = b'{"note":"\\u8d27\\u8fd0"}'
        expected_lines = [
            "ARMP-ED25519",
            KEY_ID,
            "GET",
            "anyroadmp.com:443",
            "/open/v1/vtcs",
            "tag=a&tag=a%20b",
            "1795000000",
            NONCE,
            hashlib.sha256(body).hexdigest(),
        ]
        self.assertEqual(canonical.signing_string(), "\n".join(expected_lines))
        self.assertFalse(canonical.signing_string().endswith("\n"))

    def test_empty_body_empty_query_uses_blank_lines_and_sha256(self) -> None:
        canonical = build_canonical(
            key_id=KEY_ID,
            method="GET",
            url="https://anyroadmp.com/open/v1/servers",
            body=b"",
            timestamp=1_795_000_000,
            nonce=NONCE,
        )
        lines = canonical.signing_string().split("\n")
        self.assertEqual(lines[0], ALGORITHM)
        self.assertEqual(lines[4], "/open/v1/servers")
        self.assertEqual(lines[5], "")
        self.assertEqual(lines[8], EMPTY_SHA256)
        self.assertEqual(len(lines), 9)

    def test_invalid_key_url_and_nonce_are_rejected(self) -> None:
        for bad_key in ("", "ak_short", "pk_0123456789abcdef", "ak_0123456789ABCDEF"):
            with self.subTest(key=bad_key):
                with self.assertRaises(ConfigurationError):
                    build_canonical(
                        key_id=bad_key,
                        method="GET",
                        url="https://anyroadmp.com/open/v1/servers",
                        body=b"",
                        timestamp=1,
                        nonce=NONCE,
                    )
        for bad_url in (
            "http://anyroadmp.com/open/v1/servers",
            "https://user:pass@anyroadmp.com/open/v1/servers",
            "https://anyroadmp.com/open/v1/servers#fragment",
            "/open/v1/servers",
        ):
            with self.subTest(url=bad_url):
                with self.assertRaises(ConfigurationError):
                    build_canonical(
                        key_id=KEY_ID,
                        method="GET",
                        url=bad_url,
                        body=b"",
                        timestamp=1,
                        nonce=NONCE,
                    )
        for bad_nonce in ("short", "x" * 65, "contains space 123456789"):
            with self.subTest(nonce=bad_nonce):
                with self.assertRaises(ConfigurationError):
                    build_canonical(
                        key_id=KEY_ID,
                        method="GET",
                        url="https://anyroadmp.com/open/v1/servers",
                        body=b"",
                        timestamp=1,
                        nonce=bad_nonce,
                    )

    def test_generated_nonce_has_required_entropy_shape(self) -> None:
        nonces = {make_nonce() for _ in range(32)}
        self.assertEqual(len(nonces), 32)
        for value in nonces:
            self.assertRegex(value, r"^[A-Za-z0-9_-]{16,64}$")


@unittest.skipUnless(Ed25519PrivateKey is not None, "需要 cryptography 运行依赖")
class Ed25519SigningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key = Ed25519PrivateKey.generate()
        pem = self.key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.signer = Ed25519Signer(KEY_ID, pem)

    def test_headers_verify_with_public_key_and_are_unpadded_base64url(self) -> None:
        url = "https://anyroadmp.com/open/v1/players?limit=5&q=%E8%B4%A7%E8%BF%90%20A%2BB%21"
        headers = self.signer.headers(method="get", url=url, timestamp=1_795_000_000, nonce=NONCE)
        canonical = build_canonical(
            key_id=KEY_ID, method="GET", url=url, body=b"", timestamp=1_795_000_000, nonce=NONCE
        )
        signature = headers[HEADER_SIGNATURE]
        self.assertNotIn("=", signature)
        self.assertEqual(
            headers,
            {
                HEADER_KEY: KEY_ID,
                HEADER_TIMESTAMP: "1795000000",
                HEADER_NONCE: NONCE,
                HEADER_SIGNATURE: signature,
            },
        )
        raw_signature = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        self.assertEqual(len(raw_signature), 64)
        self.key.public_key().verify(raw_signature, canonical.signing_string().encode("utf-8"))

    def test_tampered_query_invalidates_signature(self) -> None:
        url = "https://anyroadmp.com/open/v1/vtcs?limit=5&q=trucking"
        headers = self.signer.headers(method="GET", url=url, timestamp=1, nonce=NONCE)
        raw_signature = base64.urlsafe_b64decode(
            headers[HEADER_SIGNATURE] + "=" * (-len(headers[HEADER_SIGNATURE]) % 4)
        )
        changed = build_canonical(
            key_id=KEY_ID,
            method="GET",
            url=url.replace("trucking", "truckinG"),
            body=b"",
            timestamp=1,
            nonce=NONCE,
        )
        with self.assertRaises(InvalidSignature):
            self.key.public_key().verify(raw_signature, changed.signing_string().encode("utf-8"))

    def test_repr_does_not_expose_private_material(self) -> None:
        text = repr(self.signer)
        self.assertIn(KEY_ID, text)
        self.assertNotIn("PRIVATE KEY", text)
        self.assertLess(len(text), 120)

    def test_non_ed25519_key_is_rejected_readably(self) -> None:
        from cryptography.hazmat.primitives.asymmetric import rsa

        wrong = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = wrong.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        with self.assertRaisesRegex(ConfigurationError, "类型不是 Ed25519"):
            Ed25519Signer(KEY_ID, pem)
        with self.assertRaisesRegex(ConfigurationError, "无法读取"):
            Ed25519Signer(KEY_ID, b"not a PEM private key")

    def test_base64url_helper_has_no_padding(self) -> None:
        self.assertEqual(b64url_nopad(b"\xfb\xff"), "-_8")


if __name__ == "__main__":
    unittest.main()
