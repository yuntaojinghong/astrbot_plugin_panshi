"""磐石。模拟 OneBot 成功响应和群列表，不连接平台。"""
import asyncio
import os
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

root = Path(__file__).resolve().parents[1]
os.chdir(root)
runpy.run_path(str(root / "_selftest.py"))
from astrbot_plugin_panshi.config.plugin_config import PluginConfig
from astrbot_plugin_panshi.data import GroupInfoCache
from astrbot_plugin_panshi.pages_service import PageService


class Accounts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = {"11": [1, 2, 2, None], "22": [2, 3]}
        self.calls = []
        self.client = SimpleNamespace(_wsr_api_clients=self.rows, call_action=self.action)
        pm = SimpleNamespace(get_insts=lambda: [SimpleNamespace(bot=self.client)])
        self.cache = GroupInfoCache(SimpleNamespace(platform_manager=pm))
        self.cfg = PluginConfig({"basic": {"enable_groups": []}})
        overrides = {"2": {"follow_default": False}, "3": {"follow_default": True}}
        db = SimpleNamespace(_data={}, get_group_override=lambda g: overrides.get(g, {}))
        self.service = PageService(self.cfg, db, self.cache)

    async def action(self, method, self_id, **kw):
        if method == "get_group_list":
            self.calls.append(self_id)
            await asyncio.sleep(0)
            if self.rows[self_id] is None:
                return {"status": "failed", "data": []}
            return {"data": [{"group_id": g} for g in self.rows[self_id]]}
        assert str(kw["user_id"]) == self_id
        return {"role": "admin" if self_id == "22" else "member"}

    async def test_real_group_message_reaches_guard(self):
        from astrbot_plugin_panshi.main import PanshiPlugin
        inst = PanshiPlugin(SimpleNamespace(), {})
        inst.ctx.record = Mock()
        inst.db.record_message = Mock()
        inst.guard.inspect = AsyncMock(return_value="正常走防护")
        event = SimpleNamespace(
            message_obj=SimpleNamespace(raw_message={
                "post_type": "message", "message_type": "group", "group_id": 3,
                "message_id": 42, "user_id": 777, "raw_message": "你好",
            }),
            get_group_id=lambda: "3", get_sender_id=lambda: "777",
            message_str="你好", plain_result=str,
        )
        replies = [msg async for msg in inst.on_group_message(event)]
        self.assertEqual(replies, ["正常走防护"])
        inst.ctx.record.assert_called_once()
        inst.db.record_message.assert_called_once_with("3", "777")
        inst.guard.inspect.assert_awaited_once()

    async def test_fallback_group_and_events(self):
        from astrbot_plugin_panshi.main import PanshiPlugin
        from astrbot_plugin_panshi.utils.helpers import get_group_id
        raw = {"message_type": "group", "group_id": 123}
        event = SimpleNamespace(get_group_id=lambda: "", message_obj=SimpleNamespace(raw_message=raw))
        self.assertEqual(get_group_id(event), "123")
        raw["message_type"] = "private"
        self.assertIsNone(get_group_id(event))
        raw.update(post_type="notice", notice_type="group_decrease", user_id=11, self_id=11)
        inst = PanshiPlugin(SimpleNamespace(), {"basic": {"enable_groups": ["999"]}})
        inst.group_cache.evict = Mock()
        self.assertEqual([x async for x in inst.on_group_message(event)], [])
        inst.group_cache.evict.assert_called_once_with("123", "11")

    async def test_verify_role_on_manual_refresh(self):
        async def action(method, self_id, **kw):
            if method == "get_group_member_list":
                return {"data": [{"user_id": "999", "role": "owner"},
                                 {"user_id": self_id, "role": "admin"}]}
            return await self.action(method, self_id, **kw)

        self.client.call_action = action
        self.assertEqual((await self.cache.refresh())[0]["bot_role"], "member")
        self.cache.invalidate(roles=True)
        row = (await self.cache.refresh())[0]
        self.assertEqual(row["bot_role"], "admin")
        self.assertNotIn("999", str(row))

    async def test_same_snapshot(self):
        rows, other = await asyncio.gather(self.service.list_groups(), self.service.list_groups())
        self.assertEqual(rows, other)
        self.assertEqual(sorted(self.calls), ["11", "22"])
        self.assertEqual([g["group_id"] for g in rows], ["1", "2", "3"])
        self.assertEqual(self.service.overview()["tracked_groups"], 3)
        self.assertEqual(self.service.overview()["default_groups"], 2)
        self.assertEqual(rows[1]["bot_role"], "admin")
        self.assertEqual(self.cache.clients_for_group("2")[0][0], "22")
        self.assertEqual(len(rows[1]["accounts"]), 2)
        self.assertTrue(self.cache.evict("2", "22"))
        self.assertEqual(self.cache.snapshot()[1]["bot_role"], "member")

    async def test_failure_is_not_empty(self):
        await self.cache.refresh()
        self.rows["22"] = None
        await self.cache.refresh()
        self.assertTrue(self.cache.last_error)
        self.assertEqual(self.cache.clients_for_group("3"), [])
        self.assertEqual(self.service.overview()["tracked_groups"], 2)
        self.rows["22"] = []
        self.rows["11"] = []
        self.assertEqual(await self.cache.refresh(), [])
        self.assertFalse(self.cache.last_error)

    def test_save_failure(self):
        class Host(dict):
            def save_config(self):
                raise OSError("read only")

        host = Host(basic={"enable_groups": ["1"]})
        cfg = PluginConfig(host)
        with self.assertRaisesRegex(ValueError, "保存失败"):
            cfg.apply_payload({"basic": {"enable_groups": ["2"]}})
        self.assertEqual(cfg.enable_groups, ["1"])

    async def test_allow_list(self):
        self.service.cfg = PluginConfig({"basic": {"enable_groups": " 2，3 "}})
        await self.cache.refresh()
        self.assertEqual(self.service.overview()["tracked_groups"], 2)
        self.assertEqual(self.service.overview()["default_groups"], 1)

    async def test_evict_while_loading(self):
        await self.cache.refresh()
        task = asyncio.create_task(self.cache.refresh())
        await asyncio.sleep(0)
        self.cache.evict("1", "11")
        self.assertNotIn("1", [r["group_id"] for r in await task])


if __name__ == "__main__":
    unittest.main()
