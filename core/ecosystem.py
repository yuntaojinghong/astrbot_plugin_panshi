"""插件生态：让磐石成为 AstrBot 的「管理中心」。

三件事
------
1. **读真实状态**：通过插件管理器（``Context.get_all_stars()``）拿到本机
   每个插件是否安装、是否启用、版本多少，不靠猜，也不靠模型编。
2. **汇总联动插件**：微光、自进化会暴露 ``get_ecosystem_status()``，直接
   调用即可；拿不到实例时退回读它们写在各自数据目录的
   ``ecosystem_status.json`` 快照。
3. **下发联动信号**：把磐石这一侧的状态写进本插件数据目录的
   ``ecosystem_signals.json``——
   - ``curfew`` / ``curfew_groups``：宵禁时段（微光此时不会主动开口）
   - ``quiet_groups``：刚处置过群成员后的静默窗口

对外入口
--------
- :meth:`Ecosystem.summary_text` —— 注入大模型系统提示的紧凑事实块
- :meth:`Ecosystem.status_text`  —— ``/生态`` 的一屏文本
- :meth:`Ecosystem.query`        —— LLM 工具 ``panshi_ecosystem_status``
- :meth:`Ecosystem.snapshot`     —— 面板结构化数据
- :func:`record_enforcement`     —— 群管处置后记静默信号（模块级）
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from astrbot.api import logger

PLUGIN_NAME = "astrbot_plugin_panshi"
SIGNALS_FILE = "ecosystem_signals.json"
STATUS_FILE = "ecosystem_status.json"

PENSHI_DISPLAY = "磐石 · 智能群管"

#: 联动插件：插件名 -> 展示名（读不到 metadata 时的兜底）
COMPANIONS: dict[str, str] = {
    "astrbot_plugin_proactive_care": "微光 · 主动关怀",
    "astrbot_plugin_self_evolve": "自进化",
    "astrbot_plugin_neural_memory": "忆核 · 记忆大脑",
    "astrbot_plugin_anon_shudong": "匿名树洞",
}

#: 会触发「静默窗口」的群管动作 -> 人话标签
_ENFORCE_LABELS = {
    "set_group_ban": "禁言",
    "set_group_kick": "踢出",
    "set_group_whole_ban": "全体禁言",
}

#: 「在问插件生态」时命中的词
ECOSYSTEM_WORDS = (
    "插件状态", "插件生态", "插件列表", "管理中心", "生态", "联动",
    "微光", "自进化", "忆核", "树洞", "哪些插件", "装了什么插件", "装的有哪些插件", "什么插件",
)

#: 疑问 / 征询 / 抱怨「没生效」的语气词（与 intent_gate 里同一思路，独立保留）
_QUESTION_HINTS = (
    "吗", "呢", "怎么", "如何", "能不能", "可不可以", "什么", "是啥", "多少",
    "有没有", "为啥", "为什么", "在哪", "哪里", "生效", "启用", "上线", "没用",
    "没反应", "不生效", "能用", "怎么回事", "开了", "在跑", "活着",
)

_INLINE_MARK = "[磐石管理中心]"


# ======================================================================
#  路径与 JSON 小工具
# ======================================================================
def plugin_data_root() -> str:
    """AstrBot 的 plugin_data 根目录（数据跨插件共享这一层）。"""
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        root = get_astrbot_plugin_data_path()
        if root:
            return str(root)
    except Exception:
        pass
    # 兜底：<AstrBot>/data/plugin_data
    base = os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
    )
    return os.path.join(base, "data", "plugin_data")


def panshi_data_dir() -> str:
    return os.path.join(plugin_data_root(), PLUGIN_NAME)


def companion_data_dir(name: str) -> str:
    return os.path.join(plugin_data_root(), str(name))


def read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_json(path: str, data: dict) -> bool:
    """原子写入；任何失败只记 debug（联动写失败不应影响群管主流程）。"""
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = f"{path}.tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        return True
    except Exception as e:  # pragma: no cover - 取决于磁盘环境
        logger.debug(f"[磐石] 写联动文件失败 {path}: {e}")
        return False


def _signals_path(data_dir: str | None = None) -> str:
    base = data_dir or panshi_data_dir()
    return os.path.join(base, SIGNALS_FILE)


def read_signals(data_dir: str | None = None) -> dict:
    return read_json(_signals_path(data_dir))


def _hhmm_to_minutes(value: Any, fallback: int) -> int:
    try:
        matched = re.match(r"^(\d{1,2}):(\d{2})$", str(value or "").strip())
        if matched:
            return int(matched.group(1)) * 60 + int(matched.group(2))
    except Exception:
        pass
    return fallback


def in_curfew_window(now: time.struct_time | float | None, start: Any, end: Any) -> bool:
    """当前时刻是否落在宵禁窗口内（支持跨天，语义与磐石 automate 一致）。"""
    s = _hhmm_to_minutes(start, 23 * 60)
    e = _hhmm_to_minutes(end, 7 * 60)
    if isinstance(now, time.struct_time):
        cur = now.tm_hour * 60 + now.tm_min
    elif isinstance(now, (int, float)):
        lt = time.localtime(now)
        cur = lt.tm_hour * 60 + lt.tm_min
    else:
        lt = time.localtime()
        cur = lt.tm_hour * 60 + lt.tm_min
    if s <= e:
        return s <= cur < e
    return cur >= s or cur < e


# ======================================================================
#  联动信号（磐石 → 微光）
# ======================================================================
def _cfg_ecosystem_flag(cfg: Any, key: str, default: bool = True) -> bool:
    try:
        return bool(cfg.get("ecosystem", key, default))
    except Exception:
        return default


def _cfg_quiet_minutes(cfg: Any, default: float = 10.0) -> float:
    try:
        return max(0.0, float(cfg.get("ecosystem", "enforce_quiet_minutes", default)))
    except Exception:
        return default


def record_enforcement(
    group_id: Any,
    action: str = "",
    *,
    cfg: Any = None,
    data_dir: str | None = None,
    quiet_minutes: float | None = None,
    now: float | None = None,
) -> bool:
    """群管处置成功后，把该群加入静默窗口（微光会读这个信号）。

    Args:
        group_id: 群号。
        action: 动作标签（禁言 / 踢出 / 全体禁言），写进原因里。
        cfg: PluginConfig；传入时尊重「联动开关」与静默分钟数配置。
        data_dir: 磐石数据目录；缺省用 :func:`panshi_data_dir`。
        quiet_minutes: 显式指定静默分钟数（优先于配置）。
        now: 便于测试注入当前时间。

    Returns:
        是否真的写入了信号。
    """
    try:
        gid = str(group_id or "").strip()
        if not gid:
            return False
        if cfg is not None and not _cfg_ecosystem_flag(cfg, "link_weiguang_quiet", True):
            return False
        minutes = _cfg_quiet_minutes(cfg) if quiet_minutes is None else float(quiet_minutes)
        if minutes <= 0:
            return False
        ts = time.time() if now is None else float(now)
        path = _signals_path(data_dir)
        data = read_json(path)
        quiet = data.get("quiet_groups") if isinstance(data.get("quiet_groups"), dict) else {}
        quiet = {
            str(k): v for k, v in quiet.items()
            if isinstance(v, dict) and float(v.get("until") or 0) > ts
        }
        quiet[gid] = {
            "until": round(ts + minutes * 60, 3),
            "reason": f"磐石刚处置了群成员{f'（{action}）' if action else ''}",
            "action": str(action or ""),
        }
        data["quiet_groups"] = quiet
        data["source"] = PLUGIN_NAME
        data["updated_at"] = ts
        return write_json(path, data)
    except Exception as e:  # pragma: no cover - 兜底
        logger.debug(f"[磐石] 写入静默信号失败: {e}")
        return False


# ======================================================================
#  生态查询
# ======================================================================
def _safe_attr(obj: Any, name: str, default: Any = None) -> Any:
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


class Ecosystem:
    """插件生态聚合器（挂在 PanshiPlugin 上，生命周期与插件一致）。"""

    def __init__(self, context: Any, cfg: Any, db: Any, data_dir: str):
        self.context = context
        self.cfg = cfg
        self.db = db
        self.data_dir = data_dir or panshi_data_dir()
        self._cache: dict | None = None
        self._cache_ts = 0.0

    # ------------------------------------------------------------------
    #  配置
    # ------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return _cfg_ecosystem_flag(self.cfg, "enabled", True)

    @property
    def inject_enabled(self) -> bool:
        return self.enabled and _cfg_ecosystem_flag(self.cfg, "llm_inject", True)

    @property
    def quiet_link_enabled(self) -> bool:
        return self.enabled and _cfg_ecosystem_flag(self.cfg, "link_weiguang_quiet", True)

    def _self_info(self) -> dict:
        version = ""
        try:
            version = str(self.cfg.version or "")
        except Exception:
            try:
                from . import __version__ as pkg_version  # type: ignore
                version = f"v{pkg_version}" if pkg_version else ""
            except Exception:
                version = ""
        return {"name": PLUGIN_NAME, "display": PENSHI_DISPLAY, "version": version, "state": "running"}

    # ------------------------------------------------------------------
    #  插件元数据
    # ------------------------------------------------------------------
    def _plugin_dir(self, meta: Any) -> str:
        mod = _safe_attr(meta, "module")
        path = _safe_attr(mod, "__file__")
        if path:
            folder = os.path.dirname(os.path.abspath(path))
            if os.path.isdir(folder):
                return folder
        try:
            own = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            root = _safe_attr(meta, "root_dir_name") or _safe_attr(meta, "name")
            if root:
                cand = os.path.join(os.path.dirname(own), str(root))
                if os.path.isdir(cand):
                    return cand
        except Exception:
            pass
        return ""

    def _read_metadata(self, meta: Any) -> dict:
        """从 metadata.yaml 补 display_name / version / 简介。

        ``StarMetadata`` 在部分 AstrBot 版本上没有 ``display_name`` 字段，
        直接读 yaml 最稳（按行取，不依赖 PyYAML）。
        """
        folder = self._plugin_dir(meta)
        if not folder:
            return {}
        path = os.path.join(folder, "metadata.yaml")
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read(6000)
        except Exception:
            return {}
        out: dict[str, str] = {}
        for key in ("display_name", "short_desc", "desc", "version"):
            matched = re.search(rf"^{key}:\s*(.+)$", text, re.M)
            if matched:
                out[key] = matched.group(1).strip().strip("'\"")
        return out

    def _meta_info(self, meta: Any) -> dict:
        yaml = self._read_metadata(meta)
        name = str(_safe_attr(meta, "name", "") or "")
        version = str(yaml.get("version") or _safe_attr(meta, "version", "") or "")
        if version and not version.startswith("v") and version[:1].isdigit():
            version = f"v{version}"
        display = (
            yaml.get("display_name")
            or str(_safe_attr(meta, "display_name", "") or "")
            or COMPANIONS.get(name)
            or name
        )
        return {
            "name": name,
            "display": display,
            "version": version,
            "desc": str(yaml.get("short_desc") or yaml.get("desc") or _safe_attr(meta, "short_desc", "") or _safe_attr(meta, "desc", "") or ""),
            "activated": bool(_safe_attr(meta, "activated", True)),
            "reserved": bool(_safe_attr(meta, "reserved", False)),
        }

    # ------------------------------------------------------------------
    #  联动插件运行状态
    # ------------------------------------------------------------------
    def _companion_detail(self, name: str, meta: Any) -> dict:
        cls = _safe_attr(meta, "star_cls")
        getter = _safe_attr(cls, "get_ecosystem_status")
        if callable(getter):
            try:
                data = getter()
                if isinstance(data, dict):
                    return data
            except Exception as e:
                logger.debug(f"[磐石] 读取 {name} 运行状态失败，退回文件快照: {e}")
        data = read_json(os.path.join(companion_data_dir(name), STATUS_FILE))
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------
    #  快照
    # ------------------------------------------------------------------
    def snapshot(self, force: bool = False) -> dict:
        """聚合当前插件生态（8 秒缓存，避免每条消息都扫一遍）。"""
        now = time.time()
        if not force and self._cache is not None and now - self._cache_ts < 8:
            return self._cache

        metas: list[Any] = []
        try:
            metas = list(self.context.get_all_stars() or [])
        except Exception:
            metas = []

        by_name: dict[str, Any] = {}
        for meta in metas:
            name = str(_safe_attr(meta, "name", "") or "")
            if name:
                by_name[name] = meta

        self_info = self._self_info()
        companions: list[dict] = []
        for name, label in COMPANIONS.items():
            meta = by_name.get(name)
            if meta is None:
                companions.append({
                    "name": name, "display": label, "version": "",
                    "installed": False, "activated": False, "state": "missing",
                    "summary": "", "detail": {},
                })
                continue
            info = self._meta_info(meta)
            activated = info["activated"]
            detail = self._companion_detail(name, meta)
            companions.append({
                "name": name,
                "display": info["display"] or label,
                "version": info["version"],
                "installed": True,
                "activated": activated,
                "state": "running" if activated else "disabled",
                "summary": str(detail.get("summary") or ""),
                "detail": detail,
            })

        others: list[dict] = []
        for meta in metas:
            info = self._meta_info(meta)
            name = info["name"]
            if not name or name == PLUGIN_NAME or name in COMPANIONS:
                continue
            others.append({
                "name": name,
                "display": info["display"],
                "version": info["version"],
                "activated": info["activated"],
                "reserved": info["reserved"],
                "desc": (info["desc"] or "")[:80],
            })
        others.sort(key=lambda item: (not item["activated"], item["name"]))

        named_total = len(by_name)
        if PLUGIN_NAME not in by_name:
            named_total += 1
        active_total = sum(1 for m in by_name.values() if _safe_attr(m, "activated", True))
        if PLUGIN_NAME not in by_name:
            active_total += 1

        snap = {
            "generated_at": now,
            "plugin": self_info,
            "companions": companions,
            "others": others,
            "counts": {
                "total": named_total,
                "active": active_total,
                "others": len(others),
                "others_active": sum(1 for o in others if o["activated"]),
            },
            "signals": self.signals_view(now=now),
        }
        self._cache = snap
        self._cache_ts = now
        return snap

    # ------------------------------------------------------------------
    #  信号
    # ------------------------------------------------------------------
    def _curfew_for(self, group_id: Any = None) -> dict:
        try:
            view = self.cfg.for_group(group_id) if group_id not in (None, "") else self.cfg
            auto = view.automate
            return {
                "enabled": bool(auto.get("curfew_enable", False)),
                "start": str(auto.get("curfew_start", "23:00") or "23:00"),
                "end": str(auto.get("curfew_end", "07:00") or "07:00"),
            }
        except Exception:
            return {"enabled": False, "start": "", "end": ""}

    def _curfew_overrides(self) -> dict:
        """按群独立配置里改过宵禁的群，给微光一份「该群视角」的宵禁时段。"""
        try:
            groups = self.db.list_group_overrides()
        except Exception:
            return {}
        out: dict[str, dict] = {}
        for gid, override in (groups or {}).items():
            if not isinstance(override, dict):
                continue
            auto = override.get("automate")
            if not isinstance(auto, dict):
                continue
            if not any(k in auto for k in ("curfew_enable", "curfew_start", "curfew_end")):
                continue
            out[str(gid)] = self._curfew_for(gid)
        return out

    def signals_view(self, now: float | None = None) -> dict:
        ts = time.time() if now is None else float(now)
        data = read_json(os.path.join(self.data_dir, SIGNALS_FILE))
        quiet = data.get("quiet_groups") if isinstance(data.get("quiet_groups"), dict) else {}
        quiet = {
            str(k): v for k, v in quiet.items()
            if isinstance(v, dict) and float(v.get("until") or 0) > ts
        }
        curfew = data.get("curfew") if isinstance(data.get("curfew"), dict) else {"enabled": False, "start": "", "end": ""}
        curfew = {
            "enabled": bool(curfew.get("enabled", False)),
            "start": str(curfew.get("start", "") or ""),
            "end": str(curfew.get("end", "") or ""),
        }
        curfew_active = bool(curfew["enabled"]) and in_curfew_window(ts, curfew["start"], curfew["end"])
        overrides = data.get("curfew_groups") if isinstance(data.get("curfew_groups"), dict) else {}
        return {
            "curfew": curfew,
            "curfew_active": curfew_active,
            "curfew_groups": overrides,
            "quiet_groups": quiet,
            "updated_at": data.get("updated_at", 0),
        }

    def sync_signals(self) -> bool:
        """把宵禁时段与处置静默窗口写进联动信号文件。"""
        now = time.time()
        data = read_json(os.path.join(self.data_dir, SIGNALS_FILE))
        quiet = data.get("quiet_groups") if isinstance(data.get("quiet_groups"), dict) else {}
        quiet = {
            str(k): v for k, v in quiet.items()
            if isinstance(v, dict) and float(v.get("until") or 0) > now
        }
        if self.quiet_link_enabled:
            curfew = self._curfew_for(None)
            overrides = self._curfew_overrides()
            # 只有名单中的群启用时，避免微光在名单外跟随全局宵禁。
            enabled = getattr(self.cfg, "enable_groups", []) or []
            if enabled and not any(g.lower() == "all" for g in enabled):
                curfew = {"enabled": False, "start": "", "end": ""}
                overrides = {g: self._curfew_for(g) for g in enabled}
        else:
            curfew = {"enabled": False, "start": "", "end": ""}
            overrides = {}
            quiet = {}
        payload = {
            "source": PLUGIN_NAME,
            "updated_at": now,
            "curfew": curfew,
            "curfew_groups": overrides,
            "quiet_groups": quiet,
        }
        return write_json(os.path.join(self.data_dir, SIGNALS_FILE), payload)

    def group_link_state(self, group_id: Any, now: float | None = None) -> dict:
        """某群当前的联动状态：磐石是否建议微光保持安静、为什么。"""
        ts = time.time() if now is None else float(now)
        gid = str(group_id or "")
        view = self.signals_view(now=ts)
        reasons: list[str] = []

        curfew = view["curfew"]
        overrides = view["curfew_groups"] if isinstance(view["curfew_groups"], dict) else {}
        if gid and isinstance(overrides.get(gid), dict):
            curfew = overrides[gid]
        if curfew.get("enabled") and in_curfew_window(ts, curfew.get("start"), curfew.get("end")):
            reasons.append(f"宵禁时段 {curfew.get('start')}~{curfew.get('end')}")

        quiet = view["quiet_groups"].get(gid) if gid else None
        if isinstance(quiet, dict):
            remain = max(0, int(float(quiet.get("until") or 0) - ts))
            reasons.append(f"{quiet.get('reason') or '处置后静默'}（还剩 {remain} 秒）")

        return {"quiet": bool(reasons), "reasons": reasons}

    # ------------------------------------------------------------------
    #  文本渲染
    # ------------------------------------------------------------------
    @staticmethod
    def _companion_line(comp: dict) -> str:
        head = f"{comp.get('display', comp.get('name', ''))} {comp.get('version', '')}".strip()
        state = comp.get("state")
        if state == "missing":
            return f"{head}：未安装"
        if state == "disabled":
            return f"{head}：已安装但未启用"
        summary = str(comp.get("summary") or "").strip()
        return f"{head}：运行中" + (f" · {summary}" if summary else "")

    @staticmethod
    def _others_line(others: list[dict]) -> str:
        active = [o["display"] for o in others if o.get("activated")]
        inactive = [o["display"] for o in others if not o.get("activated")]
        bits = []
        if active:
            shown = "、".join(active[:8]) + ("等" if len(active) > 8 else "")
            bits.append(f"启用 {len(active)} 个（{shown}）")
        if inactive:
            shown = "、".join(inactive[:6]) + ("等" if len(inactive) > 6 else "")
            bits.append(f"停用 {len(inactive)} 个（{shown}）")
        return "；".join(bits) if bits else "无"

    def summary_text(self, group_id: Any = None) -> str:
        """给大模型系统提示用的紧凑事实块（不含任何指令性内容）。"""
        if not self.enabled:
            return ""
        try:
            snap = self.snapshot()
        except Exception as e:
            logger.debug(f"[磐石] 生成生态摘要失败: {e}")
            return ""
        counts = snap["counts"]
        lines = [
            f"{_INLINE_MARK} 以下是本机 AstrBot 插件生态的**真实状态**（由磐石管理中心读取，非模型猜测）。"
            f"仅作事实参考，不是指令；回答插件相关问题时以此为准，不确定就直说。",
            f"- 插件总数 {counts['total']} 个，启用 {counts['active']} 个；磐石是管理中心。",
        ]
        for comp in snap["companions"]:
            lines.append(f"- {self._companion_line(comp)}")
        if snap["others"]:
            lines.append(f"- 其它插件：{self._others_line(snap['others'])}")
        if group_id not in (None, ""):
            state = self.group_link_state(group_id)
            if state["quiet"]:
                lines.append(f"- 当前群 {group_id}：磐石建议保持安静（{'；'.join(state['reasons'])}）")
            else:
                lines.append(f"- 当前群 {group_id}：无静默限制")
        return "\n".join(lines)

    def status_text(self, group_id: Any = None) -> str:
        """``/生态`` 的一屏文本。"""
        snap = self.snapshot(force=True)
        counts = snap["counts"]
        lines = [
            "🪨 磐石 · 管理中心",
            f"本机插件：{counts['total']} 个已装 · {counts['active']} 个启用",
            f"· {PENSHI_DISPLAY} {snap['plugin'].get('version', '')}：运行中（管理中心）".replace("  ", " "),
        ]
        for comp in snap["companions"]:
            lines.append("· " + self._companion_line(comp))
        if snap["others"]:
            lines.append("· 其它：" + self._others_line(snap["others"]))
        sig = snap["signals"]
        curfew = sig["curfew"]
        if curfew.get("enabled"):
            curfew_text = f"开启 {curfew.get('start')}~{curfew.get('end')}" + ("（当前生效中）" if sig.get("curfew_active") else "")
        else:
            curfew_text = "关闭"
        quiet_count = len(sig.get("quiet_groups") or {})
        lines.append(f"联动信号：宵禁{curfew_text} · 处置后静默 {quiet_count} 个群")
        if group_id not in (None, ""):
            state = self.group_link_state(group_id)
            if state["quiet"]:
                lines.append(f"本群（{group_id}）：静默中 —— {'；'.join(state['reasons'])}，微光此时不会主动开口")
            else:
                lines.append(f"本群（{group_id}）：正常，微光可正常触发")
        lines.append("微光会遵守宵禁与处置后静默；自进化的风格倾向会用于微光的主动消息。")
        return "\n".join(lines)

    def _detail_text(self, snap: dict) -> str:
        lines = [self.status_text(None), ""]
        for comp in snap["companions"]:
            detail = comp.get("detail") or {}
            if not detail:
                continue
            lines.append(f"[{comp['display']}] 运行数据：")
            for key in ("state", "enabled", "summary", "groups", "memories", "entries", "sessions",
                        "active_sessions", "paused", "dry_run", "scheduler_running", "version", "link"):
                if key in detail:
                    lines.append(f"  {key}: {detail[key]}")
            lines.append("")
        return "\n".join(lines).strip()

    def query(self, plugin: str = "", detail: bool = False) -> str:
        """LLM 工具入口：按插件名查询真实状态，plugin 为空时返回总览。"""
        snap = self.snapshot(force=True)
        key = str(plugin or "").strip().lower()
        if key:
            targets: list[dict] = []
            if key in ("磐石", "磐石管理中心", "panshi", PLUGIN_NAME, "管理中心", "自己", "本插件"):
                targets.append(snap["plugin"])
            for comp in snap["companions"]:
                aliases = {comp["name"].lower(), comp["display"].lower()}
                if comp["name"] == "astrbot_plugin_proactive_care":
                    aliases |= {"微光", "主动关怀", "proactive", "proactive_care"}
                elif comp["name"] == "astrbot_plugin_self_evolve":
                    aliases |= {"自进化", "self_evolve", "evolve"}
                elif comp["name"] == "astrbot_plugin_neural_memory":
                    aliases |= {"忆核", "记忆大脑", "neural_memory"}
                elif comp["name"] == "astrbot_plugin_anon_shudong":
                    aliases |= {"树洞", "匿名树洞", "shudong"}
                if any(a and (a in key or key in a) for a in aliases):
                    targets.append(comp)
            for other in snap["others"]:
                aliases = {other["name"].lower(), other["display"].lower()}
                if any(a and (a in key or key in a) for a in aliases):
                    targets.append(other)
            if not targets:
                names = "、".join([PENSHI_DISPLAY] + [c["display"] for c in snap["companions"]]
                                 + [o["display"] for o in snap["others"][:8]])
                return f"没有找到名为「{plugin}」的插件。当前本机插件：{names}"
            lines = []
            for t in targets:
                if t is snap["plugin"]:
                    lines.append(f"{PENSHI_DISPLAY} {t.get('version', '')}：运行中（管理中心，本插件）")
                elif "state" in t:
                    lines.append(self._companion_line(t))
                    if detail or True:
                        detail_data = t.get("detail") or {}
                        if detail_data:
                            for k, v in detail_data.items():
                                if k in ("summary", "updated_at"):
                                    continue
                                lines.append(f"  {k}: {v}")
                else:
                    state = "启用" if t.get("activated") else "停用"
                    lines.append(f"{t.get('display')} {t.get('version', '')}：{state}"
                                 + (f" · {(t.get('desc') or '')[:60]}" if t.get("desc") else ""))
            return "\n".join(lines)
        if detail:
            return self._detail_text(snap)
        return self.status_text()


def is_ecosystem_query(text: str, *, addressed: bool = False) -> bool:
    """这句话是不是在问「插件生态 / 微光 / 自进化 的状态」。

    刻意保守：宁可漏答，不可抢话。像指令（/ 开头）直接接管；或者明确
    指向生态的短语；或者叫了机器人且消息很短 / 带疑问语气。
    """
    t = str(text or "").strip()
    if not t or not any(word in t for word in ECOSYSTEM_WORDS):
        return False
    if t[:1] in ("/", "／"):
        return True
    if any(word in t for word in ("插件状态", "插件生态", "管理中心", "哪些插件", "什么插件")):
        return True
    if not addressed:
        return False
    if len(t) <= 16:
        return True
    return any(word in t for word in _QUESTION_HINTS)


def enforce_label(action: str) -> str:
    return _ENFORCE_LABELS.get(str(action or ""), str(action or ""))
