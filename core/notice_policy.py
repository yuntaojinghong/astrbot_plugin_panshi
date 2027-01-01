"""公告读取、草稿和确认的边界。原消息是唯一的发布正文来源。"""
import re
import secrets
import time

_PUBLISH = re.compile(
    r"^(?:请(?:你)?|麻烦(?:你)?|帮我|给我|帮忙|一下|机器人[，, ]*)*"
    r"(?:[／/]?(?:发布|发送|发|贴)(?:一?条|一?个|一下)?群?公告|[／/]公告)"
    r"[\s:：，,]*(.*)$", re.S)
_DOUBT = re.compile(r"[?？]|(?:吗|么|嘛|呢|行不行|可不可以|好不好|怎么样|可以不)[。！!~ ]*$|"
                    r"^(?:能不能|是什么|怎么|给谁|如何|为什么|有没有|要不要|是否|什么|好不好)")
_READ = re.compile(r"(?:看得见|看到|看见|查阅|看得到|读取|读到|读一下|查看|查询|看看|看下|"
                   r"有什么|写[的了]|说[的了]|几点|什么时间|哪里|哪天|何时|要求|什么时候|是什么|在哪|有没有|内容|总结|概括|解读|念一下|读一读)")
_CAUTION = re.compile(r"[?？]|^(?:如果|假如|要是|万一|有人说|听说|据说|我想知道|比如|举例|测试)|"
                      r"能不能|会不会|可不可以|要不要|别再|不要|不用|千万别|为何|怎么|为什么|"
                      r"是不是|是否|你觉得|会怎样|好不好|(?:吗|么|呢)[。！!~ ]*$")


def clean(text):
    return re.sub(r"^(?:@\S+\s+)+", "", (text or "").strip()).strip()


def uncertain(text):
    return bool(_CAUTION.search(clean(text)))


def notice_intent(text, command=False):
    text = clean(text)
    if "公告" not in text:
        return None
    if command and text.startswith("公告 "):
        text = "/" + text
    match = _PUBLISH.fullmatch(text)
    if match:
        body = match[1].strip()
        if (2 <= len(body) <= 1500 and not _DOUBT.search(body)
                and len(re.findall(r"\w", body)) >= 2
                and not re.search(r"\[CQ:|[\x00-\x08\x0b-\x1f\u202a-\u202e\u2066-\u2069]", body, re.I)):
            return {"action": "notice", "content": body}
    if _READ.search(text) and not re.search(r"不要|别看|别读|不用|禁止|不许", text):
        return {"action": "read_notice"}
    return {"action": "none"}


def key(event):
    def value(method):
        return str(getattr(event, method, lambda: "")() or "")
    return value("get_platform_id"), value("get_self_id"), value("get_group_id"), value("get_sender_id")


class NoticeDrafts:
    def __init__(self):
        self.pending = {}

    def preview(self, event, content, *, command=False):
        parsed = notice_intent(event.message_str, command) or {}
        if parsed.get("action") != "notice" or parsed.get("content") != content:
            return "未发布。请直接发送「/公告 正文」生成预览，查看请用「/查看公告」。"
        who = key(event)
        if not all(who[1:]):
            return "无法核实账号、群或发送者，未生成草稿。"
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        if len(self.pending) >= 256:
            return "草稿过多，请稍后再试。"
        existing = self.pending.get(who)
        if not existing or existing[2] != content:
            self.pending[who] = (now + 60, str(100000 + secrets.randbelow(900000)), content)
        _, code, body = self.pending[who]
        return f"公告预览 · 尚未发布\n——\n{body}\n——\n请本人在 60 秒内发送「确认发布 {code}」，或发送「取消」。"

    async def respond(self, event, check, publish):
        who = key(event)
        draft = self.pending.get(who)
        text = clean(event.message_str)
        if not draft or not (text in ("取消", "取消发布") or text.startswith("确认发布")):
            return None
        expires, code, body = draft
        if text in ("取消", "取消发布"):
            self.pending.pop(who)
            return "已取消公告草稿。"
        if time.monotonic() >= expires:
            self.pending.pop(who)
            return "公告草稿已过期，未发布。"
        if text != "确认发布 " + code:
            return "确认码不匹配，未发布。"
        # 在第一次 await 前取走，重复消息和并发确认都不能重发。
        self.pending.pop(who)
        if not await check(event) or time.monotonic() >= expires:
            return "权限或有效期校验未通过，未发布。"
        return await publish(event, body)
