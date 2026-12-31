"""自动化：宵禁、定时公告。"""

from __future__ import annotations

import asyncio
import time

from astrbot.api import logger

from .base_handle import BaseHandle
from .ecosystem import in_curfew_window


class AutomateHandle(BaseHandle):
    """宵禁与定时任务。"""

    def __init__(self, config, storage):
        super().__init__(config, storage)
        self._curfew_task: asyncio.Task | None = None
        self._enforcing = False  # 本轮进程内是否已对全体开启禁言
        self._announce_task: asyncio.Task | None = None
        self._announce_last: float = 0.0  # 上次定时公告时间
        # 可注入的回调（由 main.py 提供）
        self._notice_sender = None  # 全体禁言: await sender(gid, enable) -> bool
        self._announce_sender = None  # 发公告: await sender(gid, text)
        self._enabled_groups: list[str] = []
        self._groups_provider = None  # 动态群列表: await provider() -> [gid]
        # 本轮「尝试禁言但结果不确定」的群（下发超时/失败，可能其实已生效）
        self._uncertain_groups: list[str] = []
        self._curfew_lock = asyncio.Lock()
        self._last_results: dict[str, str] = {}

    # ---------- 宵禁禁言群记录（持久化） ----------
    def _banned_groups(self) -> list[str]:
        """当前被宵禁置为全体禁言的群（来自存储，跨重启有效）。"""
        try:
            return self.db.get_curfew_banned() if self.db is not None else []
        except Exception as e:
            logger.warning(f"[磐石] 读取宵禁禁言群记录失败: {e}")
            return []

    def _remember_banned(self, groups) -> None:
        try:
            if self.db is not None:
                self.db.set_curfew_banned(groups)
        except Exception as e:
            logger.warning(f"[磐石] 保存宵禁禁言群记录失败: {e}")

    def has_pending_lift(self) -> bool:
        """是否存在「记着要解禁」的群。

        来源有两处：
        1. 存储里确认已禁言的群（含上次进程崩溃留下的）；
        2. 本轮尝试禁言但下发结果不确定的群——请求可能其实已经生效，
           必须一并解禁，否则会留下一个永远没人解除的全体禁言。
        """
        return bool(self._banned_groups()) or self._enforcing or bool(self._uncertain_groups)

    def bind_sender(self, sender, groups: list[str]) -> None:
        """由 main.py 注入发送器与群列表（兼容旧接口）。"""
        self._notice_sender = sender
        self._enabled_groups = list(groups or [])

    def bind_announce_sender(self, sender) -> None:
        """注入定时公告发送器：await sender(gid, text)。"""
        self._announce_sender = sender

    def bind_groups_provider(self, provider) -> None:
        """注入动态群列表提供器：await provider() -> [group_id]。

        宵禁/定时公告每轮执行前都会取最新列表，机器人新进的群即刻纳管。
        """
        self._groups_provider = provider

    async def _current_groups(self) -> list[str]:
        if self._groups_provider is not None:
            try:
                groups = await self._groups_provider()
                if groups is not None:
                    self._enabled_groups = [str(g) for g in groups if str(g)]
                    return self._enabled_groups
            except Exception as e:
                logger.warning(f"[磐石] 刷新群列表失败，沿用上次结果: {e}")
        return self._enabled_groups

    # ---------- 宵禁 ----------
    async def start_curfew(self) -> None:
        if self._curfew_task and not self._curfew_task.done():
            return
        self._curfew_task = asyncio.create_task(self._curfew_loop())
        logger.info("[磐石] 宵禁任务已启动")

    async def stop_curfew(self) -> None:
        if self._curfew_task and not self._curfew_task.done():
            self._curfew_task.cancel()
            try:
                await self._curfew_task
            except asyncio.CancelledError:
                pass
            logger.info("[磐石] 宵禁任务已停止")
        self._curfew_task = None

    def is_in_curfew(self) -> bool:
        """当前是否处于宵禁时段（供指令与面板查询）。"""
        return self._in_curfew_window()

    def is_enforcing(self) -> bool:
        """当前是否已对全体开启禁言。"""
        return self._enforcing

    async def apply_now(self) -> str:
        """配置变化后立即同步宵禁状态（不等下一轮 60s 检查）。

        解禁判定不依赖内存标记，而是看**持久化的宵禁禁言群记录**：
        插件重启后 ``_enforcing`` 会归零，若只看内存标记，一个已被全体禁言的群
        将永远没人解除（Issue #2 的残留形态）。

        Returns:
            "off"         宵禁未开启（且确实没有需要解除的群）
            "banned_now"  刚刚对全体开启禁言（当前处于宵禁时段）
            "in_window"   处于宵禁时段且已是禁言状态
            "waiting"     已开启但不在时段内，等待到点
            "lifted_now"  刚刚**确实**解除了全体禁言
            "lift_failed" 需要解除但下发失败（群可能仍在全体禁言中）
        """
        async with self._curfew_lock:
            curfew_state = await self._sync_curfew()
            # 关掉开关后若仍有群解禁失败，保持轮询直到解禁成功。
            if self._needs_polling():
                await self.start_curfew()
            else:
                await self.stop_curfew()

        # 定时公告同步启停
        try:
            if self.cfg.automate.get("announce_enable", False):
                await self.start_announce()
            else:
                await self.stop_announce()
        except Exception as e:
            logger.warning(f"[磐石] 定时公告同步失败: {e}")

        return curfew_state

    def _needs_polling(self) -> bool:
        if self.has_pending_lift() or self.cfg.automate.get("curfew_enable", False):
            return True
        overrides = getattr(self.db, "list_group_overrides", lambda: {})()
        return any(self._settings(gid).get("curfew_enable") for gid in overrides)

    async def _curfew_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(60)
                async with self._curfew_lock:
                    await self._sync_curfew()
                    if not self._needs_polling():
                        return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"[磐石] 宵禁循环异常: {e}")

    def _settings(self, group_id=None):
        return self.cfg.for_group(group_id).automate if group_id else self.cfg.automate

    def _in_curfew_window(self, group_id=None, moment=None) -> bool:
        auto = self._settings(group_id)
        if moment is None:
            moment = time.strptime(time.strftime("%H:%M"), "%H:%M")
        return bool(auto.get("curfew_enable", False)) and in_curfew_window(
            moment, auto.get("curfew_start", "23:00"), auto.get("curfew_end", "07:00")
        )

    def curfew_status(self) -> list[dict]:
        banned = set(self._banned_groups())
        pending = banned | set(self._uncertain_groups)
        rows = []
        for gid in sorted(set(self._enabled_groups) | pending | set(self._last_results)):
            cfg = self._settings(gid)
            rows.append({
                "group": gid,
                "enabled": bool(cfg.get("curfew_enable")),
                "start": cfg.get("curfew_start", "23:00"),
                "end": cfg.get("curfew_end", "07:00"),
                "pending_lift": gid in pending and not self._in_curfew_window(gid),
                "result": self._last_results.get(gid, "全体禁言中" if gid in banned else "尚无下发记录"),
            })
        return rows

    async def _send_whole_ban(self, group_id: str, enable: bool) -> bool:
        sender = getattr(self, "_notice_sender", None)
        if sender is None:
            logger.warning("[磐石] 宵禁未绑定发送器，无法下发全体禁言")
            return False
        try:
            return bool(await sender(group_id, enable))
        except Exception as e:
            logger.warning(f"[磐石] 宵禁操作群 {group_id} 失败: {e}")
            return False

    async def _sync_curfew(self) -> str:
        """按群对齐应有状态。当前列表只影响新增禁言，不能抹去解禁责任。"""
        known = set(self._banned_groups())
        uncertain = set(self._uncertain_groups)
        previous = known | uncertain
        visible = set(await self._current_groups()) if self._needs_polling() else set()
        moment = time.strptime(time.strftime("%H:%M"), "%H:%M")
        active = {gid for gid in visible | previous if self._in_curfew_window(gid, moment)}
        to_lift = previous - active
        failed = False
        for gid in sorted(to_lift):
            if await self._send_whole_ban(gid, False):
                known.discard(gid)
                uncertain.discard(gid)
                self._last_results[gid] = "已解禁"
            else:
                self._last_results[gid] = "解禁失败，将重试"
                failed = True

        for gid in sorted((visible & active) - known):
            if await self._send_whole_ban(gid, True):
                known.add(gid)
                uncertain.discard(gid)
                self._last_results[gid] = "已开启全体禁言"
            else:
                uncertain.add(gid)
                self._last_results[gid] = "禁言未确认，将重试"

        self._uncertain_groups = sorted(uncertain)
        if known != set(self._banned_groups()):
            self._remember_banned(sorted(known))
        self._enforcing = bool(known & active)
        if failed:
            logger.warning("[磐石] 宵禁解禁未全部成功，下一轮继续重试")
            return "lift_failed"
        if self._enforcing:
            return "banned_now"
        if to_lift:
            return "lifted_now"
        if active:
            return "in_window"
        return "waiting" if self._needs_polling() else "off"

    # ---------- 定时公告 ----------
    async def start_announce(self) -> None:
        if self._announce_task and not self._announce_task.done():
            return
        self._announce_task = asyncio.create_task(self._announce_loop())
        logger.info("[磐石] 定时公告任务已启动")

    async def stop_announce(self) -> None:
        if self._announce_task and not self._announce_task.done():
            self._announce_task.cancel()
            try:
                await self._announce_task
            except asyncio.CancelledError:
                pass
            logger.info("[磐石] 定时公告任务已停止")
        self._announce_task = None

    async def _announce_loop(self) -> None:
        """定时把公告内容发到所有纳管群。"""
        while True:
            try:
                await asyncio.sleep(60)
                if not self.cfg.automate.get("announce_enable", False):
                    continue
                content = str(
                    self.cfg.automate.get("announce_content", "") or ""
                ).strip()
                if not content:
                    continue
                try:
                    interval_min = max(
                        10, int(self.cfg.automate.get("announce_interval_minutes", 360))
                    )
                except (TypeError, ValueError):
                    interval_min = 360
                now = time.time()
                if self._announce_last and (now - self._announce_last) < interval_min * 60:
                    continue
                sender = self._announce_sender
                if sender is None:
                    continue
                groups = await self._current_groups()
                ok = 0
                for gid in groups:
                    try:
                        await sender(gid, content)
                        ok += 1
                    except Exception as e:
                        logger.warning(f"[磐石] 定时公告发送到群 {gid} 失败: {e}")
                self._announce_last = now
                if ok:
                    logger.info(f"[磐石] 定时公告已发送到 {ok} 个群")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"[磐石] 定时公告循环异常: {e}")
