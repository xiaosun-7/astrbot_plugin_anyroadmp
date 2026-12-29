"""对真实 AnyRoadMP 站点做只读冒烟，检查端到端结果。

用法：
    python scripts/smoke.py                 # 联网执行只读查询
    python scripts/smoke.py --offline       # 不联网，只检查解析与配置
    python scripts/smoke.py --account 8393  # 额外验证绑定 → 查询 → 解绑

脚本仅在系统临时目录保存本次测试的绑定，结束后删除；不读取或打印私钥。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from armp_bot import AnyRoadMPService, Settings, __version__, format_help, format_version  # noqa: E402

READ_ONLY_COMMANDS = (
    "版本",
    "帮助",
    "服务器",
    "路况",
    "时间",
    "任务",
    "活动",
    "公告",
    "主播",
    "机构",
    "排行 周 里程",
    "车队榜 周 里程",
    "救援榜 周",
)


def check_offline() -> bool:
    help_text = format_help()
    version_text = format_version()
    ok = (
        bool(__version__)
        and __version__ in version_text
        and __version__ not in help_text
        and "查询 [司机号]" in help_text
        and "/armp" not in help_text
    )
    print(f"[{'PASS' if ok else 'FAIL'}] offline: v{__version__}, help {len(help_text)} chars")
    return ok


async def check_online(account: int | None) -> bool:
    settings = Settings.from_mapping({})
    results: list[tuple[str, str, bool]] = []
    with tempfile.TemporaryDirectory(prefix="anyroadmp-smoke-") as tmp:
        service = AnyRoadMPService(settings, base_dir=Path(tmp))
        try:
            for command in READ_ONLY_COMMANDS:
                reply = await service.handle_text(command, "smoke:readonly")
                ok = bool(reply) and not reply.startswith("⚠️")
                results.append((command, reply, ok))

            if account is not None:
                key = "smoke:binding"
                bind = await service.handle_text(f"绑定 {account}", key)
                results.append((f"绑定 {account}", bind, not bind.startswith("⚠️") and str(account) in bind))

                who = await service.handle_text("我的绑定", key)
                results.append(("我的绑定", who, not who.startswith("⚠️") and str(account) in who))

                profile = await service.handle_text("查询", key)
                results.append(("查询（使用绑定）", profile, not profile.startswith("⚠️")))

                unbind = await service.handle_text("解绑", key)
                results.append(("解绑", unbind, not unbind.startswith("⚠️")))

                who_after = await service.handle_text("我的绑定", key)
                results.append(
                    (
                        "我的绑定（解绑后）",
                        who_after,
                        not who_after.startswith("⚠️") and "还没有绑定司机" in who_after,
                    )
                )
        finally:
            await service.close()

    passed = 0
    for command, reply, ok in results:
        passed += int(ok)
        preview = " / ".join(reply.replace("⚠️", "").splitlines()[:3])
        if len(preview) > 160:
            preview = preview[:157] + "..."
        print(f"[{'PASS' if ok else 'FAIL'}] {command}: {preview or '(empty)'}")
    print(f"\n{passed}/{len(results)} live checks passed (v{__version__})")
    return passed == len(results)


def main() -> int:
    parser = argparse.ArgumentParser(description="AnyRoadMP AstrBot 插件只读冒烟")
    parser.add_argument("--offline", action="store_true", help="不发起网络请求")
    parser.add_argument("--account", type=int, metavar="NUMBER", help="可选的公开司机号，用于验证本地绑定往返")
    args = parser.parse_args()
    if args.offline:
        return 0 if check_offline() else 1
    return 0 if asyncio.run(check_online(args.account)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
