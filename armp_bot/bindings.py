"""司机号绑定。按平台账号 + 发送者隔离，存为插件私有数据目录中的小型 JSON。"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import BindingError

SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class Binding:
    number: int
    driver_id: int
    name: str = ""
    bound_at: float = 0.0


class BindingStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = asyncio.Lock()
        self._links: dict[str, dict[str, Any]] | None = None

    async def get(self, binding_key: str) -> Binding | None:
        async with self._lock:
            links = self._load()
            raw = links.get(binding_key)
            return self._parse(raw) if raw is not None else None

    async def recent(self, limit: int = 5) -> list[Binding]:
        """按最近绑定时间返回去重后的司机，用于启动预热；不暴露其他用户标识。"""

        if limit <= 0:
            return []
        async with self._lock:
            links = self._load()
            bindings = [item for raw in links.values() if (item := self._parse(raw)) is not None]
        bindings.sort(key=lambda item: item.bound_at, reverse=True)
        result: list[Binding] = []
        seen: set[int] = set()
        for item in bindings:
            if item.driver_id in seen:
                continue
            seen.add(item.driver_id)
            result.append(item)
            if len(result) >= limit:
                break
        return result

    async def bind(
        self,
        binding_key: str,
        *,
        number: int,
        driver_id: int,
        name: str,
        bound_at: float | None = None,
    ) -> Binding:
        if not binding_key:
            raise BindingError("当前用户标识为空，暂时不能保存绑定。")
        async with self._lock:
            links = self._load()
            entry = Binding(
                number=int(number),
                driver_id=int(driver_id),
                name=str(name),
                bound_at=float(bound_at if bound_at is not None else time.time()),
            )
            links[binding_key] = {
                "number": entry.number,
                "driver_id": entry.driver_id,
                "name": entry.name,
                "bound_at": entry.bound_at,
            }
            self._save(links)
            return entry

    async def unbind(self, binding_key: str) -> bool:
        async with self._lock:
            links = self._load()
            existed = links.pop(binding_key, None) is not None
            if existed:
                self._save(links)
            return existed

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._links is not None:
            return self._links
        if not self._path.exists():
            self._links = {}
            return self._links
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BindingError("绑定数据文件读取失败；为避免覆盖旧数据，本次没有改动绑定。") from exc
        if not isinstance(raw, dict) or raw.get("version") != SCHEMA_VERSION:
            raise BindingError("绑定数据格式不受支持；为避免覆盖旧数据，本次没有改动绑定。")
        links = raw.get("links", {})
        if not isinstance(links, dict):
            raise BindingError("绑定数据文件内容异常；为避免覆盖旧数据，本次没有改动绑定。")
        self._links = links
        return links

    @staticmethod
    def _parse(raw: Any) -> Binding | None:
        if not isinstance(raw, dict):
            return None
        try:
            return Binding(
                number=int(raw["number"]),
                driver_id=int(raw["driver_id"]),
                name=str(raw.get("name", "")),
                bound_at=float(raw.get("bound_at", 0.0)),
            )
        except (KeyError, TypeError, ValueError):
            return None

    def _save(self, links: dict[str, dict[str, Any]]) -> None:
        payload = json.dumps({"version": SCHEMA_VERSION, "links": links}, ensure_ascii=False, indent=2)
        tmp_name: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._path.parent,
                prefix=self._path.name + ".",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_name = handle.name
                handle.write(payload)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
            tmp_name = None
        except OSError as exc:
            raise BindingError("保存绑定失败，请检查 AstrBot 数据目录写入权限。") from exc
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
