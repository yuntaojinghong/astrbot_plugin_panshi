"""意图执行器：把 IntentParser 的结构化结果落到实际群管操作。

负责：
- target 解析（reply / at / QQ号 / 名字模糊匹配 / recent_offender）
- 高风险操作的确认机制
- 调用 NormalHandle / WarningHandle 执行
"""

from __future__ import annotations

import re

from astrbot.api import logger

from .notice_policy import NoticeDrafts, uncertain
from ..utils import get_ats, parse_duration


def _safe_gid(event):
    """从事件安全取群号；取不到返回 None（调用方会退化为全局配置）。"""
    try:
        return event.get_group_id()
    except Exception:
        return None


def _as_bool(value, default: bool = False) -> bool:
    """把模型给的「布尔」值稳妥地转成 bool。

    ``bool("false")`` 是 ``True``——直接把字符串塞进 bool() 会让
    「关闭全体禁言」执行成「开启」，因此这里显式识别常见假值写法。
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("false", "0", "no", "off", "否", "不", "关", "关闭", "取消"):
        return False
    if text in ("true", "1", "yes", "on", "是", "开", "开启"):
        return True
    return default


def _as_int(value, default: int) -> int:
    """把模型给的数量值稳妥转成 int（「3条」「3 条」这类也能取到 3）。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    m = re.search(r"\d+", str(value))
    if m:
        try:
            return int(m.group(0))
        except (TypeError, ValueError):
            return default
    return default


class IntentExecutor:
    """执行智能识别的结果。"""

    def __init__(self, config, storage, context, normal, warning,
                 automate=None, activity=None):
        self.cfg = config
        self.db = storage
        self.ctx = context
        self.normal = normal
        self.drafts = NoticeDrafts()
        self.warning = warning
        # AutomateHandle（可选）：set_curfew 需要它即时启停宵禁任务
        self.automate = automate
        # ActivityHandle（可选）：加/扣积分需要它（自然语言通道）
        self.activity = activity
        # 待确认操作: {(gid, uid): {"intent": dict, "expire": ts}}
        self._pending_confirm: dict[tuple, dict] = {}

    # ========== 入口 ==========
    async def execute(self, event, intent: dict) -> str | None:
        action = intent.get("action", "none")
        if action == "none":
            return None

        if action == "read_notice":
            return await self.normal.get_notice(event)
        if action == "notice":
            return self.drafts.preview(event, intent.get("content"))
        text = getattr(event, "message_str", "")
        if "公告" in text or (uncertain(text) and action != "query_warn"):
            return None

        # 解析目标
        target = await self._resolve_target(event, intent)

        # 高风险操作需确认（按群视角读配置）
        if action in ("kick", "block") and self.cfg.for_group(
            _safe_gid(event)
        ).smart.get("smart_confirm_dangerous", True):
            return self._ask_confirm(event, intent, target)

        return await self._dispatch(event, intent, target)

    async def confirm(self, event, reply_text: str) -> str | None:
        """处理用户对高风险操作的确认回复。"""
        group_id = str(event.get_group_id())
        user_id = str(event.get_sender_id())
        key = (group_id, user_id)
        pending = self._pending_confirm.get(key)
        if not pending:
            return None

        import time

        if time.time() > pending["expire"]:
            self._pending_confirm.pop(key, None)
            return None

        answer = (reply_text or "").strip().lower()
        if answer in ("确认", "确定", "是", "yes", "y", "ok", "同意"):
            self._pending_confirm.pop(key, None)
            return await self._dispatch(event, pending["intent"], pending["target"])
        elif answer in ("取消", "不用", "否", "no", "n", "算了"):
            self._pending_confirm.pop(key, None)
            return "✅ 已取消该操作。"
        return None

    def has_pending(self, event) -> bool:
        group_id = str(event.get_group_id())
        user_id = str(event.get_sender_id())
        return (group_id, user_id) in self._pending_confirm

    # ========== 目标解析 ==========
    async def _resolve_target(self, event, intent: dict) -> str | None:
        target = intent.get("target")
        if not target:
            return None
        target = str(target).strip()

        if target == "reply":
            return self._reply_sender(event)
        if target == "at":
            ats = get_ats(event)
            return ats[0] if ats else None
        if target == "recent_offender":
            return self.ctx.find_recent_offender(str(event.get_group_id()))
        # 「我 / 自己 / 本人」→ 发送者本人。
        # 必须在这里兜住：否则（比如 LLM 直接给出 target="我"）它会走到下面
        # 的昵称模糊匹配，匹配不到就把字符串 "我" 当成 QQ 号用——于是凭空
        # 多出一个叫"我"的假用户。本地解析那边已经直接给 QQ 号了，这里是第二道。
        if target in ("我", "自己", "本人", "我本人", "我自己"):
            return str(event.get_sender_id())
        if target.isdigit():
            return target

        # 名字模糊匹配群成员
        matched = await self._match_by_name(event, target)
        return matched or target

    async def _match_by_name(self, event, name: str) -> str | None:
        """在群成员中按昵称/名片模糊匹配。"""
        try:
            ok, members = await self.normal.call_api(
                event, "get_group_member_list", group_id=int(event.get_group_id())
            )
            if not ok or not isinstance(members, list):
                return None
            name = name.strip()
            # 精确匹配优先
            for m in members:
                for field in ("card", "nickname"):
                    if m.get(field) and str(m[field]) == name:
                        return str(m.get("user_id"))
            # 包含匹配
            for m in members:
                for field in ("card", "nickname"):
                    if m.get(field) and name and name in str(m[field]):
                        return str(m.get("user_id"))
        except Exception:
            pass
        return None

    @staticmethod
    def _reply_sender(event) -> str | None:
        try:
            from astrbot.api.message_components import Reply

            for seg in event.get_messages():
                if isinstance(seg, Reply):
                    sid = getattr(seg, "sender_id", None)
                    if sid:
                        return str(sid)
        except Exception:
            pass
        return None

    # ========== 确认机制 ==========
    def _ask_confirm(self, event, intent: dict, target: str | None) -> str:
        import time

        group_id = str(event.get_group_id())
        user_id = str(event.get_sender_id())
        self._pending_confirm[(group_id, user_id)] = {
            "intent": intent,
            "target": target,
            "expire": time.time() + 60,
        }
        action_name = {"kick": "踢出", "block": "踢出并拉黑"}.get(intent.get("action"), "操作")
        reason = intent.get("reason", "")
        tip = f"{action_name} {target or '（未明确对象）'}"
        if reason:
            tip += f"，原因：{reason}"
        return f"⚠️ 即将执行高风险操作：{tip}\n请在 60 秒内回复「确认」执行，或「取消」放弃。"

    # ========== 分发执行 ==========
    async def _dispatch(self, event, intent: dict, target: str | None) -> str | None:
        action = intent.get("action")

        if action == "ban":
            seconds = self._duration(event, intent, self.cfg.default_ban_time)
            return await self.normal.set_ban(event, target, seconds)
        if action == "unban":
            return await self.normal.cancel_ban(event, target)
        if action == "kick":
            return await self.normal.kick(event, target, reject=False, reason=intent.get("reason", ""))
        if action == "block":
            return await self.normal.kick(event, target, reject=True, reason=intent.get("reason", ""))
        if action == "recall":
            return await self.normal.recall(event, count=_as_int(intent.get("count"), 1))
        if action == "purge":
            return await self.normal.purge(event, count=_as_int(intent.get("count"), 30))
        if action == "whole_ban":
            # 注意不能直接 bool()：模型偶尔给字符串 "false"，bool("false") is True，
            # 会导致「关闭全体禁言」实际执行成「开启全体禁言」。
            return await self.normal.whole_ban(event, enable=_as_bool(intent.get("enable"), True))
        if action == "warn":
            return await self.warning.add_warning(event, target, intent.get("reason", ""))
        if action == "query_warn":
            return await self.warning.query_warning(event, target)
        if action == "set_card":
            return await self.normal.set_card(event, target, str(intent.get("name", "")))
        if action == "set_title":
            return await self.normal.set_special_title(event, target, str(intent.get("title", "")))
        if action == "set_admin":
            return await self.normal.set_admin(event, target, enable=True)
        if action == "unset_admin":
            return await self.normal.set_admin(event, target, enable=False)
        if action == "set_name":
            return await self.normal.set_group_name(event, str(intent.get("name", "")))
        if action == "essence":
            return await self.normal.set_essence(
                event, enable=_as_bool(intent.get("enable"), True)
            )
        if action == "set_curfew":
            return await self.set_curfew(intent)
        if action == "banword_add":
            return self._banword(event, str(intent.get("content", "")), add=True)
        if action == "banword_del":
            return self._banword(event, str(intent.get("content", "")), add=False)
        if action in ("add_points", "sub_points"):
            return await self._adjust_points(event, intent, target, sub=(action == "sub_points"))
        return None

    # ========== 加 / 扣积分（自然语言） ==========
    async def _adjust_points(self, event, intent: dict, target, *, sub: bool) -> str:
        """执行「加分 / 扣分」。

        为什么放在意图通道里：用户想要的是 `加分@张三 10` 这种**不打斜杠**的
        写法，斜杠指令接不住；同时这里天然经过权限门槛（main 的 6b 步会先
        校验管理员），所以不会变成普通群友给自己加分。
        """
        if self.activity is None:
            return "🤔 积分功能暂时不可用。"
        uid = str(target or "").strip()
        if not uid or uid == "recent_offender":
            return ("🤔 没认出要给谁加减分。可以写成「加分@张三 10」，"
                    "引用他的消息发「加分 10」，或「给我加 10」。")
        amount = _as_int(intent.get("amount"), 0)
        if amount <= 0:
            return "🤔 没看懂要加/扣多少分。写成「加分@张三 10」这样。"
        delta = -amount if sub else amount
        return await self.activity.adjust_points(
            event, uid, delta, str(intent.get("reason", "") or ""))

    # ========== 违禁词维护（自然语言） ==========
    def _banword(self, event, word: str, add: bool) -> str:
        """添加/删除违禁词，写入配置并持久化。

        注意：违禁词表是**全局**配置项，这里读的是当前群视角的词表
        （好让「删掉XX」在本群视角下能找到词），但写入始终落到全局配置，
        避免把一次群内指令变成只对该群生效的隐藏覆盖。
        """
        word = (word or "").strip().strip("「」\"'‘’“”")
        if not word:
            return "🤔 请告诉我具体要添加/删除哪个违禁词。"

        try:
            words = [
                str(w)
                for w in (
                    self.cfg.for_group(_safe_gid(event)).get("guard", "forbidden_words", [])
                    or []
                )
            ]
        except Exception:
            words = []

        if add:
            if word in words:
                return f"⚠️ 违禁词「{word}」已经存在了。"
            words.append(word)
            self.cfg.apply_payload({"guard": {"forbidden_words": words}})
            return f"✅ 已添加违禁词「{word}」，当前共 {len(words)} 个自定义违禁词。"

        if word not in words:
            hits = [w for w in words if word in w]
            if not hits:
                return (
                    f"⚠️ 自定义违禁词里没有「{word}」。\n"
                    "提示：内置词库（加微信、刷单等）不支持删除。"
                )
            if len(hits) > 1:
                return "⚠️ 找到多个匹配：" + "、".join(hits) + "，请说得再完整一点。"
            word = hits[0]
        words.remove(word)
        self.cfg.apply_payload({"guard": {"forbidden_words": words}})
        return f"✅ 已删除违禁词「{word}」，当前共 {len(words)} 个自定义违禁词。"

    # ========== 宵禁设置（自然语言） ==========
    async def set_curfew(self, intent: dict) -> str:
        """处理 set_curfew 意图：写配置 + 立即启停宵禁任务。

        支持「宵禁改到23点半到7点」「开启宵禁」「关闭宵禁」等说法；
        只带部分参数时，未提及的项保持原值。
        """
        payload: dict = {}
        enable = intent.get("enable")
        if isinstance(enable, bool):
            payload["curfew_enable"] = enable

        for key in ("start", "end"):
            raw = intent.get(key)
            if raw in (None, ""):
                continue
            norm = _norm_hhmm(raw)
            if norm is None:
                return f"❌ 宵禁{ '开始' if key == 'start' else '结束' }时间「{raw}」看不懂，请用 HH:MM 格式，如 23:30。"
            payload[f"curfew_{key}"] = norm

        if not payload:
            return "🤔 没听懂要怎么调整宵禁。可以说「宵禁改到 23:30-07:00」或「关闭宵禁」。"

        start = payload.get("curfew_start") or self.cfg.get("automate", "curfew_start", "23:00")
        end = payload.get("curfew_end") or self.cfg.get("automate", "curfew_end", "07:00")
        if start == end:
            return "❌ 宵禁开始和结束时间不能相同。"

        try:
            self.cfg.apply_payload({"automate": payload})
        except ValueError as e:
            return f"❌ 参数无效：{e}"

        # 立即同步：启动/停止后台任务，必要时马上开/关全体禁言
        state = "off"
        if self.automate is not None:
            try:
                state = await self.automate.apply_now()
            except Exception as e:  # pragma: no cover - 防御性
                logger.warning(f"[磐石] 宵禁即时同步失败: {e}")

        changed = []
        if "curfew_enable" in payload:
            changed.append("已开启" if payload["curfew_enable"] else "已关闭")
        if "curfew_start" in payload or "curfew_end" in payload:
            changed.append(f"时段 {start} ~ {end}")

        tail = {
            "banned_now": "\n🔴 当前正处于宵禁时段，已自动开启全体禁言。",
            "lifted_now": "\n🟢 已解除全体禁言。",
            "lift_failed": (
                "\n⚠️ 已停止宵禁，但解除全体禁言下发失败（协议端可能未连接）。"
                "\n请用 /全禁 关 手动兜底。"
            ),
            "waiting": "\n🟢 已开启，到点会自动全体禁言。",
            "in_window": "\n🔴 当前正处于宵禁时段（全体禁言中）。",
            "off": "",
        }.get(state, "")
        return f"🌙 宵禁{' · '.join(changed)}。{tail}"

    def _duration(self, event, intent: dict, default: int) -> int:
        dur = intent.get("duration")
        if dur is None:
            return default
        if isinstance(dur, (int, float)):
            return int(dur)
        return parse_duration(str(dur), default)


def _norm_hhmm(value) -> str | None:
    """把 LLM 给的时间归一化为 "HH:MM"，识别不了返回 None。

    接受 "23:30" / "7:00" / "2330" / 730（数字）/ "23时30分" 等常见形态。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    # HH:MM / H:MM（支持全角冒号）
    m = re.match(r"^(\d{1,2})[:：](\d{1,2})$", text)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
        return None

    # HHMM 纯数字（LLM 偶尔输出 2330 / 700）
    digits = re.sub(r"\D", "", text)
    if len(digits) in (3, 4) and digits.isdigit():
        h, mi = int(digits[:-2]), int(digits[-2:])
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
    return None
