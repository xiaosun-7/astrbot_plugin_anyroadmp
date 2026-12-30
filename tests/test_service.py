"""业务层集成测试：使用内存假客户端，不访问网络或真实账号。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from armp_bot import AnyRoadMPService, Settings, __version__
from armp_bot.errors import NotFoundError


class FakeClient:
    """只实现绑定流程所需的最小接口；记录调用，便于做隔离断言。"""

    def __init__(self, accounts: dict[int, dict] | None = None) -> None:
        self.accounts = accounts or {}
        self.calls: list[tuple[str, object]] = []
        self.closed = False

    async def account_by_number(self, number: int) -> dict:
        self.calls.append(("account_by_number", number))
        if number in self.accounts:
            return self.accounts[number]
        raise NotFoundError("没有找到这名司机，请核对司机号。")

    async def close(self) -> None:
        self.closed = True


class ServiceBindingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="anyroadmp-test-")
        self.addCleanup(self._tmp.cleanup)
        self.base_dir = Path(self._tmp.name)
        self.client = FakeClient(
            {
                8393: {"id": 42, "name": "山城司机"},
                1024: {"account": {"id": 77, "nickname": "夜班车队"}},
            }
        )
        self.service = AnyRoadMPService(Settings.from_mapping({}), client=self.client, base_dir=self.base_dir)

    async def test_bind_uses_verified_account_and_persists_to_disk(self) -> None:
        message = await self.service.handle_text("绑定 8393", "bot-a:user-1")
        self.assertIn("8393", message)
        self.assertIn("山城司机", message)
        self.assertEqual(self.client.calls, [("account_by_number", 8393)])
        self.assertTrue((self.base_dir / "bindings.json").is_file())

        reopened = AnyRoadMPService(Settings.from_mapping({}), client=self.client, base_dir=self.base_dir)
        whoami = await reopened.handle_text("我的绑定", "bot-a:user-1")
        self.assertIn("山城司机", whoami)
        self.assertIn("8393", whoami)

    async def test_binding_is_isolated_between_people_and_bot_accounts(self) -> None:
        await self.service.handle_text("绑定 8393", "bot-a:user-1")
        stranger = await self.service.handle_text("我的绑定", "bot-a:user-2")
        other_bot = await self.service.handle_text("查询", "bot-b:user-1")
        self.assertIn("还没有绑定司机", stranger)
        self.assertTrue(other_bot.startswith("⚠️"))
        self.assertIn("还没有指定司机", other_bot)
        owner = await self.service.handle_text("我的绑定", "bot-a:user-1")
        self.assertIn("山城司机", owner)

    async def test_compact_commands_have_the_same_business_effect_as_spaced_forms(self) -> None:
        bound = await self.service.handle_text("绑定8393", "bot-a:user-1")
        self.assertIn("绑定成功", bound)
        self.assertIn("8393", bound)
        self.assertIn("山城司机", bound)
        whoami = await self.service.handle_text("我的绑定", "bot-a:user-1")
        self.assertIn("8393", whoami)
        self.assertEqual(self.client.calls, [("account_by_number", 8393)])

        # 同一个业务入口、同一个绑定键，不依赖消息里存在空格。
        compact_error = await self.service.handle_text("绑定abc", "bot-a:user-1")
        self.assertEqual(compact_error, "")
        self.assertEqual(self.client.calls, [("account_by_number", 8393)])

        unbound = await self.service.handle_text("解绑", "bot-a:user-1")
        self.assertIn("已解除你的司机绑定", unbound)
        after_unbind = await self.service.handle_text("我的绑定", "bot-a:user-1")
        self.assertIn("还没有绑定司机", after_unbind)

    async def test_rebinding_updates_only_the_caller_and_unbind_is_idempotent(self) -> None:
        await self.service.handle_text("绑定 8393", "bot-a:user-1")
        await self.service.handle_text("绑定 1024", "bot-a:user-1")
        updated = await self.service.handle_text("我的绑定", "bot-a:user-1")
        self.assertIn("夜班车队", updated)
        self.assertNotIn("山城司机", updated)

        first = await self.service.handle_text("解绑", "bot-a:user-1")
        second = await self.service.handle_text("解绑", "bot-a:user-1")
        self.assertIn("已解除你的司机绑定", first)
        self.assertIn("你还没有绑定司机", second)

    async def test_validation_errors_are_friendly_and_do_not_hit_network(self) -> None:
        for text in ("绑定", "绑定 abc", "绑定 0", "绑定 8393 1024"):
            with self.subTest(text=text):
                reply = await self.service.handle_text(text, "bot-a:user-1")
                self.assertTrue(reply.startswith("⚠️"))
        reply = await self.service.handle_text("绑定 9999", "bot-a:user-1")
        self.assertIn("没有找到这名司机", reply)
        self.assertEqual(self.client.calls, [("account_by_number", 9999)])

    async def test_incomplete_account_is_not_written_to_bindings(self) -> None:
        client = FakeClient({1: {"name": "资料不完整"}})
        service = AnyRoadMPService(Settings.from_mapping({}), client=client, base_dir=self.base_dir)
        reply = await service.handle_text("绑定 1", "bot-a:user-1")
        self.assertIn("缺少账号标识", reply)
        self.assertFalse((self.base_dir / "bindings.json").exists())

    async def test_ordinary_chat_and_static_commands_do_not_touch_accounts(self) -> None:
        self.assertEqual(await self.service.handle_text("今天天气不错", "bot-a:user-1"), "")
        help_text = await self.service.handle_text("帮助", "bot-a:user-1")
        version = await self.service.handle_text("版本", "bot-a:user-1")
        self.assertIn("AnyRoadMP", help_text)
        self.assertIn(__version__, version)
        self.assertIn("非官方", version)
        self.assertEqual(self.client.calls, [])

    async def test_close_propagates_to_the_owned_client(self) -> None:
        self.assertFalse(self.client.closed)
        await self.service.close()
        self.assertTrue(self.client.closed)


if __name__ == "__main__":
    unittest.main()
