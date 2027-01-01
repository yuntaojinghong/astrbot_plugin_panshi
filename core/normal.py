"""基础群管理：禁言 / 解禁 / 全体禁言 / 踢人 / 拉黑 / 撤回 / 改名 / 头衔 / 精华 等。"""

from __future__ import annotations

import asyncio
import html

from ..utils import (
    format_duration,
    get_ats,
    get_bot_role,
    get_member_role,
    get_nickname,
    role_label,
    safe_int,
)
from ..utils.helpers import extract_image_url, get_reply_id
from .base_handle import BaseHandle
from .errors import humanize


class NormalHandle(BaseHandle):
    """封装常规群管理操作。"""

    # ---------- 权限前置校验 ----------
    # 设计原则：预检只用于「把失败解释得更清楚」，绝不用于「提前拒绝」。
    # 原因：协议端对机器人自身角色的上报并不可靠（NapCat 常返回 member 或缺失
    # role 字段），若据此提前拦下，会出现「机器人明明是管理员，却提示权限不足」。
    # 唯一可信的判据是真正调用 API 后协议端返回的结果。

    async def _check_target_role(
        self, event, target_id: str | int, action_name: str
    ) -> str | None:
        """目标为群主/管理员时的*解释性*提示。

        Returns:
            仅当能确证目标身份为 owner/admin 时返回提示语，否则 None。
            调用方不应据此阻断流程，而应把它作为失败后的补充说明。
        """
        role = await get_member_role(event, target_id)
        if role not in ("owner", "admin"):
            return None
        name = await get_nickname(event, target_id)
        return (
            f"无法对 {name} 执行{action_name}："
            f"对方是{role_label(role)}，机器人无权操作同级或上级。"
        )

    async def _explain_failure(self, event, target_id: str | int, action_name: str) -> str:
        """操作真的失败后，尽量给出可执行的原因说明。

        优先用目标身份解释；其次看机器人自身身份；都没有就返回空串。
        """
        blocked = await self._check_target_role(event, target_id, action_name)
        if blocked:
            return blocked
        # 目标不是管理员 —— 那可能是机器人自己没有权限
        role = await get_bot_role(event)
        if role == "member":
            return "我在本群不是管理员，请先把我设为管理员。"
        return ""

    # ---------- 禁言 ----------
    async def set_ban(self, event, target_id: str | int | None, seconds: int) -> str:
        """禁言一个或多个用户。target_id 为空时对所有 @ 生效。"""
        group_id = self.group_id(event)
        seconds = self.cfg.clamp_ban_time(seconds)
        targets = [str(target_id)] if target_id else get_ats(event)
        if not targets:
            return "❓ 请 @某人、引用其消息或直接给出 QQ 号。"

        results = []
        self_id = safe_int(self.safe_self_id(event))
        for tid in targets:
            uid = safe_int(tid)
            if uid is None:
                # message_id / 匿名昵称等非数字目标：跳过，避免 int() 崩溃。
                results.append(f"❓ 无法识别的操作对象「{tid}」，已跳过。")
                continue
            # 目标是机器人自己：直接拒绝。
            # 线上出现过这种情况——模型把 @ 到自己身上的对象当成"被骂的人"，
            # 于是插件去禁言机器人，协议端回 cannot ban admin，
            # 而回执里的名字是机器人自己的昵称，用户看到「对 deepseek-v4.1-flash
            # 的禁言失败」，完全看不懂发生了什么。
            if self_id is not None and uid == self_id:
                results.append(
                    "❓ 操作对象是机器人自己，已跳过。"
                    "如果本意是禁言某个群友，请 @他 或引用他的消息。"
                )
                continue
            name = await get_nickname(event, uid)

            ok, err = await self.call_api(
                event,
                "set_group_ban",
                group_id=group_id,
                user_id=uid,
                duration=seconds,
            )
            if ok:
                if seconds == 0:
                    results.append(f"✅ 已解除 {name} 的禁言")
                else:
                    results.append(f"✅ 已禁言 {name} {format_duration(seconds)}")
            else:
                # 失败了才去解释原因（此时角色信息只用于说明，不影响是否尝试）
                why = await self._explain_failure(event, tid, "禁言")
                detail = why or humanize(err)
                results.append(
                    f"❌ 对 {name} 的禁言失败：{detail}"
                    f"{self.failure_hint('set_group_ban')}"
                )
        return "\n".join(results)

    @staticmethod
    def safe_self_id(event) -> str:
        """取机器人自身 QQ（取不到返回空串）。"""
        try:
            return str(event.get_self_id() or "")
        except Exception:
            return ""

    async def cancel_ban(self, event, target_id: str | int | None) -> str:
        """解除禁言。"""
        return await self.set_ban(event, target_id, 0)

    # ---------- 全体禁言 ----------
    async def whole_ban(self, event, enable: bool) -> str:
        ok, err = await self.call_api(
            event,
            "set_group_whole_ban",
            group_id=self.group_id(event),
            enable=enable,
        )
        if not ok:
            return f"❌ 操作失败：{humanize(err)}"
        return "🔇 已开启全体禁言" if enable else "🔊 已解除全体禁言"

    # ---------- 踢人 / 拉黑 ----------
    async def kick(self, event, target_id: str | int | None, reject: bool = False, reason: str = "") -> str:
        group_id = self.group_id(event)
        targets = [str(target_id)] if target_id else get_ats(event)
        if not targets:
            return "❓ 请 @某人、引用其消息或直接给出 QQ 号。"

        results = []
        self_id = safe_int(self.safe_self_id(event))
        for tid in targets:
            uid = safe_int(tid)
            if uid is None:
                results.append(f"❓ 无法识别的操作对象「{tid}」，已跳过。")
                continue
            if self_id is not None and uid == self_id:
                results.append(
                    "❓ 操作对象是机器人自己，已跳过。"
                    "如果本意是踢某个群友，请 @他 或引用他的消息。"
                )
                continue
            name = await get_nickname(event, uid)

            ok, err = await self.call_api(
                event,
                "set_group_kick",
                group_id=group_id,
                user_id=uid,
                reject_add_request=reject,
            )
            if ok:
                action = "踢出并拉黑" if reject else "踢出"
                tip = f"（原因：{reason}）" if reason else ""
                results.append(f"✅ 已将 {name} {action}{tip}")
                if reject:
                    self.db.add_blacklist(group_id, tid)
            else:
                why = await self._explain_failure(event, tid, "踢出")
                detail = why or humanize(err)
                results.append(
                    f"❌ 踢出 {name} 失败：{detail}"
                    f"{self.failure_hint('set_group_kick')}"
                )
        return "\n".join(results)

    # ---------- 撤回 / 净化 ----------
    async def recall(self, event, count: int = 1, target_id: str | int | None = None) -> str:
        """撤回消息。

        - 有引用消息时，撤回被引用的一条。
        - 否则撤回最近 count 条（含目标用户过滤）。
        """
        group_id = self.group_id(event)

        # 优先撤回引用消息
        reply_id = get_reply_id(event)
        if reply_id:
            mid = safe_int(reply_id)
            if mid is None:
                return f"❌ 该消息的 ID「{reply_id}」不是有效数字，无法撤回。"
            ok, err = await self.call_api(event, "delete_msg", message_id=mid)
            return (
                "✅ 已撤回该消息"
                if ok
                else f"❌ 撤回失败：{self.failure_text('delete_msg', err)}"
            )

        # 撤回最近 N 条（从历史缓存中取）
        msg_ids = self._recent_message_ids(event, count, target_id)
        if not msg_ids:
            return "❓ 没有可撤回的消息（可能未缓存到）。请引用要撤回的消息。"

        success = 0
        skipped = 0
        for raw_mid in msg_ids:
            mid = safe_int(raw_mid)
            if mid is None:
                # 非数字 message_id（如十六进制 ID）无法通过本适配器撤回，跳过。
                skipped += 1
                continue
            ok, _ = await self.call_api(event, "delete_msg", message_id=mid)
            if ok:
                success += 1
        text = f"✅ 已撤回 {success}/{len(msg_ids)} 条消息"
        if skipped:
            text += f"（{skipped} 条因消息 ID 非数字被跳过）"
        return text

    async def purge(self, event, count: int = 30) -> str:
        """批量撤回最近 count 条消息（清屏）。"""
        return await self.recall(event, count=count)

    def _recent_message_ids(self, event, count: int, target_id=None) -> list[str]:
        """从共享的消息缓存中取最近的消息 ID。

        缓存由 GuardHandle 维护，通过 main.py 注入到 self.db 之外的位置；
        这里优先读 event 上挂载的缓存，其次读 handle 注入的 provider。
        """
        cache = getattr(event, "_panshi_msg_cache", None)
        if cache is None:
            provider = getattr(self, "_cache_provider", None)
            if provider is not None:
                try:
                    cache = provider.get_recent(str(event.get_group_id()), limit=100)
                except Exception:
                    cache = None
        if not cache:
            return []
        ids = []
        for item in reversed(cache):
            if len(ids) >= count:
                break
            if target_id and str(item.get("user_id")) != str(target_id):
                continue
            if item.get("message_id"):
                ids.append(str(item["message_id"]))
        return ids

    def bind_cache(self, provider) -> None:
        """由 main.py 注入消息缓存提供者（GuardHandle）。"""
        self._cache_provider = provider

    # ---------- 群名片 / 头衔 ----------
    async def set_card(self, event, target_id: str | int | None, card: str) -> str:
        group_id = self.group_id(event)
        tids = [str(target_id)] if target_id else (get_ats(event) or [str(self.sender_id(event))])
        results = []
        for tid in tids:
            uid = safe_int(tid)
            if uid is None:
                results.append(f"❓ 无法识别的操作对象「{tid}」，已跳过。")
                continue
            name = await get_nickname(event, uid)
            ok, err = await self.call_api(
                event,
                "set_group_card",
                group_id=group_id,
                user_id=uid,
                card=card or "",
            )
            if ok:
                results.append(
                    f"✅ 已将 {name} 的群昵称改为「{card}」" if card else f"✅ 已清除 {name} 的群昵称"
                )
            else:
                results.append(f"❌ 修改 {name} 昵称失败：{humanize(err)}")
        return "\n".join(results)

    async def set_special_title(self, event, target_id: str | int | None, title: str) -> str:
        group_id = self.group_id(event)
        tids = [str(target_id)] if target_id else (get_ats(event) or [str(self.sender_id(event))])
        results = []
        for tid in tids:
            uid = safe_int(tid)
            if uid is None:
                results.append(f"❓ 无法识别的操作对象「{tid}」，已跳过。")
                continue
            name = await get_nickname(event, uid)
            ok, err = await self.call_api(
                event,
                "set_group_special_title",
                group_id=group_id,
                user_id=uid,
                special_title=title or "",
                duration=-1,
            )
            if ok:
                results.append(
                    f"✅ 已设置 {name} 的头衔为「{title}」" if title else f"✅ 已清除 {name} 的头衔"
                )
            else:
                results.append(f"❌ 设置 {name} 头衔失败：{humanize(err)}")
        return "\n".join(results)

    # ---------- 管理员任免 ----------
    async def set_admin(self, event, target_id: str | int | None, enable: bool) -> str:
        group_id = self.group_id(event)
        tids = [str(target_id)] if target_id else get_ats(event)
        if not tids:
            return "❓ 请 @要操作的人。"
        results = []
        for tid in tids:
            uid = safe_int(tid)
            if uid is None:
                results.append(f"❓ 无法识别的操作对象「{tid}」，已跳过。")
                continue
            name = await get_nickname(event, uid)
            ok, err = await self.call_api(
                event,
                "set_group_admin",
                group_id=group_id,
                user_id=uid,
                enable=enable,
            )
            if ok:
                results.append(
                    f"✅ 已设置 {name} 为管理员" if enable else f"✅ 已取消 {name} 的管理员"
                )
            else:
                results.append(f"❌ 操作 {name} 失败：{humanize(err)}")
        return "\n".join(results)

    # ---------- 精华 ----------
    async def set_essence(self, event, enable: bool) -> str:
        reply_id = get_reply_id(event)
        if not reply_id:
            return "❓ 请引用要设为精华的消息。"
        mid = safe_int(reply_id)
        if mid is None:
            return f"❌ 该消息的 ID「{reply_id}」不是有效数字，无法设为精华。"
        action = "set_essence_msg" if enable else "delete_essence_msg"
        ok, err = await self.call_api(event, action, message_id=mid)
        if ok:
            return "⭐ 已设为精华消息" if enable else "已取消精华消息"
        return f"❌ 操作失败：{humanize(err)}"

    # ---------- 群名 / 群头像 / 公告 ----------
    async def set_group_name(self, event, name: str) -> str:
        if not name:
            return "❓ 请输入新的群名。"
        ok, err = await self.call_api(
            event, "set_group_name", group_id=self.group_id(event), group_name=name
        )
        return f"✅ 群名已更新为「{name}」" if ok else f"❌ 修改群名失败：{humanize(err)}"

    async def set_group_portrait(self, event, image_url: str | None = None) -> str:
        url = image_url or extract_image_url(event)
        if not url:
            return "❓ 请引用一张图片作为新群头像。"
        ok, err = await self.call_api(
            event, "set_group_portrait", group_id=self.group_id(event), file=url
        )
        return "✅ 群头像已更新" if ok else f"❌ 修改群头像失败：{humanize(err)}"

    async def _publish_confirmed(self, event, content):
        params = dict(group_id=self.group_id(event), content=content)
        try:
            for method in ("_send_group_notice", "send_group_notice"):
                ok, data = await asyncio.wait_for(self.call_api(event, method, **params), 8)
                if ok:
                    return "📢 群公告已发布"
                # 仅在明确不支持此接口时换用另一名称，避免超时后双发。
                if not any(w in str(data).lower() for w in ("不支持", "unknown action", "not found", "not implemented")):
                    break
            return f"发布未确认，请先核对群公告。{self.failure_text(method, data)}"
        except asyncio.TimeoutError:
            return "发布请求超时，结果未知。请先核对群公告，系统不会自动重试。"

    async def get_notice(self, event) -> str:
        try:
            for method in ("_get_group_notice", "get_group_notice"):
                ok, data = await asyncio.wait_for(self.call_api(
                    event, method, group_id=self.group_id(event)), 4)
                if ok and data is not None:
                    break
            else:
                return "当前无法读取群公告，请检查协议端支持和机器人权限。"
        except asyncio.TimeoutError:
            return "群公告读取超时，请稍后重试。"
        if isinstance(data, dict):
            data = data.get("data", data)
        if isinstance(data, dict):
            data = data.get("notices", data.get("list", [data]))
        if data == []:
            return "本群目前没有公告。"
        items = []
        for row in (data[:3] if isinstance(data, list) else []):
            value = row
            for _ in range(4):
                if not isinstance(value, dict):
                    break
                value = value.get("message", value.get("text", value.get("content")))
            if isinstance(value, str) and value.strip():
                items.append(html.unescape(value.strip())[:420].replace("[CQ:", "［CQ:"))
        if not items:
            return "读到了公告记录，但协议端未提供可显示的文字。"
        return "📢 本群公告（最多三条）\n" + "\n".join(f"{i}. {v}" for i, v in enumerate(items, 1))

    # ---------- 群成员信息 ----------
    async def member_overview(self, event) -> str:
        ok, data = await self.call_api(event, "get_group_member_list", group_id=self.group_id(event))
        if not ok or not isinstance(data, list):
            return "❌ 获取群成员列表失败（当前协议端可能不支持）。"
        total = len(data)
        admins = [m for m in data if m.get("role") in ("admin", "owner")]
        owner = next((m for m in data if m.get("role") == "owner"), None)
        lines = [f"👥 本群共 {total} 人"]
        if owner:
            lines.append(f"👑 群主：{owner.get('card') or owner.get('nickname')}")
        lines.append(f"🛡️ 管理员：{len(admins)} 人")
        return "\n".join(lines)
