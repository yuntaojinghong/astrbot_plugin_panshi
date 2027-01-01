"""Keep ordinary group chat on the normal response path. No shared tool mutation."""
from __future__ import annotations

import copy
import re

_SENT = "_send_message_to_user_current_session_plain_texts"
_GUARD = "panshi.reply_guard"
_RECEIPT = re.compile(
    r"^(?:我)?(?:已|已经)(?:成功)?(?:回复|发送|答复|回给|发给)"
    r"(?:了)?(?:给)?(?:这位|该)?(?:群友|用户|对方|他|她|你|消息|群里)?"
    r"(?:了|啦|完毕|成功)?[。！!，,.~～\s]*$"
)
_EXPLICIT_SEND = re.compile(
    r"私聊|私信|转发|发给|发到|转告|通知|提醒|传话|发送|发张|发个|发一|给.{0,16}发|"
    r"图片|语音|视频|文件|表情包|绘图|画一|发图|发条|发消息|send\b|forward\b", re.I)


def prepare(event, req):
    """普通聊天无需模型再调用发信工具，转发/媒体等明确需求保留工具。"""
    if not getattr(event, "get_sender_id", lambda: "")() or req is None:
        return
    text = (getattr(event, "message_str", "") or "").strip()
    if not text or text.startswith(("/", "／")):
        return
    event.set_extra(_GUARD, True)
    prompt = str(getattr(req, "system_prompt", "") or "")
    if "[磐石·群聊回复]" not in prompt:
        req.system_prompt = (prompt + "\n[磐石·群聊回复] 当前群的日常对话直接给出一次自然回复。"
                             "不调用发送工具重复回复，也不向群里输出已回复、已发送等内部回执。").strip()
    pool = getattr(req, "func_tool", None)
    tools = getattr(pool, "tools", None)
    if not isinstance(tools, list) or _EXPLICIT_SEND.search(text):
        return
    kept = [t for t in tools if getattr(t, "name", "") != "send_message_to_user"]
    if len(kept) != len(tools):
        isolated = copy.copy(pool)
        isolated.tools = kept
        req.func_tool = isolated


def suppress_receipt(event):
    """只拦截本轮已投递后的纯回执或重复文本，保留图片、失败提示与新内容。"""
    if not event.get_extra(_GUARD):
        return False
    result = event.get_result()
    if not result or not result.is_llm_result() or not result.chain:
        return False
    if any(type(c).__name__ not in ("Plain","At","Reply") for c in result.chain):
        return False
    sent = event.get_extra(_SENT)
    if not isinstance(sent, list) or not any(isinstance(t,str) and t.strip() for t in sent):
        return False
    text = result.get_plain_text().strip()
    if not text:
        return False
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    unique = [s for s in lines if not _RECEIPT.fullmatch(s)]
    originals = {t.strip() for t in sent if isinstance(t,str)}
    if text not in originals and unique and "\n".join(unique) not in originals:
        return False
    result.chain = []
    return True
