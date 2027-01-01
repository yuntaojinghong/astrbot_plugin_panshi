"""只读查询与按群订阅。投递普通群消息，绝不使用发布公告接口。"""
from __future__ import annotations

import asyncio
import json
import math
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import getproxies, proxy_bypass

from astrbot.api import logger

from .festivals import countdown

BJ = timezone(timedelta(hours=8))
EEW = "https://api.wolfx.jp/cenc_eew.json"
SOCKET = "wss://ws-api.wolfx.jp/cenc_eew"
LIST = "https://api.wolfx.jp/cenc_eqlist.json"
GEO = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER = "https://api.open-meteo.com/v1/forecast"
SOURCE = "中国地震台网 · Wolfx 转发，可能延迟或遗漏，请以官方预警为准。"
CODES = {0:"晴", 1:"晴间多云", 2:"多云", 3:"阴", 45:"雾", 48:"雾凇", 51:"小毛毛雨",
         53:"毛毛雨",55:"强毛毛雨",56:"冻毛毛雨",57:"冻毛毛雨",61:"小雨",63:"中雨",65:"大雨",
         66:"冻雨",67:"冻雨",71:"小雪",73:"中雪",75:"大雪",77:"雪粒",80:"阵雨",81:"阵雨",
         82:"强阵雨",85:"阵雪",86:"强阵雪",95:"雷雨",96:"雷雨伴冰雹",99:"雷雨伴冰雹"}


class QueryError(Exception):
    pass


def now_bj():
    return datetime.now(BJ)


def clean(value):
    return re.sub(r"[\x00-\x1f\[\]]", "", str(value or "")).strip()[:60]


def number(value, lo, hi):
    if isinstance(value, bool):
        raise ValueError()
    n = float(value)
    if not math.isfinite(n) or not lo <= n <= hi:
        raise ValueError()
    return n


def local_time(value):
    return datetime.strptime(str(value).replace("/", "-"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJ)


def regions(cfg):
    words = cfg.get("eew_regions", [])
    if isinstance(words, str):
        words = re.split(r"[,，;；\n]", words)
    return [str(w).strip() for w in words if len(str(w).strip()) >= 2] if isinstance(words,list) else []


def subscribed(cfg):
    return cfg.get("eew_enabled") is True and bool(regions(cfg))


def parse_warning(row, now):
    """Reject replayed, test, future and malformed packets before fan-out."""
    try:
        if not isinstance(row, dict) or row.get("type","cenc_eew") != "cenc_eew":
            return None
        if any(row.get(k) for k in ("isTest","IsTest","Test","IsCancel","isCancel","cancel","training")):
            return None
        t, origin = local_time(row["ReportTime"]), local_time(row["OriginTime"])
        if not (0 <= (now-t).total_seconds() <= 45 and 0 <= (t-origin).total_seconds() <= 120
                and (now-origin).total_seconds() <= 90):
            return None
        loc = clean(row["HypoCenter"])
        event = str(row["EventID"])
        if not loc or re.search("测试|模拟|演练|取消|test|drill",loc,re.I) or not re.fullmatch(r"[0-9A-Za-z._-]{4,60}",event):
            return None
        magnitude = number(row["Magnitude"], .1, 10)
        seq = int(number(row["ReportNum"],1,999))
        return event, t, loc, magnitude, (
            f"⚠️ 地震预警转发 · 第 {seq} 报\n{loc}　预估 M{magnitude:.1f}\n"
            f"发震 {origin:%m-%d %H:%M:%S}　发布 {t:%H:%M:%S}（北京时间）\n{SOURCE}")
    except (ValueError, TypeError, KeyError):
        return None


def recent(data, area):
    if not isinstance(data, dict) or "No1" not in data:
        raise QueryError("地震信息源暂不可用，请查看官方渠道。")
    result = []
    for n in range(1, 51):
        try:
            r = data["No"+str(n)]
            location = clean(r["location"])
            if not location or area not in location:
                continue
            dt = local_time(r["time"])
            magnitude = number(r["magnitude"], 0, 10)
            label = {"automatic":"自动","reviewed":"正式"}.get(r.get("type"),"速报")
            result.append(f"{dt:%m-%d %H:%M:%S}　{location} M{magnitude:.1f}（{label}）")
            if len(result) == 3:
                break
        except (KeyError, TypeError, ValueError):
            continue
    return "地震记录 · 北京时间（非预警）\n" + ("\n".join(result) or "最近 50 条中没有匹配记录。") + "\n" + SOURCE


class Broadcast:
    def __init__(self, config, data_dir, groups, send):
        self.cfg, self.groups, self.send = config, groups, send
        self.path = Path(data_dir)/"broadcast_seen.json"
        self.seen = {}
        self.cache = {}
        self.locks = [asyncio.Lock() for _ in range(12)]
        self.jobs = []
        self.allowed = set()
        self.online = False
        self.changed = asyncio.Event()
        self.stream = None
        self.session = None
        self.cooldown = {}
        self.send_slots = asyncio.Semaphore(6)
        self.weather_slots = asyncio.Semaphore(3)
        try:
            raw = json.loads(self.path.read_text(encoding="utf8"))
            if isinstance(raw, dict):
                self.seen = {k:v for k,v in raw.items() if isinstance(v,(int,float)) and v > time.time()-172800}
        except FileNotFoundError:
            pass
        except Exception:
            logger.warning("[磐石] 上次播报状态不可读，跳过当前播报窗口")
            self.ignore_until = time.time()+180

    def options(self, gid):
        return self.cfg.for_group(gid).broadcast

    def start(self):
        if not self.jobs:
            self.jobs = [asyncio.create_task(self.schedule())]

    async def stop(self):
        jobs = self.jobs + ([self.stream] if self.stream else [])
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        self.jobs.clear()
        self.stream = None
        if self.session:
            await self.session.close()
            self.session = None

    def client(self):
        if self.session is None or self.session.closed:
            import aiohttp
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7,connect=4),
                headers={"User-Agent":"AstrBot-Panshi/1.19"},trust_env=True)
        return self.session

    async def fetch(self, url, params=None, ttl=5):
        key = (url,tuple(sorted((params or {}).items())))
        async with self.locks[hash(key) % len(self.locks)]:
            now = time.monotonic()
            expiry, cached = self.cache.get(key, (0,None))
            if expiry > now:
                if cached is None:
                    raise QueryError("数据服务暂不可用，请稍后再试。")
                return cached
            if len(self.cache) >= 256:
                self.cache.pop(next(iter(self.cache)))
            try:
                async with self.client().get(url, params=params, allow_redirects=False) as resp:
                    if resp.status != 200:
                        raise ValueError("http")
                    payload = bytearray()
                    async for chunk in resp.content.iter_chunked(32768):
                        payload.extend(chunk)
                        if len(payload)>524288:
                            raise ValueError("oversize")
                    obj = json.loads(payload)
                    if not isinstance(obj, dict):
                        raise ValueError("schema")
                self.cache[key] = (now+ttl,obj)
                return obj
            except Exception as exc:
                self.cache[key] = (now+6,None)
                logger.warning("[磐石] 播报数据源不可用 %s (%s)", url.split("/")[2],type(exc).__name__)
                raise QueryError("数据服务暂不可用，请稍后再试。") from None

    async def weather(self, place):
        place = str(place or "").strip()
        if not place:
            raise QueryError("请指定城市，例如 /天气 成都。管理员可在「节日、天气与地震播报」中设置默认城市。")
        pair = re.fullmatch(r"(-?\d{1,2}(?:\.\d+)?)\s*[,，]\s*(-?\d{1,3}(?:\.\d+)?)",place)
        if pair:
            name = "指定坐标"
            lat, lon = pair.groups()
        elif re.fullmatch(r"[\u3400-\u9fffA-Za-z ]{2,24}",place):
            city = place[:-1] if place.endswith("市") and len(place)>2 else place
            geo = await self.fetch(GEO,dict(name=city,count=8,language="zh",countryCode="CN",format="json"),86400)
            matches = [g for g in geo.get("results",[]) if g.get("country_code")=="CN"
                       and str(g.get("name","")).rstrip("市")==city.rstrip("市")]
            if not matches:
                raise QueryError("没有匹配的中国城市，请试试地级市名或「纬度,经度」。")
            g = max(matches,key=lambda x: x.get("population",0) or 0)
            lat,lon = g["latitude"],g["longitude"]
            name = clean(g.get("admin1","")) + " " + clean(g["name"])
        else:
            raise QueryError("请输入城市名或纬度,经度。")
        params = dict(latitude=number(lat,-90,90),longitude=number(lon,-180,180),
                      current="temperature_2m,weather_code,wind_speed_10m",
                      daily="temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                      timezone="Asia/Shanghai",forecast_days=3)
        data = await self.fetch(WEATHER,params,600)
        c,d = data["current"],data["daily"]
        dt = datetime.strptime(c["time"],"%Y-%m-%dT%H:%M").replace(tzinfo=BJ)
        if not -1200 <= (now_bj()-dt).total_seconds() <= 7200:
            raise QueryError("天气数据时间异常，暂不展示过期预报。")
        result = [f"{name.strip()} · {dt:%m-%d %H:%M} 北京时间",
                  f"{CODES.get(c['weather_code'],'天气未知')} {number(c['temperature_2m'],-100,80):g}°C　风速 {number(c['wind_speed_10m'],0,500):g} km/h"]
        for i, day in enumerate(d["time"][:3]):
            low,high = (number(d["temperature_2m_"+key][i],-100,80) for key in ("min","max"))
            prob = d["precipitation_probability_max"][i]
            chance = f"　降水概率 {number(prob,0,100):g}%" if prob is not None else ""
            result.append(f"{datetime.fromisoformat(day):%m-%d}　{CODES.get(d['weather_code'][i],'天气未知')} {low:g}～{high:g}°C{chance}")
        return "\n".join(result)+"\n天气预报由 Open-Meteo.com 提供 · 地名 GeoNames"

    async def query(self, gid, action, arg=""):
        cfg = self.options(gid)
        try:
            if action == "festival":
                return countdown(now_bj().date(),cfg.get("custom_dates",[]),arg.strip())
            if action == "weather":
                # 只对外部地名查询限频，不影响定时任务和预警。
                now = time.monotonic()
                self.cooldown = {k:v for k,v in self.cooldown.items() if v > now}
                if gid in self.cooldown:
                    return "查询过于频繁，请稍后再试。"
                if arg.strip() or cfg.get("weather_city"):
                    self.cooldown[gid] = now + 3
                async with self.weather_slots:
                    return await self.weather(arg.strip() or cfg.get("weather_city"))
            if action == "quake":
                return recent(await self.fetch(LIST,ttl=35),arg.strip())
            state = "未启用"
            if subscribed(cfg):
                state = "已连接" if self.online and gid in self.allowed else "等待连接或正在重连"
                state += " · 震中 " + "、".join(map(clean,regions(cfg)))[:100] + f" · M≥{number(cfg.get('eew_min',4),0,9):g}"
            elif cfg.get("eew_enabled") is True:
                state = "未设置关注区域，不会推送"
            data = await self.fetch(EEW,ttl=3)
            live = parse_warning(data, now_bj())
            if live:
                return "本群订阅"+state+"\n"+live[-1]
            last = local_time(data["ReportTime"])
            return f"本群订阅{state}\n未取得有效的实时预警。数据源最近发布时间 {last:%Y-%m-%d %H:%M:%S}（北京时间）。\n{SOURCE}"
        except QueryError as e:
            return str(e) + (" 请以官方预警为准。" if action in ("quake","warning") else "")
        except Exception:
            return "数据暂不可用，请稍后重试。涉及地震请以官方预警为准。"

    async def deliver(self, gid, key, text, expires):
        async with self.send_slots:
            now = time.time()
            if now>expires or now<getattr(self,"ignore_until",0) or not self.cfg.group_enabled(gid):
                return
            if key in self.seen:
                return
            self.seen = {k:v for k,v in self.seen.items() if v > now-172800}
            self.seen[key] = now
            try:
                self.path.parent.mkdir(exist_ok=True,parents=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.seen),encoding="utf8")
                tmp.replace(self.path)
            except OSError:
                logger.warning("[磐石] 无法保存去重标记，已跳过本次发送")
                return
            try:
                if not await asyncio.wait_for(self.send(gid,text),8):
                    logger.warning("[磐石] 播报投递未确认，不重复发送")
            except Exception:
                logger.warning("[磐石] 播报请求未确认，不重复发送")

    async def daily(self, gid, now):
        cfg = dict(self.options(gid))
        key = f"day:{gid}:{now.date()}"
        if key in self.seen or not (cfg.get("festival_enabled") or cfg.get("weather_enabled")):
            return
        try:
            start = datetime.strptime(str(cfg.get("daily_time","08:00")),"%H:%M").time()
        except ValueError:
            return
        begin = datetime.combine(now.date(), start, BJ)
        if not 0 <= (now-begin).total_seconds() < 180:
            return
        blocks = []
        if cfg.get("festival_enabled") is True:
            blocks.append(countdown(now.date(),cfg.get("custom_dates",[])))
        if cfg.get("weather_enabled") is True and cfg.get("weather_city"):
            try:
                async with self.weather_slots:
                    blocks.append(await self.weather(cfg["weather_city"]))
            except Exception:
                logger.warning("[磐石] 跳过本次无效或过期天气")
        if blocks and self.options(gid)==cfg:
            await self.deliver(gid,key,"\n\n".join(blocks),begin.timestamp()+180)

    async def warning(self, data):
        parsed = parse_warning(data,now_bj())
        if not parsed:
            return
        event, dt, loc, mag, info = parsed
        jobs = []
        for gid in self.allowed:
            cfg = self.options(gid)
            try:
                if not subscribed(cfg) or mag < number(cfg.get("eew_min",4),0,9):
                    continue
            except (ValueError,TypeError):
                continue
            if any(w=="全国" or w in loc for w in regions(cfg)):
                jobs.append(self.deliver(gid,f"eew:{gid}:{event}",info,dt.timestamp()+45))
        if jobs:
            await asyncio.gather(*jobs)

    async def connect_stream(self):
        # aiohttp 的 WSS 不一定沿用 HTTPS 代理。保留主机的 NO_PROXY 例外。
        def proxy():
            proxies = getproxies()
            if proxy_bypass("ws-api.wolfx.jp"):
                return None
            return proxies.get("wss") or proxies.get("https")
        route = await asyncio.to_thread(proxy)
        return await self.client().ws_connect(SOCKET, heartbeat=25, max_msg_size=65536, proxy=route)

    async def listen(self):
        delay = 3
        while self.allowed:
            try:
                async with await self.connect_stream() as ws:
                    self.online = True
                    delay = 3
                    async for packet in ws:
                        if isinstance(packet.data,str) and packet.data.startswith("{"):
                            await self.warning(json.loads(packet.data))
            except Exception as exc:
                logger.warning("[磐石] 预警连接中断 (%s)，稍后重连", type(exc).__name__)
            finally:
                self.online = False
            if not self.allowed:
                return
            try:
                await self.warning(await self.fetch(EEW,ttl=3))
            except QueryError:
                pass
            await asyncio.sleep(delay)
            delay = min(12,delay*2)

    async def schedule(self):
        while True:
            self.changed.clear()
            try:
                gids = set(await self.groups())
                self.allowed = {g for g in gids if subscribed(self.options(g))}
                if self.allowed and (not self.stream or self.stream.done()):
                    self.stream = asyncio.create_task(self.listen())
                elif not self.allowed and self.stream:
                    self.stream.cancel()
                    await asyncio.gather(self.stream,return_exceptions=True)
                    self.stream = None
                now = now_bj()
                await asyncio.gather(*(self.daily(g,now) for g in gids))
            except Exception as e:
                logger.warning("[磐石] 本轮播报检查跳过 (%s)",type(e).__name__)
            try:
                await asyncio.wait_for(self.changed.wait(),30)
            except asyncio.TimeoutError:
                pass
