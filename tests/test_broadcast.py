"""固定时钟、模拟 HTTP 和群发送，禁止接触真实群。"""
import asyncio
import os
import runpy
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

root = Path(__file__).resolve().parents[1]
os.chdir(root)
runpy.run_path(str(root / "_selftest.py"))
from astrbot_plugin_panshi.config import PluginConfig
from astrbot_plugin_panshi.core.broadcast import Broadcast, now_bj, parse_warning, recent
from astrbot_plugin_panshi.core.festivals import countdown
from astrbot_plugin_panshi.main import PanshiPlugin
from astrbot_plugin_panshi.pages_service import field_overridable


class BroadcastTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = PluginConfig({"basic":{"enable_groups":[]}, "broadcast":{}})
        self.calls = AsyncMock(return_value=True)
        self.now = now_bj().replace(microsecond=0)
        self.b = Broadcast(self.cfg,tmp.name,AsyncMock(return_value=["10"]),self.calls)
        self.addAsyncCleanup(self.b.stop)
        self.packet = dict(EventID="simulated-01",ReportTime=self.now.strftime("%Y-%m-%d %H:%M:%S"),
                           OriginTime=(self.now-timedelta(seconds=3)).strftime("%Y-%m-%d %H:%M:%S"),
                           ReportNum=1, HypoCenter="四川示例县",Magnitude=4.7)

    async def test_dates(self):
        self.assertIn("还有 36 天",countdown(date(2027,1,1),query="春节"))
        self.assertIn("就是今天",countdown(date(2027,2,5),query="除夕"))
        self.assertIn("2027-06-09",countdown(date(2027,2,6),query="端午"))
        self.assertIn("2028-02-29",countdown(date(2026,12,31),["02-29 闰日"],"闰日"))
        self.assertIn("还有 1 天",countdown(date(2027,12,31),["01-01 纪念日"],"纪念"))
        self.assertIn("2029-02-13",countdown(date(2029,1,1),query="春节"))

    async def test_schema(self):
        self.assertTrue(field_overridable("broadcast","eew_regions"))
        for entry in ({"eew_min":float("nan")},{"eew_min":11},{"daily_time":"24:00"},
                      {"custom_dates":["02-30 不存在"]}):
            with self.assertRaises(ValueError):
                self.cfg.validate_payload({"broadcast":entry})
        cleaned = self.cfg.validate_payload({"broadcast":{"eew_min":4.5,"eew_regions":["四川","四川"]}})
        self.assertEqual(cleaned["broadcast"],dict(eew_min=4.5,eew_regions=["四川"]))

    async def test_stale_or_fake(self):
        self.assertIsNotNone(parse_warning(self.packet,self.now))
        for extra in ({"IsTest":True},{"HypoCenter":"演练"},{"ReportTime":"bad"},{"EventID":""},
                      {"Magnitude":float("nan")},{"type":"heartbeat"},{"IsCancel":True}):
            self.assertIsNone(parse_warning({**self.packet,**extra},self.now))
        self.assertIsNone(parse_warning(self.packet,self.now+timedelta(seconds=46)))
        self.assertIsNone(parse_warning(self.packet,self.now-timedelta(minutes=1)))

    async def test_per_group_and_replay(self):
        self.b.allowed={"10","11","12","13"}
        variants={"10":{"eew_regions":["四川"]},"11":{"eew_regions":["云南"]},
                  "12":{"eew_regions":["全国"],"eew_min":5},"13":{"eew_regions":[]}}
        self.cfg.bind_storage(SimpleNamespace(get_group_override=lambda gid:{
            "broadcast":{"eew_enabled":True,**variants[gid]}}))
        await asyncio.gather(*(self.b.warning(self.packet) for _ in range(3)))
        self.calls.assert_awaited_once()
        self.assertEqual(self.calls.await_args.args[0],"10")
        self.assertIn("Wolfx",self.calls.await_args.args[1])
        again = Broadcast(self.cfg,self.b.path.parent,None,self.calls)
        again.allowed={"10"}
        await again.warning(dict(self.packet,ReportNum=2))
        self.calls.assert_awaited_once()

    async def test_daily_once(self):
        await self.b.daily("10",self.now)
        self.calls.assert_not_awaited()
        self.cfg.raw["broadcast"].update(festival_enabled=True,weather_enabled=True,weather_city="成都",
                                        daily_time=self.now.strftime("%H:%M"))
        self.b.weather=AsyncMock(return_value="示例天气")
        await self.b.daily("10",self.now)
        await self.b.daily("10",self.now)
        self.calls.assert_awaited_once()
        self.assertIn("示例天气",self.calls.await_args.args[1])
        self.assertIn("节日",self.calls.await_args.args[1])

    async def test_weather(self):
        geo={"results":[{"name":"成都","country_code":"CN","latitude":30,"longitude":104}]}
        weather=dict(current=dict(time=self.now.strftime("%Y-%m-%dT%H:%M"),temperature_2m=15,
                         wind_speed_10m=10,weather_code=61),
                     daily=dict(time=["2027-01-01"],temperature_2m_min=[6],temperature_2m_max=[17],
                                precipitation_probability_max=[77],weather_code=[61]))
        self.b.fetch=AsyncMock(side_effect=[geo,weather])
        result=await self.b.query("10","weather","成都市")
        self.assertIn("成都",result)
        self.assertIn("小雨",result)
        self.assertIn("77%",result)
        self.assertIn("Open-Meteo",result)
        self.assertIn("请输入",await self.b.query("11","weather","https://invalid"))
        self.assertEqual(self.b.fetch.await_count,2)

    async def test_recent(self):
        result=recent({"No1":dict(location="四川",magnitude=3.1,time="2027-01-01 00:02:01")},"四川")
        self.assertIn("非预警",result)
        self.assertIn("M3.1",result)

    async def test_real_commands(self):
        p=PanshiPlugin(SimpleNamespace(),{})
        p.broadcast.query=AsyncMock(return_value="ok")
        e=SimpleNamespace(get_group_id=lambda:"111")
        for handler in (p.cmd_festival,p.cmd_weather,p.cmd_earthquake,p.cmd_eew):
            self.assertEqual([s async for s in handler(SimpleNamespace(
                get_group_id=e.get_group_id,plain_result=str))],["ok"])
        self.assertFalse(hasattr(p,"sanguanwu"))

    async def test_disabled_and_shutdown(self):
        self.b.client=lambda: self.fail("disabled subscriptions must not connect")
        self.b.start()
        await asyncio.sleep(.02)
        self.assertFalse(self.b.stream)
        await self.b.stop()
        self.assertFalse(self.b.jobs)
        self.calls.assert_not_awaited()


if __name__=="__main__":
    unittest.main()
