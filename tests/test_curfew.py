"""磐石。模拟 OneBot 成功响应和群列表，不连接平台。"""
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

root = Path(__file__).resolve().parents[1]
os.chdir(root)
runpy.run_path(str(root / "_selftest.py"))
from astrbot_plugin_panshi.config.plugin_config import PluginConfig
from astrbot_plugin_panshi.core.automate import AutomateHandle
from astrbot_plugin_panshi.core.base_handle import BaseHandle
from astrbot_plugin_panshi.core.ecosystem import read_signals


class MemoryDB:
    def __init__(self, path):
        self.data_dir = path
        self.banned = []
        self.overrides = {}

    def get_curfew_banned(self):
        return self.banned.copy()

    def set_curfew_banned(self, groups):
        self.banned = list(groups)

    def get_group_override(self, gid):
        return self.overrides.get(gid, {})


class CurfewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = MemoryDB(folder.name)
        self.cfg = PluginConfig({"automate": {
            "curfew_enable": True, "curfew_start": "23:00", "curfew_end": "07:00",
        }})
        self.cfg.bind_storage(self.db)
        self.a = AutomateHandle(self.cfg, self.db)
        self.a.start_curfew = AsyncMock()  # 由测试驱动每次时钟跳动
        self.send = AsyncMock(return_value=True)
        self.a.bind_sender(self.send, ["1", "2"])

    async def at(self, hhmm):
        with patch("astrbot_plugin_panshi.core.automate.time.strftime", return_value=hhmm):
            await self.a.apply_now()

    async def test_01_short_group_list(self):
        await self.at("23:30")
        self.send.assert_any_await("1", True)
        self.a.bind_sender(self.send, ["2"])
        await self.at("23:31")
        self.a.bind_sender(self.send, ["1", "2"])
        await self.at("07:30")
        self.send.assert_any_await("1", False)

    async def test_06_per_group_hours(self):
        self.db.overrides["1"] = {"automate": {
            "curfew_enable": True, "curfew_start": "01:00", "curfew_end": "06:00",
        }}
        await self.at("23:30")
        self.send.assert_any_await("2", True)
        self.assertNotIn(("1", True), [c.args for c in self.send.await_args_list])

    async def test_retry_after_disable(self):
        await self.at("23:30")
        self.cfg.raw["automate"]["curfew_enable"] = False
        self.send.return_value = False
        await self.at("23:40")
        self.assertTrue(self.a._needs_polling())
        self.assertTrue(all(row["pending_lift"] for row in self.a.curfew_status()))
        self.send.return_value = True
        await self.at("23:41")
        self.assertFalse(self.a.has_pending_lift())

    async def test_10_unmute_is_not_punishment(self):
        h = BaseHandle(self.cfg, self.db)
        event = SimpleNamespace(bot=SimpleNamespace(
            set_group_ban=AsyncMock(return_value={"retcode": 0}),
            set_group_whole_ban=AsyncMock(return_value={"retcode": 0}),
        ))
        ok, _ = await h.call_api(event, "set_group_ban", group_id=1, user_id=99, duration=0)
        self.assertTrue(ok)
        ok, _ = await h.call_api(event, "set_group_whole_ban", group_id=2, enable=False)
        self.assertTrue(ok)
        self.assertFalse(read_signals(self.db.data_dir).get("quiet_groups"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
