"""客户端传输契约：真实签名头、只读约束、重试边界与缓存复用。"""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from armp_bot.client import AnyRoadMPClient
from armp_bot.config import Settings
from armp_bot.errors import ConfigurationError, NotFoundError, OpenApiNotConfigured, UpstreamError
from armp_bot.signer import (
    HEADER_KEY,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    Ed25519Signer,
    build_canonical,
)

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:  # pragma: no cover - 缺少可选运行依赖时保留其他测试
    Ed25519PrivateKey = None  # type: ignore[assignment,misc]


KEY_ID = "ak_fedcba9876543210"


class _Response:
    def __init__(self, status: int, payload: object) -> None:
        self.status = status
        self._payload = payload

    async def json(self, *, content_type: str | None = None) -> object:
        return self._payload

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Session:
    def __init__(self, outcomes: list[int | BaseException], payload: object = None) -> None:
        self._outcomes = list(outcomes)
        self._payload = payload if payload is not None else {"ok": True}
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.closed = False

    def request(self, method: str, url: str, *, headers: dict[str, str]) -> _Response:
        self.calls.append((method, url, dict(headers)))
        outcome = self._outcomes.pop(0) if len(self._outcomes) > 1 else self._outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return _Response(outcome, self._payload)

    async def close(self) -> None:
        self.closed = True


@unittest.skipUnless(Ed25519PrivateKey is not None, "需要 cryptography 运行依赖")
class ClientTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.key = Ed25519PrivateKey.generate()
        pem = self.key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.signer = Ed25519Signer(KEY_ID, pem)
        self.settings = Settings(open_api_enabled=True, armp_key_id=KEY_ID)
        self.delays: list[float] = []
        self.sleep = self._sleep

    async def _sleep(self, delay: float) -> None:
        self.delays.append(delay)

    def _client(self, session: _Session, **kwargs: object) -> AnyRoadMPClient:
        return AnyRoadMPClient(self.settings, session=session, signer=self.signer, sleep=self.sleep, **kwargs)

    async def test_open_search_signs_the_exact_url_with_raw_utf8_keyword(self) -> None:
        session = _Session([200], payload={"items": []})
        async with self._client(session) as client:
            await client.open_search_players("货运 A+B!", limit=5)
        self.assertEqual(len(session.calls), 1)
        method, url, headers = session.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(
            url,
            "https://anyroadmp.com/open/v1/players?q=%E8%B4%A7%E8%BF%90%20A%2BB%21&limit=5",
        )
        canonical = build_canonical(
            key_id=KEY_ID,
            method=method,
            url=url,
            body=b"",
            timestamp=int(headers[HEADER_TIMESTAMP]),
            nonce=headers[HEADER_NONCE],
        )
        signature = headers[HEADER_SIGNATURE]
        self.assertEqual(headers[HEADER_KEY], KEY_ID)
        self.assertNotIn("=", signature)
        self.assertNotIn("+", signature)
        raw = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        self.key.public_key().verify(raw, canonical.signing_string().encode("utf-8"))

    async def test_signed_server_failure_is_not_retried(self) -> None:
        session = _Session([503], payload={"items": []})
        async with self._client(session) as client:
            with self.assertRaises(UpstreamError) as caught:
                await client.open_search_vtcs("truck", limit=5)
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(self.delays, [])

    async def test_signed_timeout_is_not_retried(self) -> None:
        session = _Session([TimeoutError("simulated")])
        async with self._client(session) as client:
            with self.assertRaises(UpstreamError):
                await client.open_vtc_by_tag("CITG")
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(self.delays, [])

    async def test_open_feature_is_disabled_by_default_without_reading_any_key(self) -> None:
        session = _Session([200])
        async with AnyRoadMPClient(Settings(), session=session) as client:
            with self.assertRaises(OpenApiNotConfigured):
                await client.open_search_players("truck")
        self.assertEqual(session.calls, [])

    async def test_public_transient_server_error_recovers_with_backoff(self) -> None:
        session = _Session([503, 502, 200], payload={"servers": []})
        async with self._client(session) as client:
            payload = await client.servers()
        self.assertEqual(payload, {"servers": []})
        self.assertEqual([call[0] for call in session.calls], ["GET", "GET", "GET"])
        self.assertTrue(all(call[2] == {} for call in session.calls))
        self.assertEqual(self.delays, [0.35, 0.7])

    async def test_public_timeout_stops_after_three_attempts(self) -> None:
        session = _Session([TimeoutError("simulated")])
        async with self._client(session) as client:
            with self.assertRaises(UpstreamError):
                await client.events()
        self.assertEqual(len(session.calls), 3)
        self.assertEqual(self.delays, [0.35, 0.7])

    async def test_public_429_and_404_are_not_retried(self) -> None:
        for status in (429, 404):
            with self.subTest(status=status):
                self.delays.clear()
                session = _Session([status])
                expected_exception = UpstreamError if status == 429 else NotFoundError
                async with self._client(session) as client:
                    with self.assertRaises(expected_exception):
                        await client.posts()
                self.assertEqual(len(session.calls), 1)
                self.assertEqual(self.delays, [])

    async def test_public_success_is_cached_for_repeated_queries(self) -> None:
        session = _Session([200], payload={"servers": []})
        async with self._client(session) as client:
            first = await client.servers()
            second = await client.servers()
            await client.close()
            with self.assertRaises(ConfigurationError):
                await client.servers()
        self.assertEqual(first, second)
        self.assertEqual(len(session.calls), 1, "缓存命中不应再次访问上游")

    async def test_signed_query_is_not_written_to_the_public_snapshot(self) -> None:
        with tempfile.TemporaryDirectory(prefix="anyroadmp-snapshot-") as tmp:
            session = _Session([200], payload={"items": []})
            async with self._client(session, base_dir=Path(tmp)) as client:
                await client.open_search_players("truck")
            path = Path(tmp) / "public_cache.json"
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["entries"], {})


class ClientSnapshotTests(unittest.IsolatedAsyncioTestCase):
    """公开快照跨实例恢复：复用真实文件读写，不建立任何网络连接。"""

    async def test_public_snapshot_survives_restart_while_fresh(self) -> None:
        with tempfile.TemporaryDirectory(prefix="anyroadmp-snapshot-") as tmp:
            now = [1_800_000_000.0]
            path = Path(tmp)
            settings = Settings()
            first_session = _Session([200], payload={"servers": [{"id": "asia-1"}]})
            first = AnyRoadMPClient(settings, session=first_session, base_dir=path, wall_clock=lambda: now[0])
            original = await first.servers()
            await first.close()
            self.assertTrue((path / "public_cache.json").is_file())

            now[0] += 4.0
            second_session = _Session([503], payload={"servers": []})
            second = AnyRoadMPClient(settings, session=second_session, base_dir=path, wall_clock=lambda: now[0])
            restored = await second.servers()
            await second.close()
            self.assertEqual(restored, original)
            self.assertEqual(second_session.calls, [], "重载后仍在新鲜期，不应回源")

    async def test_corrupt_or_expired_snapshot_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory(prefix="anyroadmp-snapshot-") as tmp:
            now = [1_800_000_000.0]
            path = Path(tmp)
            (path / "public_cache.json").write_text("{broken", encoding="utf-8")
            session = _Session([200], payload={"servers": [{"id": "fresh"}]})
            client = AnyRoadMPClient(Settings(), session=session, base_dir=path, wall_clock=lambda: now[0])
            self.assertEqual(await client.servers(), {"servers": [{"id": "fresh"}]})
            await client.close()
            self.assertEqual(len(session.calls), 1)

            # 把保存时间人为拨回很久以前，重启后不能拿早已过期的旧数据充数。
            saved = json.loads((path / "public_cache.json").read_text(encoding="utf-8"))
            saved["saved_at"] = now[0] - 3600
            (path / "public_cache.json").write_text(json.dumps(saved), encoding="utf-8")
            later_session = _Session([200], payload={"servers": [{"id": "new"}]})
            later = AnyRoadMPClient(Settings(), session=later_session, base_dir=path, wall_clock=lambda: now[0])
            self.assertEqual(await later.servers(), {"servers": [{"id": "new"}]})
            await later.close()
            self.assertEqual(len(later_session.calls), 1)

    async def test_disabled_retention_never_creates_a_snapshot(self) -> None:
        with tempfile.TemporaryDirectory(prefix="anyroadmp-snapshot-") as tmp:
            path = Path(tmp)
            session = _Session([200], payload={"servers": []})
            client = AnyRoadMPClient(
                Settings(cache_persistence_enabled=False),
                session=session,
                base_dir=path,
            )
            await client.servers()
            await client.close()
            self.assertFalse((path / "public_cache.json").exists())

    async def test_real_transport_uses_a_bounded_keepalive_connector(self) -> None:
        client = AnyRoadMPClient(Settings())
        created: list[dict[str, object]] = []

        class _ProbeSession:
            def __init__(self, **kwargs: object) -> None:
                created.append(kwargs)

        with patch("armp_bot.client.aiohttp.ClientSession", _ProbeSession):
            client._ensure_http()
        self.assertEqual(len(created), 1)
        connector = created[0]["connector"]
        self.assertIsInstance(connector, object)
        self.assertEqual(getattr(connector, "limit", None), 32)
        self.assertEqual(getattr(connector, "_keepalive_timeout", None), 75)
        await connector.close()


if __name__ == "__main__":
    unittest.main()
