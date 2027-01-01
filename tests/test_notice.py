"""全链路公告回归。所有协议调用和模型都使用替身。"""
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
from astrbot_plugin_panshi.main import PanshiPlugin
from astrbot_plugin_panshi.core.notice_policy import notice_intent


class Notice(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = p = PanshiPlugin(SimpleNamespace(), {})
        p.ctx.record = p.db.record_message = Mock()
        p.guard.inspect = p.welcome.check_verify_reply = AsyncMock(return_value=None)
        p._check = AsyncMock(return_value=True)
        p._addressed_to_bot = lambda e: True
        self.calls = p.normal.call_api = AsyncMock(return_value=(True, {
            "data": [{"message": {"text": {"text": "周五八点 &amp; 带笔"}}}]}))
        self.drafts = p.executor.drafts

    def event(self, text, bot="11", group="22", user="33"):
        return SimpleNamespace(
            message_obj=SimpleNamespace(raw_message=dict(post_type="message", message_id=456,
                group_id=group, user_id=user, message_type="group", raw_message=text)),
            get_self_id=lambda: bot, get_group_id=lambda: group, get_sender_id=lambda: user,
            message_str=text, plain_result=str, stop_event=Mock(), set_extra=Mock())

    async def run_message(self, e):
        return [s async for s in self.plugin.on_group_message(e)]

    async def test_screenshot(self):
        e = self.event("@deepseek-v4.1-flash 你看得见群公告吗？")
        result, = await self.run_message(e)
        self.assertIn("周五八点 & 带笔", result)
        self.assertEqual(self.calls.await_args.args[1], "_get_group_notice")
        e.stop_event.assert_called_once()
        for text in ("你觉得群公告应该加什么", "不要发群公告：集合", "群公告吗？",
                     "他说发布公告集合", "公告撤回十条", "发公告吗", "发公告 ？", "发布公告 能不能"):
            e = self.event(text)
            self.assertNotEqual((self.plugin.local_intent.parse(e) or {}).get("action"), "notice")
            self.assertIn("未发布", await self.plugin.executor.execute(e, {"action":"notice","content":"集合"}))
            self.assertIn("未发布", [s async for s in self.plugin.llm_notice(e, "集合")][0])
        self.assertFalse(self.drafts.pending)
        self.calls.assert_awaited_once()

    async def test_bound_and_one_shot(self):
        e = self.event("请帮我发布群公告：周五八点开会")
        self.assertEqual(notice_intent(e.message_str)["content"], "周五八点开会")
        self.assertIn("尚未发布", (await self.run_message(e))[0])
        code = "确认发布 " + next(iter(self.drafts.pending.values()))[1]
        for key in ("bot","group","user"):
            await self.run_message(self.event(code, **{key:"99"}))
        await self.run_message(self.event(code+"1"))
        self.calls.assert_not_awaited()
        await asyncio.gather(*(self.run_message(self.event(code)) for _ in range(2)))
        self.calls.assert_awaited_once()
        self.assertEqual(self.calls.await_args.kwargs["content"], "周五八点开会")

    async def test_cancel_expiry_and_role_loss(self):
        for mode in ("取消", "过期", "权限"):
            p = self.plugin
            p._check.return_value = True
            e = self.event("/公告 周五 开会")
            r, = [s async for s in p.cmd_notice(e, "周五")]
            self.assertIn("周五 开会", r)
            code = "确认发布 " + next(iter(self.drafts.pending.values()))[1]
            if mode == "取消":
                await self.run_message(self.event("取消"))
            if mode == "过期":
                for k, v in self.drafts.pending.items():
                    self.drafts.pending[k] = (0, *v[1:])
            p._check.return_value = mode != "权限"
            await self.run_message(self.event(code))
            self.assertFalse(self.drafts.pending)
        self.calls.assert_not_awaited()

    async def test_no_retry_on_uncertain_result(self):
        self.calls.return_value = False, "network timeout"
        reply = await self.plugin.normal._publish_confirmed(self.event("确认"), "明天开会")
        self.assertNotIn("已发布", reply)
        self.calls.assert_awaited_once()

    async def test_model_needs_quote(self):
        p = self.plugin
        model = AsyncMock()
        p.intent.should_trigger = Mock(return_value=True)
        p.intent._get_provider = AsyncMock(return_value=model)
        out = model.text_chat.return_value
        out.completion_text = '{"answer":"周五开会","quote":"周五八点"}'
        result, = await self.run_message(self.event("请总结群公告"))
        self.assertIn("周五开会", result)
        out.completion_text = '{"answer":"周四开会","quote":"周四八点"}'
        result, = await self.run_message(self.event("请总结群公告"))
        self.assertNotIn("周四", result)
        self.assertIn("周五八点", result)

if __name__ == "__main__":
    unittest.main()
