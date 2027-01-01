"""本地规则意图解析：不依赖任何 LLM，把「人话」翻译成群管操作。

为什么需要它：
    此前自然语言指挥（如「禁言张三 10 分钟」）**只能**走 LLM，
    一旦 AstrBot 没有配置对话模型，就直接回「未找到 LLM 供应商」并
    把整条消息吞掉 —— 用户看到的是「没有 llm 服务商」。
    本模块提供纯正则/关键词的本地解析兜底，让常见指令在无 LLM 时依然可用。

设计原则：
    - **宁可不识别，不可误操作**：只解析足够明确的句式；
      模糊指代（"他""那个"）交给 LLM 或直接放弃，绝不瞎猜目标。
    - 输出格式与 :class:`core.intent.IntentParser` 完全一致，
      可直接交给 :class:`IntentExecutor` 执行。
"""

from __future__ import annotations

import re

from astrbot.api import logger

from ..utils import parse_amount, parse_duration, self_target
from .notice_policy import notice_intent, uncertain

# ---------- 否定判定 ----------
#
# 「别禁言@张三」「不用禁言他」「算了别踢了」的语义与指挥**相反**。
# 此前本地解析完全没有否定概念，这类句子会被解析成 ban/kick 并立刻执行，
# 是本模块最危险的一类误判。
#
# 「别」单独出现不算否定：像「别人一直在刷屏，管一下」里的「别」只是
# 「别人」的一部分，按裸子串匹配会把真实的举报丢掉。因此要求
# 「否定词 + 可选修饰 + 动作词」出现在一起才算否定指令。
# 「别/不要/……让机器人**别做**某事」才是否定指令。
#
# **「取消」「停止」不在此列**：它们是「关掉某个已开启功能」的正常指令动词，
# 不是对动作的否定。「取消全体禁言」「停止全体禁言」必须被解析成
# whole_ban/False；此前它俩被当成否定前缀，整句直接返回 None——
# 于是既没关掉全体禁言，也不回复，用户再喊一次「关闭全体禁言」又被判成开启。
_NEGATION_ACTION_RE = re.compile(
    r"(?:别|不要|不用|不必|无需|甭|请勿|拒绝)\s*"
    r"(?:再|去|给我|给他|把他|把她|把|帮忙|帮我|随便|乱)?\s*"
    r"(?:禁言|解禁|踢|拉黑|撤回|删|清理|清屏|净化|全禁|全体禁言|闭嘴|"
    r"警告|改名|改名片|头衔|上管|下管|公告|设精|精华|群名|封|处理|管|安排|宵禁|"
    r"加分|加积分|给分|涨分|奖励|扣分|减分|扣积分|减积分|罚分)"
)

# 表示「否定整个后续动作」的收尾词：出现在动作词之前时一律放弃解析。
_NEGATION_TAIL = ("算了", "随便了", "不用了", "别了")


def _is_negated_command(text: str) -> bool:
    """判断一句话是否是否定指令（如「别禁言他」）。

    仅在「否定词紧邻动作词」时判定为否定，避免误伤「别人在刷屏」这类陈述。
    """
    if not text:
        return False
    if _NEGATION_ACTION_RE.search(text):
        return True
    # 「算了，别管了」这类收尾否定 + 任何动作词
    return any(t in text for t in _NEGATION_TAIL)


# ---------- 动作词表（长词优先，避免「全体禁言」被「禁言」抢先匹配） ----------
_WHOLE_BAN_WORDS = ("全体禁言", "全员禁言", "全禁", "全体闭嘴", "所有人闭嘴")
_WHOLE_HINTS = ("全体", "全员", "全群", "所有人", "每个人", "大家", "整个群")
_UNBAN_WORDS = ("解禁", "解除禁言", "取消禁言", "解除全体禁言", "取消全体禁言", "解除全员禁言")
_UNBAN_HINTS = ("解禁", "解除", "取消", "放开", "恢复", "开禁")
_BAN_WORDS = ("禁言", "闭嘴", "罚他", "把.*禁言")
_KICK_WORDS = ("踢出", "踢了", "踢掉", "飞出", "请出", "赶出", "移除")
_BLOCK_WORDS = ("拉黑", "踢出并拉黑", "封禁", "黑名单", "永久踢")
_RECALL_WORDS = ("撤回", "删了这条", "删除这条", "撤了")
_PURGE_WORDS = ("清屏", "净化", "清理聊天", "清理消息", "批量撤回")
_WARN_WORDS = ("警告", "记一笔", "记一次")
_QUERY_WARN_WORDS = ("违规记录", "查警告", "警告记录", "违规历史")
_CARD_WORDS = ("改名", "改名片", "改昵称", "修改名片")
_TITLE_WORDS = ("头衔", "称号")
_SET_ADMIN_WORDS = ("设为管理员", "上管", "给.*管理员", "任命管理")
_UNSET_ADMIN_WORDS = ("取消管理员", "下管", "撤销管理员", "撤管理")
_GROUP_NAME_WORDS = ("改群名", "修改群名", "设置群名")
_ESSENCE_WORDS = ("设为精华", "加精", "设精", "精华")
_CURFEW_WORDS = ("宵禁", "夜间禁言", "夜间全体禁言", "夜间模式")
_BANWORD_ADD_WORDS = ("加入违禁词", "添加违禁词", "加到违禁词", "屏蔽词加", "把.*加到违禁词")
_BANWORD_DEL_WORDS = ("删除违禁词", "移除违禁词", "从违禁词里删", "去掉违禁词")

# 加 / 扣积分。
#
# 用户希望的是最自然的写法：「加分@张三 10」「扣@张三 5分」「给我加20分」。
# 这些都不带斜杠，所以走本地规则通道（本模块），而不是斜杠指令。
#
# 注意先判「扣」再判「加」：两者是独立词，但「扣分」更危险，
# 被判错方向的代价更大，所以让它先匹配、更早定型。
_ADD_POINTS_WORDS = ("加分", "加积分", "给分", "涨分", "奖励", "加一点分", "加点分")
_SUB_POINTS_WORDS = ("扣分", "减分", "扣积分", "减积分", "罚分", "扣点分", "扣一点分")

# 识别用的正则：还要认「加10分」这种带数字的写法（`_ADD_POINTS_WORDS`
# 是整词匹配，抓不到中间夹数字的情况）。
# 放宽一点没关系 —— 这个分支必须**同时**拿到目标和数量才会真的执行，
# 所以"像加分但不是"的句子最终会因为找不到目标而放弃。
_ADD_POINTS_RE = re.compile(
    r"加分|加积分|给分|涨分|奖励|加\s*\d+\s*(?:积分|分|点)"
)
_SUB_POINTS_RE = re.compile(
    r"扣分|减分|扣积分|减积分|罚分|扣\s*\d+\s*(?:积分|分|点)|减\s*\d+\s*(?:积分|分|点)"
)

# 「给自己加减分」的紧凑写法。中文一般不空格，所以除了「独立成词的我」
# （见 utils.parser.self_target），还要认「给我加10分」「加我10分」。
_SELF_POINT_PATTERNS = (
    re.compile(r"(?:给|帮|替)\s*我"),
    re.compile(r"(?:加|扣|减|奖|罚)\s*我(?:自己|本人)?"),
)

# 中文数字 -> 阿拉伯数字（仅覆盖常见量级）
_CN_NUM = {
    "零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

# 「关闭/停用」类否定动词，必须**紧贴**在对象关键词旁边才算否定。
#
# 为什么不能像 _UNBAN_HINTS 那样当成全局词表用：
# 「关闭」既可以修饰全体禁言（关闭全体禁言 = 解除），也可以修饰宵禁
# （关闭宵禁 = 停用宵禁功能）。把它们混在一个 contains 判断里，
# 「关闭宵禁」就会被误判成「解除全体禁言」。所以这里按「关键词邻近」匹配。
_NEGATE_BEFORE = r"(?:关闭|关掉|关一下|取消|停止|停掉|解除|解除掉|撤销|撤掉|停用|禁用|不要|别|不用|关)\s*"
_NEGATE_AFTER = r"\s*(?:关闭|关掉|取消|停止|停掉|解除|撤销|撤掉|停用|禁用|关掉吧|关了|关一下)"


def _is_negated(text: str, keyword: str) -> bool:
    """判断 ``keyword``（如「全体禁言」）是否被否定动词修饰。

    同时覆盖前置与后置两种语序：

    - 「**关闭**全体禁言」「别全体禁言」 -> True
    - 「全体禁言**关掉**」              -> True
    - 「全体禁言」                      -> False

    注意「关闭宵禁」不会命中：关键词必须是真的出现在文本里的那个词，
    而「宵禁」里没有「禁言」，所以不会互相误伤。
    """
    if not text or keyword not in text:
        return False
    key = re.escape(keyword)
    return bool(
        re.search(_NEGATE_BEFORE + key, text) or re.search(key + _NEGATE_AFTER, text)
    )


# 「别开 X」「不要开启 X」：否定词修饰的是**开启动作**本身。
# 不能把「开」并进 _NEGATE_BEFORE——那样「开会全体禁言」里的「开」也会被算成
# 开启动词。这里要求「开」后面紧跟开启动词的余下部分或直接跟对象词。
_NEGATE_THEN_OPEN_RE = re.compile(
    r"(?:别|不要|不用|不必|无需|甭|请勿)\s*(?:再|去|给我|把|帮忙|帮我)?\s*"
    r"(?:开|开启|打开|启用)\s*(?:启|一下|着)?\s*"
    r"(?:全体|全员|全群|所有人|每个人|大家|整个群|禁言|闭嘴|全禁|宵禁|夜间)"
)


def _is_negated_open(text: str) -> bool:
    """「别开全体禁言」这类：否定词修饰的是**开启动作**。

    这种句子不是"开启"。判成"解除"最贴近意图（管理员不希望它开着）；
    至少绝不能反过来执行成开启——那正是用户报障的方向性错误。
    """
    return bool(text) and bool(_NEGATE_THEN_OPEN_RE.search(text))

# 目标指代关键词（模糊指代 -> recent_offender）
_OFFENDER_HINTS = (
    "刚才那个", "刚刚那个", "刚才刷", "刚刚刷", "刚才发", "刚刚发",
    "那个刷屏的", "那个发广告的", "刷屏的", "发广告的", "捣乱的",
    "那个人", "这家伙", "这个人", "他", "她", "上一条", "楼上",
)
# 正则形式（更宽松）：刚才/刚刚 + 任意修饰 + 的/那人
_OFFENDER_RE = re.compile(r"(?:刚才|刚刚|刚刚那个|上一条|上面那个)[^，,。！!]{0,8}?(?:的|那人|那个人)")

# 起手称呼 / 礼貌前缀，解析前剥离
_PREFIX_RE = re.compile(
    r"^\s*(?:@\S+\s*|请|麻烦|帮忙|帮我|你|磐石|机器人|群管|管理|麻烦你|请你|帮我)\s*[，,、:：]?\s*"
)
_PREFIX_RE2 = re.compile(r"^(?:磐石|机器人|群管)[，,、:：]?\s*")


def _cn_to_int(text: str) -> int | None:
    """把「十」「二十三」这类中文数字转成 int；失败返回 None。"""
    text = (text or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if "十" in text:
        parts = text.split("十")
        tens = _CN_NUM.get(parts[0], 1) if parts[0] else 1
        ones = _CN_NUM.get(parts[1], 0) if len(parts) > 1 and parts[1] else 0
        return tens * 10 + ones
    total = 0
    for ch in text:
        if ch in _CN_NUM:
            total = total * 10 + _CN_NUM[ch]
        else:
            return None
    return total or None


def _norm_duration(text: str) -> str:
    """把中文时长表达归一化成 parse_duration 能懂的写法。"""
    text = (text or "").strip()
    if not text:
        return text
    # 「十分钟」->「10分钟」，「半小时」->「30分钟」
    if "半" in text and "小时" in text:
        text = text.replace("半小时", "30分钟")
    if "小时" in text and not re.search(r"\d", text):
        m = re.search(r"([零一两二三四五六七八九十]+)\s*个?\s*小时", text)
        if m:
            n = _cn_to_int(m.group(1))
            if n is not None:
                text = text[: m.start()] + f"{n}小时" + text[m.end():]
    if "天" in text and not re.search(r"\d", text):
        m = re.search(r"([零一两二三四五六七八九十]+)\s*天", text)
        if m:
            n = _cn_to_int(m.group(1))
            if n is not None:
                text = text[: m.start()] + f"{n}天" + text[m.end():]
    # 「十分钟」「5分钟」这类
    def _sub(m):
        n = _cn_to_int(m.group(1))
        return f"{n}{m.group(2)}" if n is not None else m.group(0)

    text = re.sub(r"([零一两二三四五六七八九十]+)\s*(分钟|分|秒|个小时|小时|天)", _sub, text)
    return text


class LocalIntentParser:
    """纯本地规则解析器：把自然语言转成结构化意图。"""

    def __init__(self, config=None):
        self.cfg = config

    # ---------- 主入口 ----------
    def parse(self, event, message: str | None = None, arg_text: str = "") -> dict | None:
        """解析自然语言，返回意图 dict 或 None（无法识别）。

        返回值结构与本项目 ``IntentParser`` 保持一致：
        ``{"action": ..., "target": ..., "duration": ..., ...}``
        """
        text = (message if message is not None else getattr(event, "message_str", "")) or ""
        text = text.strip()
        if not text:
            return None

        if "公告" in text:
            parsed = notice_intent(text)
            return parsed if parsed["action"] != "none" else None
        if uncertain(text):
            return None

        # 指代自己分两档，优先级不同（见 _parse_points）：
        #   strict —— 独立成词的「我 / 自己 / 本人」，最强信号；
        #   loose  —— 「给我加10分」这类紧凑写法，弱于 @/引用。
        # 都要在**去掉 @段与礼貌前缀之前**判定：
        #   · 「加分@我 10」里的 @我 会被下面的正则连 @ 一起削掉；
        #   · 「给我加10分」里的「给我」可能是礼貌前缀的一部分。
        self_token = self_target(event, text)
        self_loose = self_token or (
            self._sender(event)
            if any(p.search(text) for p in _SELF_POINT_PATTERNS) else None)

        # 去掉 @机器人 段与礼貌前缀
        # 去掉 @提及本身。注意**不能**用 ``@\S+``：它会一路吃掉后面紧邻的时长，
        # 于是「禁言@张三10分钟」被削成「禁言」，时长退化成默认 60 秒。
        # 这里限定「@ + 不含空白与数字的短串」，把「10分钟」留给时长解析。
        text = re.sub(r"@[^\s\d@]{1,32}\s*", " ", text)
        text = text.strip()
        text = _PREFIX_RE.sub("", text)
        text = _PREFIX_RE2.sub("", text)
        text = text.strip()
        if not text:
            return None

        # 目标来源：引用 / @（优先级最高，最可靠）
        target_from_ctx = self._target_from_event(event)

        # 否定否决：必须在动作匹配**之前**。
        # 「别禁言@张三」「不用禁言他」「算了别踢了」的语义与指挥相反，
        # 此前会被照样解析成 ban/kick 并立即执行——这是最危险的一类误判。
        if _is_negated_command(text):
            return None

        # —— 按「特异性从高到低」匹配动作，避免误判 ——

        # 0) 宵禁必须排在「全体禁言」**之前**。
        #    因为「关闭宵禁」里含「关闭」，而宵禁本身就是靠全体禁言实现的，
        #    曾被整段误判成 whole_ban。宵禁有明确的设置动作，特异性最高。
        if any(w in text for w in _CURFEW_WORDS):
            return self._parse_curfew(text)

        # 1) 全体禁言 / 解禁
        #    先判「全体 + 禁言」的任意组合（允许「把全体都禁言了」这类插入字）
        is_whole = any(w in text for w in _WHOLE_HINTS)
        is_unban = any(w in text for w in _UNBAN_HINTS)
        has_ban_verb = any(re.search(w, text) for w in _BAN_WORDS) or any(
            w in text for w in ("禁言", "闭嘴", "封嘴")
        )
        if is_whole and is_unban:
            return {"action": "whole_ban", "enable": False}
        if is_whole and has_ban_verb:
            # 「关闭全体禁言」这类否定语序必须判成解除。
            # 此前它落进下面那条兜底分支被判成 enable=True，
            # 于是管理员让关，机器人回「已开启全体禁言」——正是实测报障的现象。
            if any(_is_negated(text, w) for w in _WHOLE_BAN_WORDS) or _is_negated_open(text):
                return {"action": "whole_ban", "enable": False}
            return {"action": "whole_ban", "enable": True}
        if any(w in text for w in _UNBAN_WORDS) and is_whole:
            return {"action": "whole_ban", "enable": False}
        if any(w in text for w in _WHOLE_BAN_WORDS):
            # 「解除全体禁言」「关闭全体禁言」都已在上面的否定判定里处理
            if any(_is_negated(text, w) for w in _WHOLE_BAN_WORDS):
                return {"action": "whole_ban", "enable": False}
            return {"action": "whole_ban", "enable": True}

        # 2) 违禁词
        if any(re.search(w, text) for w in _BANWORD_ADD_WORDS):
            word = self._extract_banword(text, add=True)
            return {"action": "banword_add", "content": word} if word else None
        if any(re.search(w, text) for w in _BANWORD_DEL_WORDS):
            word = self._extract_banword(text, add=False)
            return {"action": "banword_del", "content": word} if word else None

        # 3) 加 / 扣积分（不打斜杠的自然写法：加分@张三 10 / 给我加20分 / 扣@张三 5）
        #    先判「扣」：被扣错方向的代价比加错更大。
        if _SUB_POINTS_RE.search(text):
            return self._parse_points(text, event, target_from_ctx,
                                      self_token, self_loose, sub=True)
        if _ADD_POINTS_RE.search(text):
            return self._parse_points(text, event, target_from_ctx,
                                      self_token, self_loose, sub=False)

        # 4) 踢出并拉黑（要先于「踢出」判断）
        if any(w in text for w in _BLOCK_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            return {"action": "block", "target": tgt, "reason": ""} if tgt else None

        # 5) 踢出
        if any(w in text for w in _KICK_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            return {"action": "kick", "target": tgt, "reason": ""} if tgt else None

        # 6) 解禁（单人或引用，无「全体」字样）
        if any(w in text for w in _UNBAN_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            return {"action": "unban", "target": tgt} if tgt else None

        # 7) 禁言
        if any(re.search(w, text) for w in _BAN_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            if not tgt:
                return None
            dur_text = self._extract_duration_text(text)
            dur = parse_duration(dur_text, self._default_ban()) if dur_text else self._default_ban()
            return {"action": "ban", "target": tgt, "duration": dur}

        # 8) 撤回 / 清屏
        if any(w in text for w in _PURGE_WORDS):
            n = self._extract_count(text)
            return {"action": "purge", "count": n or 30}
        if any(w in text for w in _RECALL_WORDS):
            n = self._extract_count(text) or 1
            return {"action": "recall", "count": n}

        # 9) 警告 / 查违规
        if any(w in text for w in _QUERY_WARN_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            return {"action": "query_warn", "target": tgt}
        if any(w in text for w in _WARN_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            return {"action": "warn", "target": tgt, "reason": ""} if tgt else None

        # 10) 改名 / 头衔
        if any(w in text for w in _CARD_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            name = self._extract_new_name(text, _CARD_WORDS)
            if tgt and name:
                return {"action": "set_card", "target": tgt, "name": name}
            return None
        if any(w in text for w in _TITLE_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            title = self._extract_new_name(text, _TITLE_WORDS)
            if tgt and title:
                return {"action": "set_title", "target": tgt, "title": title}
            return None

        # 11) 管理员任免
        if any(re.search(w, text) for w in _UNSET_ADMIN_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            return {"action": "unset_admin", "target": tgt} if tgt else None
        if any(re.search(w, text) for w in _SET_ADMIN_WORDS):
            tgt = self._resolve(text, target_from_ctx, event)
            return {"action": "set_admin", "target": tgt} if tgt else None

        # 12) 公告 / 群名 / 精华
        if any(w in text for w in _GROUP_NAME_WORDS):
            name = self._strip_words(text, _GROUP_NAME_WORDS)
            return {"action": "set_name", "name": name} if name else None
        if any(w in text for w in _ESSENCE_WORDS):
            enable = not any(w in text for w in ("取消", "移除", "去掉", "删除"))
            return {"action": "essence", "enable": enable}

        return None

    # ---------- 目标解析 ----------
    @staticmethod
    def _sender(event) -> str:
        try:
            return str(event.get_sender_id() or "").strip()
        except Exception:
            return ""

    def _parse_points(self, text: str, event, target_from_ctx: str | None,
                      self_token: str | None, self_loose: str | None,
                      *, sub: bool) -> dict | None:
        """解析「加 / 扣积分」：目标 + 数量。

        数量交给 :func:`parse_amount` —— 它会排除 QQ 号那种长数字，
        否则「加分@某人 2226175932」会被当成"加 22 亿分"。

        目标的优先级（重要，别调换）：
          1. **独立成词的「我 / 自己 / 本人」** —— 用户既然指名"我"，就不该
             被"顺手引用了别人的消息"带偏；
          2. 引用 / @ 出来的对象；
          3. 「给我加 10」这类紧凑写法（弱于 @：'帮我@张三 加10分' 的目标是张三，
             不是"我"）；
          4. 文本里显式写的 QQ 号。

        Returns:
            意图 dict；数量和目标缺一不可，缺了返回 ``None``（不执行）。
        """
        amount, _why = parse_amount(text, default=None)
        if amount is None or int(amount) == 0:
            return None

        target = self_token or target_from_ctx or self_loose
        if not target:
            target = self._resolve(text, None, event)
        if not target:
            return None

        reason = self._strip_words(text, _ADD_POINTS_WORDS + _SUB_POINTS_WORDS)
        # 理由里通常还夹着数量、@残留和指代自己的词，这些都清掉才像理由
        reason = re.sub(r"[+-]?\s*\d+\s*(?:积分|分|点|points?)?", " ", reason)
        reason = re.sub(r"@\S+", " ", reason)
        reason = re.sub(r"(?:给|帮|替)?\s*(?:我|自己|本人|我本人|我自己|俺)\s*", " ", reason)
        reason = " ".join(reason.split()).strip("，。,.、 ")
        return {
            "action": "sub_points" if sub else "add_points",
            "target": str(target),
            "amount": abs(int(amount)),
            "reason": reason[:30],
        }

    def _target_from_event(self, event) -> str | None:
        """从事件的引用 / @ 中取出目标（最可靠）。"""
        # 引用消息
        try:
            from astrbot.api.message_components import Reply

            for seg in event.get_messages():
                if isinstance(seg, Reply):
                    sid = getattr(seg, "sender_id", None)
                    if sid:
                        return str(sid)
        except Exception:
            pass
        # @某人
        try:
            from astrbot.api.message_components import At

            for seg in event.get_messages():
                if isinstance(seg, At):
                    qq = getattr(seg, "qq", None)
                    if qq and str(qq) != "all":
                        return str(qq)
        except Exception:
            pass
        return None

    def _resolve(self, text: str, target_from_ctx: str | None, event) -> str | None:
        """解析操作目标：引用/@ > 显式 QQ 号 > 模糊指代。"""
        if target_from_ctx:
            return target_from_ctx
        # 显式 QQ 号
        m = re.search(r"(?<!\d)(\d{5,12})(?!\d)", text)
        if m:
            return m.group(1)
        # 模糊指代 -> recent_offender（由 context collector 提供）
        if _OFFENDER_RE.search(text):
            return "recent_offender"
        for hint in _OFFENDER_HINTS:
            if hint in text:
                return "recent_offender"
        # 「昵称」在文本里但没有明确对象 —— 交给 LLM 更稳妥，本地放弃
        m = re.search(r"「([^」]{1,20})」|《([^》]{1,20})》", text)
        if m:
            return (m.group(1) or m.group(2)).strip()
        return None

    # ---------- 时长 / 数量 ----------
    @staticmethod
    def _extract_duration_text(text: str) -> str:
        """从文本里抽出时长片段，如「10分钟」「2小时」「1天」「永久」。"""
        # 「永久禁言」这类说法没有任何数字，此前拿不到时长就直接退回默认 60 秒，
        # 与 /禁言 指令通道（支持 永久/无限）行为不一致。
        if any(w in text for w in ("永久", "无限", "forever", "永远")):
            return "永久"
        text = _norm_duration(text)
        m = re.search(
            r"(\d+(?:\.\d+)?\s*(?:分钟|分|小时|个小时|秒|天))|"
            r"(\d+(?:\.\d+)?\s*(?:m|min|h|hr|d|s)\b)",
            text,
            re.IGNORECASE,
        )
        if m:
            return m.group(0)
        return ""

    @staticmethod
    def _extract_count(text: str) -> int | None:
        """抽出数量，如「清屏 20 条」。"""
        m = re.search(r"(\d{1,4})\s*(?:条|个)", text)
        if m:
            return int(m.group(1))
        m = re.search(r"(?:撤回|清屏|净化)\s*(\d{1,4})", text)
        if m:
            return int(m.group(1))
        return None

    @staticmethod
    def _extract_new_name(text: str, words: tuple) -> str:
        """抽出新昵称/头衔，如「给张三改名叫 阿伟」。

        注意 ``(?:昵称|名片|名)`` 的顺序：反过来写成 ``(?:名|昵称|名片)`` 时，
        「改名片 阿伟」会先匹配到「名」，结果新名片变成「片 阿伟」。
        """
        for pat in (
            r"改(?:昵称|名片|名)(?:为|成|叫|：|:)?\s*(.+)",
            r"(?:设为|设置为|改为|改成|叫)\s*(.+)",
        ):
            m = re.search(pat, text)
            if m:
                val = m.group(1).strip().strip("「」\"'’‘“”")
                # 去掉可能被一起捕获的动作词前缀，如「头衔 大佬」
                for w in tuple(words) + ("头衔", "称号", "昵称", "名片"):
                    if val.startswith(w):
                        val = val[len(w):].strip()
                val = re.sub(r"^(?:叫|为|成)\s*", "", val).strip()
                if val:
                    return val
        return ""

    # ---------- 违禁词 ----------
    @staticmethod
    def _extract_banword(text: str, add: bool) -> str:
        """抽出要增删的违禁词。"""
        # 「把XX加到违禁词」
        m = re.search(r"把\s*[「\"']?([^「」\"'，,。]{1,20}?)[」\"']?\s*(?:加入|添加|加到|放进)", text)
        if m:
            return m.group(1).strip()
        # 「加入违禁词 XX」「添加屏蔽词：XX」
        for kw in ("违禁词", "屏蔽词"):
            if kw in text:
                tail = text.split(kw, 1)[1]
                tail = re.sub(r"^[：:，,、\s]+", "", tail)
                tail = re.sub(r"(里|中|里面|当中|了|吧|。|！|!)+$", "", tail)
                tail = tail.strip().strip("「」\"'’‘“”")
                if tail:
                    return tail
                head = text.split(kw, 1)[0]
                head = re.sub(r"(删除|移除|去掉|加入|添加|加到|把)+$", "", head)
                head = head.strip().strip("「」\"'’‘“”")
                if head:
                    return head
        return ""

    # ---------- 宵禁 ----------
    def _parse_curfew(self, text: str) -> dict | None:
        intent: dict = {"action": "set_curfew"}
        if any(w in text for w in ("关闭", "关掉", "取消", "停用", "不开")):
            intent["enable"] = False
            return intent
        if any(w in text for w in ("开启", "打开", "开一下", "启用", "开启吧")):
            intent["enable"] = True
        # 提取时间 HH:MM 或「23点半」
        times = self._extract_times(text)
        if len(times) >= 2:
            intent["start"], intent["end"] = times[0], times[1]
        elif len(times) == 1:
            # 只有一个时间且带「到/至」-> 结束；否则开始
            if re.search(r"(到|至|直到)\s*" + re.escape(times[0]), text) or "早上" in text or "早晨" in text:
                intent["end"] = times[0]
            else:
                intent["start"] = times[0]
        if len(intent) == 1:
            return None
        return intent

    @staticmethod
    def _extract_times(text: str) -> list[str]:
        """把「23点」「23点半」「晚上11点半」「7:30」归一化成 HH:MM 列表。"""
        out: list[str] = []
        # HH:MM
        for m in re.finditer(r"(\d{1,2})\s*[:：]\s*(\d{1,2})", text):
            h, mi = int(m.group(1)), int(m.group(2))
            if 0 <= h <= 23 and 0 <= mi <= 59:
                out.append(f"{h:02d}:{mi:02d}")
        if out:
            return out
        # 「11点半」「23点」「11点30分」
        for m in re.finditer(r"([零一两二三四五六七八九十]+|\d{1,2})\s*[点时]\s*(半|([零一两二三四五六七八九十]+|\d{1,2})\s*分)?", text):
            raw_h = m.group(1)
            h = _cn_to_int(raw_h)
            if h is None:
                continue
            mi = 0
            if m.group(2) == "半":
                mi = 30
            elif m.group(3):
                mi = _cn_to_int(m.group(3)) or 0
            # 晚上/下午/凌晨 修正
            seg = text[max(0, m.start() - 4): m.start()]
            if ("晚上" in seg or "下午" in seg or "傍晚" in seg) and h < 12:
                h += 12
            if ("凌晨" in seg or "半夜" in seg) and h == 12:
                h = 0
            if 0 <= h <= 23 and 0 <= mi <= 59:
                out.append(f"{h:02d}:{mi:02d}")
        return out

    # ---------- 杂项 ----------
    @staticmethod
    def _strip_words(text: str, words: tuple) -> str:
        """去掉动作词，留下内容。"""
        for w in words:
            if w in text:
                head, _, tail = text.partition(w)
                tail = re.sub(r"^[：:，,、\s]+", "", tail)
                tail = re.sub(r"^(?:内容|是|为|叫)\s*", "", tail)
                tail = tail.strip().strip("「」\"'’‘“”")
                if tail:
                    return tail
                head = re.sub(r"(发|发布|改|修改|设置|设为|把)+$", "", head).strip()
                if head:
                    return head
        return ""

    def _default_ban(self) -> int:
        try:
            return int(self.cfg.default_ban_time)
        except Exception:
            return 60
