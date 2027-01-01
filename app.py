#!/usr/bin/env python3
"""AI employee gateway + 每日黄金资讯 (/gold).
OpenAI-compatible proxy to AMD Token Factory + OpenRouter.
Env: GATEWAY_TOKEN (required), AMD_KEY, OPENROUTER_KEY, PORT.
Routing: model names containing '/' or ending ':free' -> OpenRouter, else AMD.
Prefix 'or/' forces OpenRouter, 'amd/' forces AMD (prefix stripped).
"""
import json, os, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("GATEWAY_TOKEN", "")
UPSTREAMS = {
    "amd": ("https://developer.amd.com.cn/radeon/api/v1", os.environ.get("AMD_KEY", "")),
    "or": ("https://openrouter.ai/api/v1", os.environ.get("OPENROUTER_KEY", "")),
}

def route(model):
    if model.startswith("or/"):
        return "or", model[3:]
    if model.startswith("amd/"):
        return "amd", model[4:]
    if "/" in model or model.endswith(":free"):
        return "or", model
    return "amd", model

def call(up, path, payload=None):
    base, key = UPSTREAMS[up]
    if not key:
        return 503, {"error": {"message": f"{up} key not configured"}}
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                 "User-Agent": "Mozilla/5.0"},
        method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {"error": {"message": "upstream error"}}
    except Exception as e:
        return 502, {"error": {"message": str(e)[:200]}}


# ---------------------------------------------------------------------------
# 每日黄金资讯 (merged from gold-daily, King 2026-12-31: cloady second app
# would be billed, so the gold page lives here under /gold).
# Data: goldauprice.com public quote endpoints + Yahoo/Sina fallback.
# Brand/bank/recycle are linked estimates, labelled 测算参考.
# AI analysis uses the gateway's existing AMD_KEY (DeepSeek-V4.1-Flash).
# /gold is public (King opens it from Bark); it never echoes env secrets.
# Daily Bark push is sent by the Altare briefing app fetching /gold/api/gold.
# ---------------------------------------------------------------------------
import html, re, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
OZ = 31.1034768
DATA_DIR = Path(os.environ.get("DATA_DIR", "/tmp/gold-daily"))
GOLD_AI_BASE_URL = "https://developer.amd.com.cn/radeon/api/v1"
GOLD_AI_MODEL = os.environ.get("AI_MODEL", "DeepSeek-V4.1-Flash")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}

# Calibration coefficients for linked estimates (brand / bank / recycle),
# as published by the data source; refreshed from its homepage when possible.
DEFAULT_CAL = {"au": 786.02, "pt": 330.9, "pd": 197.06, "ag": 10.05, "date": "2026-12-22"}
BRAND_NAMES = {
    "zhoudafu": "周大福", "laofengxiang": "老凤祥", "caibai": "菜百首饰",
    "zhouliufu": "周六福", "laomiao": "老庙黄金", "zhongguo": "中国黄金",
    "chaohongji": "潮宏基", "jinzhizun": "金至尊", "xieruilin": "谢瑞麟",
    "liufu": "六福珠宝", "zhoushengsheng": "周生生",
}
BANK_NAMES = {
    "icbc": "工商银行如意金条", "ccb": "建设银行龙鼎金条",
    "abc": "农业银行传世之宝金条", "boc": "中国银行金条",
    "spdb": "浦发银行投资金条", "pingan": "平安银行和谐金条",
}
RECYCLE_NAMES = {
    "gold": "足金 999/9999 回收", "24k": "24K 金回收", "18k": "18K 金回收",
    "14k": "14K 金回收", "silver": "足银回收", "silver-925": "925 银回收",
}
DEFAULT_BRANDS = [
    ["zhoudafu", 1111, None, 980], ["laofengxiang", 1109, 550, 974],
    ["caibai", 1098, 520, 985], ["zhouliufu", 1106, 536, 980],
    ["laomiao", 1110, 516, 935], ["zhongguo", 1106, 520, 802],
    ["chaohongji", 1111, 516, 980], ["jinzhizun", 1111, 516, 980],
    ["xieruilin", 1111, None, 980], ["liufu", 1109, 516, 980],
    ["zhoushengsheng", 1108, 516, 980],
]
DEFAULT_BANKS = [["icbc", 25.77], ["ccb", 20.28], ["abc", 21.48],
                 ["boc", 20.26], ["spdb", 33.98], ["pingan", 23.28]]
DEFAULT_RECYCLE = [["gold", "au", 784], ["24k", "au", 778], ["18k", "au", 579],
                   ["14k", "au", 448], ["silver", "ag", 8.92], ["silver-925", "ag", 7.73]]

_cache: dict = {}
_cache_lock = threading.Lock()


def _cached(key: str, ttl: int, loader, max_stale: int = 1800):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = loader()
    if value is not None:
        with _cache_lock:
            _cache[key] = (now, value)
        return value
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < max_stale:
            # Serve stale briefly but back off: don't hammer a failing source.
            _cache[key] = (now - ttl + 300, hit[1])
            return hit[1]
        return None


def _get(url: str, headers: dict | None = None, timeout: int = 15) -> bytes:
    req = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _get_json(url: str, headers: dict | None = None):
    return json.loads(_get(url, headers))


# ---------------------------------------------------------------------------
# Data sources
# ---------------------------------------------------------------------------
def fetch_quotes_goldauprice() -> dict | None:
    try:
        data = _get_json("https://goldauprice.com/sinapi/quotes.php",
                         {**UA, "Referer": "https://goldauprice.com/"})
        if data.get("quotes"):
            data["source"] = "金价通 goldauprice.com"
            return data
    except Exception:
        pass
    return None


def fetch_quotes_fallback() -> dict | None:
    """Yahoo GC=F + USD/CNY and Sina AU0, shaped like the primary source."""
    quotes: dict = {}
    usdcny = None
    try:
        data = _get_json("https://query1.finance.yahoo.com/v8/finance/chart/GC=F?range=5d&interval=1d")
        meta = data["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        if price:
            quotes["gc"] = {"key": "gc", "name": "纽约黄金", "price": price,
                            "high": meta.get("regularMarketDayHigh") or price,
                            "low": meta.get("regularMarketDayLow") or price,
                            "open": prev or price, "prevClose": prev or price,
                            "change": round(price - prev, 2) if prev else 0,
                            "changePct": round((price / prev - 1) * 100, 4) if prev else 0,
                            "updatedAt": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")}
        fx = _get_json("https://query1.finance.yahoo.com/v8/finance/chart/CNY=X?range=1d&interval=1d")
        usdcny = fx["chart"]["result"][0]["meta"].get("regularMarketPrice")
    except Exception:
        pass
    try:
        raw = _get("https://hq.sinajs.cn/list=nf_AU0",
                   {**UA, "Referer": "https://finance.sina.com.cn/"}).decode("gbk", "replace")
        fields = raw.split('"')[1].split(",") if '"' in raw else []
        latest, prev_settle = float(fields[8]), float(fields[10])
        if latest > 0:
            quotes["au9999"] = {"key": "au9999", "name": "沪金主力 AU0", "price": latest,
                                "high": float(fields[3]) or latest,
                                "low": float(fields[4]) or latest,
                                "open": float(fields[2]) or latest,
                                "prevClose": prev_settle or latest,
                                "change": round(latest - prev_settle, 2),
                                "changePct": round((latest / prev_settle - 1) * 100, 4)
                                if prev_settle else 0,
                                "updatedAt": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")}
    except Exception:
        pass
    if quotes:
        return {"quotes": quotes, "usdcny": usdcny,
                "fetchedAt": datetime.now(TZ).isoformat(),
                "source": "Yahoo Finance / 新浪财经（备用源）"}
    return None


def _valid_quote(q) -> bool:
    return isinstance(q, dict) and isinstance(q.get("price"), (int, float)) and q["price"] > 0


def _load_quotes() -> dict | None:
    primary = fetch_quotes_goldauprice()
    if primary:
        primary["quotes"] = {k: v for k, v in primary["quotes"].items() if _valid_quote(v)}
        fx = primary.get("usdcny")
        if not (isinstance(fx, (int, float)) and 5 < fx < 9):
            primary["usdcny"] = None
        if primary["quotes"].get("au9999") and primary["usdcny"]:
            return primary
        fallback = fetch_quotes_fallback()
        if fallback:
            for k, v in fallback["quotes"].items():
                primary["quotes"].setdefault(k, v)
            primary["usdcny"] = primary["usdcny"] or fallback.get("usdcny")
        return primary if primary["quotes"] else fallback
    return fetch_quotes_fallback()


def fetch_quotes() -> dict | None:
    # 60s cache (< the page's 10-minute auto-refresh), so every frontend
    # pull gets fresh prices while the source is shielded from hammering.
    return _cached("quotes", 60, _load_quotes, max_stale=1800)


def fetch_kline() -> list | None:
    def load():
        try:
            data = _get_json("https://goldauprice.com/sinapi/kline.php?key=domestic",
                             {**UA, "Referer": "https://goldauprice.com/"}, )
            points = [p for p in data.get("points", []) if p.get("close", 0) > 0]
            return points[-60:] or None
        except Exception:
            return None
    return _cached("kline", 6 * 3600, load)


def fetch_calibration() -> dict:
    def load():
        try:
            page = _get("https://goldauprice.com/", UA).decode("utf-8", "replace")
            match = re.search(r"window\.__GOLD=(\{.*?\});?</script>", page, re.S)
            if match:
                cfg = json.loads(match.group(1))
                cal = cfg.get("cal") or {}
                if (all(isinstance(cal.get(k), (int, float)) and cal[k] > 0
                        for k in ("au", "pt", "pd", "ag"))
                        and isinstance(cfg.get("brands"), list) and cfg["brands"]
                        and all(isinstance(r, list) and len(r) >= 4 for r in cfg["brands"])):
                    return {"cal": cal, "brands": cfg["brands"],
                            "banks": cfg.get("banks") or DEFAULT_BANKS,
                            "recycle": cfg.get("recycle") or DEFAULT_RECYCLE}
        except Exception:
            pass
        return None
    return _cached("cal", 24 * 3600, load) or {
        "cal": DEFAULT_CAL, "brands": DEFAULT_BRANDS,
        "banks": DEFAULT_BANKS, "recycle": DEFAULT_RECYCLE}


# ---------------------------------------------------------------------------
# Derived data
# ---------------------------------------------------------------------------
def _quote_price_date(q) -> str | None:
    """Best-effort YYYY-MM-DD from a quote's updatedAt; None if unparsable."""
    raw = (q or {}).get("updatedAt")
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        ts = raw / 1000 if raw > 1e12 else raw
        try:
            return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            return None
    m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", str(raw))
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)),
                        int(m.group(3))).strftime("%Y-%m-%d")
    except ValueError:
        return None


def _market_state(quotes: dict, today: str) -> tuple[bool, str | None]:
    """Closed when the Au99.99 quote date is not today (holiday/weekend/
    pre-open): the price shown is the previous trading day's. Unparsable
    quote time never marks the market closed."""
    price_date = (_quote_price_date(quotes.get("au9999"))
                  or _quote_price_date(quotes.get("autd")))
    return (bool(price_date) and price_date != today), price_date


def _snap_market(snap: dict) -> tuple[bool, str | None]:
    if "market_closed" in snap:
        return bool(snap.get("market_closed")), snap.get("price_date")
    return _market_state(
        {"au9999": snap.get("au9999"), "autd": snap.get("autd")},
        snap.get("date") or datetime.now(TZ).strftime("%Y-%m-%d"))


def _price_date_label(price_date: str | None) -> str:
    if price_date and len(price_date) == 10:
        return f"{int(price_date[5:7])}月{int(price_date[8:10])}日"
    return "上一交易日"


def _au_title_sub(snap: dict) -> tuple[str, str]:
    closed, price_date = _snap_market(snap)
    if closed:
        return ("黄金9999 上一交易日价格",
                f"上海黄金交易所休市 · 上一交易日（{_price_date_label(price_date)}）价格 · 元/克")
    return "黄金9999 今日价格", "上海黄金交易所 · 元/克"


def _last7_note(snap: dict, count: int) -> str:
    closed, price_date = _snap_market(snap)
    if closed:
        return (f"近 {count} 个交易日收盘价，最新为上一交易日"
                f"（{_price_date_label(price_date)}）收盘，今日休市")
    return f"近 {count} 个交易日收盘价，今日为实时价"


def build_snapshot() -> dict:
    data = fetch_quotes() or {"quotes": {}, "usdcny": None, "source": "暂无数据源"}
    quotes = data.get("quotes", {})
    usdcny = data.get("usdcny")
    cal_cfg = fetch_calibration()
    cal = cal_cfg["cal"]
    au = (quotes.get("au9999") or quotes.get("autd") or {}).get("price")
    bases = {
        "au": au,
        "pt": (quotes.get("pt9995") or {}).get("price") or (
            quotes["xpt"]["price"] * usdcny / OZ if quotes.get("xpt") and usdcny else None),
        "pd": quotes["xpd"]["price"] * usdcny / OZ if quotes.get("xpd") and usdcny else None,
        "ag": quotes["agtd"]["price"] / 1000 if quotes.get("agtd") else None,
    }

    def cny(q):
        return round(q["price"] * usdcny / OZ, 2) if q and usdcny else None

    brands = []
    for slug, gold, pt, bar in cal_cfg["brands"]:
        brands.append({
            "name": BRAND_NAMES.get(slug, slug),
            "gold": round(gold * au / cal["au"]) if au else None,
            "pt": round(pt * bases["pt"] / cal["pt"]) if pt and bases["pt"] else None,
            "bar": round(bar * au / cal["au"]) if au else None,
        })
    banks = [{"name": BANK_NAMES.get(slug, slug),
              "price": round(au + premium, 2) if au else None,
              "premium": round(premium, 2)}
             for slug, premium in cal_cfg["banks"]]
    recycle = []
    for slug, base_key, ref in cal_cfg["recycle"]:
        base = bases.get(base_key)
        recycle.append({"name": RECYCLE_NAMES.get(slug, slug),
                        "price": round(ref * base / cal[base_key], 2)
                        if base and cal.get(base_key) else None})

    # History: domestic daily kline; replace/append today with live price.
    points = list(fetch_kline() or [])
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    market_closed, price_date = _market_state(quotes, today)
    if market_closed:
        # Source fabricates a bar for the closed day; drop it so the
        # trend ends at the previous trading day.
        points = [pt for pt in points if pt.get("date") != today]
    elif au:
        if points and points[-1]["date"] == today:
            last = points[-1]
            points[-1] = {**last, "close": au,
                          "high": max(last["high"], au), "low": min(last["low"], au)}
        elif datetime.now(TZ).weekday() < 5 and (not points or points[-1]["date"] < today):
            # Trading day only: never fabricate a weekend/holiday bar.
            points.append({"date": today, "open": au, "high": au, "low": au, "close": au})
    last7 = []
    for i, p in enumerate(points[-7:]):
        idx = len(points) - len(points[-7:]) + i
        prev = points[idx - 1]["close"] if idx > 0 else None
        last7.append({"date": p["date"], "close": p["close"],
                      "change": round(p["close"] - prev, 2) if prev else None})
    month_points = [p for p in points if p["date"][:7] == today[:7]]
    month = None
    if month_points and au:
        closes = [p["close"] for p in month_points]
        hi = max(max(p["high"] for p in month_points), au)
        lo = min(min(p["low"] for p in month_points), au)
        month = {"open": month_points[0]["open"], "high": hi, "low": lo,
                 "position_pct": round((au - lo) / (hi - lo) * 100) if hi > lo else 50,
                 "change": round(au - month_points[0]["open"], 2)}

    def vs(days_back: int):
        if au and len(points) > days_back:
            return round(au - points[-1 - days_back]["close"], 2)
        return None

    return {
        "date": today,
        "fetched_at": data.get("fetchedAt"),
        "source": data.get("source"),
        "usdcny": usdcny,
        "au9999": quotes.get("au9999"),
        "autd": quotes.get("autd"),
        "xau": quotes.get("xau"), "xau_cny": cny(quotes.get("xau")),
        "gc": quotes.get("gc"), "gc_cny": cny(quotes.get("gc")),
        "quotes": quotes,
        "brands": brands, "banks": banks, "recycle": recycle,
        "cal_date": cal.get("date"),
        "last7": last7, "month": month,
        "market_closed": market_closed, "price_date": price_date,
        "vs_yesterday": vs(1), "vs_week": vs(5), "vs_month": vs(22),
    }


# ---------------------------------------------------------------------------
# AI daily analysis (once per day, cached on disk)
# ---------------------------------------------------------------------------
def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_json(path: Path, payload: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


_ai_lock = threading.Lock()
_ai_fail_until = 0.0


def ai_analysis(snap: dict) -> list[str]:
    # Single-flight + failure backoff: /gold is public, so a failing AI
    # upstream must not be retried on every page view.
    global _ai_fail_until
    today = snap["date"]
    closed, price_date = _snap_market(snap)
    cache_file = DATA_DIR / "ai_analysis.json"

    def _cache_fresh(c):
        # Market-state in the key: a same-day cache written before the
        # closed/open state was known (or changed) must not be served.
        return (c.get("date") == today and c.get("lines")
                and c.get("market_closed") == closed
                and c.get("price_date") == price_date)

    cached = _load_json(cache_file)
    if _cache_fresh(cached):
        return cached["lines"]
    if time.time() < _ai_fail_until:
        return _fallback_analysis(snap)
    with _ai_lock:
        cached = _load_json(cache_file)
        if _cache_fresh(cached):
            return cached["lines"]
        if time.time() < _ai_fail_until:
            return _fallback_analysis(snap)
        lines, from_ai = _ai_analysis_fresh(snap)
        if lines and from_ai:
            _save_json(cache_file, {"date": today, "lines": lines,
                                    "market_closed": closed,
                                    "price_date": price_date})
        elif os.environ.get("AMD_KEY", "").strip():
            _ai_fail_until = time.time() + 1800
        return lines


def _fallback_analysis(snap: dict) -> list[str]:
    au = snap.get("au9999") or {}
    lines = []
    closed, price_date = _snap_market(snap)
    if au.get("price"):
        if closed:
            lines.append(f"上海黄金交易所今日休市，Au99.99 上一交易日"
                         f"（{_price_date_label(price_date)}）收报 {au['price']:.2f} 元/克，"
                         f"较前收 {au.get('change', 0):+.2f} 元（{au.get('changePct', 0):+.2f}%）。")
        else:
            lines.append(f"上海金 Au99.99 现报 {au['price']:.2f} 元/克，"
                         f"较昨收 {au.get('change', 0):+.2f} 元（{au.get('changePct', 0):+.2f}%）。")
    if snap.get("xau"):
        lines.append(f"伦敦金 {snap['xau']['price']:,.2f} 美元/盎司"
                     + (f"，折合人民币 {snap['xau_cny']:.2f} 元/克。" if snap.get("xau_cny") else "。"))
    if snap.get("month"):
        m = snap["month"]
        lines.append(f"本月区间 {m['low']:.2f}–{m['high']:.2f} 元/克，"
                     f"当前处于月内区间 {m['position_pct']}% 位置。")
    return lines or ["今日黄金数据暂缺，请稍后刷新。"]


def _ai_analysis_fresh(snap: dict) -> tuple[list[str], bool]:
    key = os.environ.get("AMD_KEY", "").strip()
    if not key:
        return _fallback_analysis(snap), False
    closed, price_date = _snap_market(snap)
    facts = {
        "日期": snap["date"],
        "上海黄金交易所状态": ("休市，以下上海金为上一交易日价格" if closed else "正常交易"),
        "上海金报价日期": price_date,
        "上海金Au9999(元/克)": snap.get("au9999"),
        "伦敦金(美元/盎司)": snap.get("xau"), "伦敦金折合人民币(元/克)": snap.get("xau_cny"),
        "纽约期金(美元/盎司)": snap.get("gc"), "纽约期金折合人民币(元/克)": snap.get("gc_cny"),
        "比昨天(元/克)": snap.get("vs_yesterday"), "比上周(元/克)": snap.get("vs_week"),
        "比上月(元/克)": snap.get("vs_month"), "本月区间": snap.get("month"),
        "近7个交易日收盘": snap.get("last7"),
        "品牌足金测算价(元/克)": {b["name"]: b["gold"] for b in snap["brands"][:5]},
    }
    payload = {
        "model": GOLD_AI_MODEL,
        "messages": [
            {"role": "system", "content":
             "你是「每日黄金资讯」的行情分析编辑，输出简体中文纯文本。只能使用用户消息中给出的数据，"
             "所有数字与输入完全一致，禁止换算、推算、自行计算涨跌幅；数据缺失直接跳过，不猜测。"
             "共5行：前4行依次为行情综述、走势解读（结合近7日与月内区间位置）、品牌测算价提示、"
             "风险提示；第5行固定写「以上为行情整理，不构成投资建议。」"
             "不预测涨跌、不给投资建议、不用情绪化词汇、不得解释涨跌原因、"
             "不得使用「受……影响/由于/推动」等因果表述；纯文本，不加标题、序号、markdown、表情。"
             "若输入标注上海黄金交易所休市，必须写明「休市，上一交易日收报…」，"
             "上海金价格不得写「今日收报/今日价格」；伦敦金与纽约期金可按其自身行情表述。"},
            {"role": "user", "content":
             ("黄金数据如下（上海黄金交易所今日休市，上海金为上一交易日价格），"
              "请按系统规则写每日行情分析：\n" if closed else
              "今日黄金数据如下，请按系统规则写每日行情分析：\n") +
             + json.dumps(facts, ensure_ascii=False)},
        ],
        "temperature": 0.3,
    }
    try:
        req = urllib.request.Request(
            GOLD_AI_BASE_URL + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {key}"},
            method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())
        text = data["choices"][0]["message"]["content"]
    except Exception:
        return _fallback_analysis(snap), False
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.、)])\s*", "", ln).strip()
             for ln in (text or "").splitlines()]
    lines = [ln[:160] for ln in lines if ln][:6]
    if closed:
        # Guard: never let a closed-day analysis claim a today price.
        lines = [re.sub(r"今日(?!休市)", "上一交易日", ln) for ln in lines]
    return (lines, True) if lines else (_fallback_analysis(snap), False)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def fmt(v, digits: int = 2) -> str:
    if v is None:
        return "--"
    return f"{v:,.{digits}f}"


def signed(v, digits: int = 2) -> str:
    if v is None:
        return "--"
    return f"{v:+,.{digits}f}"


def trend_class(v) -> str:
    if not v:
        return "flat"
    return "up" if v > 0 else "down"


def arrow(v) -> str:
    if not v:
        return "—"
    return "▲" if v > 0 else "▼"


def sparkline(points: list[dict], width: int = 640, height: int = 150) -> str:
    closes = [p["close"] for p in points]
    if len(closes) < 2:
        return '<p class="muted">暂无走势数据</p>'
    lo, hi = min(closes), max(closes)
    span = (hi - lo) or 1
    pad = 14
    xs = [pad + i * (width - 2 * pad) / (len(closes) - 1) for i in range(len(closes))]
    ys = [height - pad - (c - lo) / span * (height - 2 * pad) for c in closes]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    area = f"{pad},{height - pad} " + line + f" {width - pad},{height - pad}"
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" class="dot"/>'
                   for x, y in zip(xs, ys))
    color = "#c0392b" if closes[-1] >= closes[0] else "#1e8449"
    return (f'<svg viewBox="0 0 {width} {height}" class="spark" role="img" '
            f'aria-label="近7日走势">'
            f'<polygon points="{area}" fill="{color}" opacity="0.10"/>'
            f'<polyline points="{line}" fill="none" stroke="{color}" stroke-width="2.5"/>'
            f'{dots}</svg>'
            f'<div class="spark-labels"><span>{points[0]["date"][5:]}</span>'
            f'<span>近 {len(points)} 个交易日</span><span>{points[-1]["date"][5:]}</span></div>')


def quote_card(title: str, sub: str, q: dict | None, unit: str,
               cny: float | None = None) -> str:
    if not q:
        return (f'<section class="card"><h2>{title}</h2>'
                f'<p class="muted">数据暂缺</p></section>')
    chg, pct = q.get("change"), q.get("changePct")
    cny_line = f'<p class="sub">折合人民币 <b>{fmt(cny)}</b> 元/克</p>' if cny else ""
    return f"""
<section class="card hero">
  <div class="hero-head"><h2>{title}</h2><span class="badge">{unit}</span></div>
  <p class="sub">{sub}</p>
  <p class="big {trend_class(chg)}">{fmt(q.get('price'))}
    <span class="chg">{arrow(chg)} {signed(chg)} ({signed(pct)}%)</span></p>
  {cny_line}
  <div class="ohlc">
    <div><span>开盘</span><b>{fmt(q.get('open'))}</b></div>
    <div><span>最高</span><b class="up">{fmt(q.get('high'))}</b></div>
    <div><span>最低</span><b class="down">{fmt(q.get('low'))}</b></div>
    <div><span>昨收</span><b>{fmt(q.get('prevClose'))}</b></div>
  </div>
  <p class="muted small">更新时间：{html.escape(str(q.get('updatedAt') or ''))}</p>
</section>"""


def table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
                   for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def render_page(snap: dict, analysis: list[str]) -> str:
    now = datetime.now(TZ)
    closed, price_date = _snap_market(snap)
    au_title, au_sub = _au_title_sub(snap)
    core_title = "上一交易日核心数据 · 黄金（元/克）" if closed else "今日核心数据 · 黄金（元/克）"
    analysis_sub = ("由 DeepSeek 依据上一交易日行情数据整理（今日休市）" if closed
                    else "由 DeepSeek 依据今日行情数据整理")
    au = snap.get("au9999") or {}
    month = snap.get("month") or {}
    pos = month.get("position_pct", 0)
    analysis_html = "".join(f"<p>{html.escape(ln)}</p>" for ln in analysis)
    core_rows = [
        ["开盘", fmt(au.get("open")), "最高", f'<span class="up">{fmt(au.get("high"))}</span>'],
        ["最低", f'<span class="down">{fmt(au.get("low"))}</span>',
         "比昨天", f'<span class="{trend_class(snap.get("vs_yesterday"))}">{signed(snap.get("vs_yesterday"))}</span>'],
        ["比上周", f'<span class="{trend_class(snap.get("vs_week"))}">{signed(snap.get("vs_week"))}</span>',
         "比上月", f'<span class="{trend_class(snap.get("vs_month"))}">{signed(snap.get("vs_month"))}</span>'],
    ]
    gc = snap.get("gc") or {}
    last7_rows = [[p["date"], fmt(p["close"]),
                   f'<span class="{trend_class(p["change"])}">{arrow(p["change"])} {signed(p["change"])}</span>']
                  for p in snap["last7"]]
    brand_rows = [[b["name"], fmt(b["gold"], 0), fmt(b["pt"], 0), fmt(b["bar"], 0)]
                  for b in snap["brands"]]
    bank_rows = [[b["name"], fmt(b["price"]), signed(b["premium"])] for b in snap["banks"]]
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>每日黄金资讯 · {now:%Y年%m月%d日}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
background:#f7f3ea;color:#2b2118}}
.wrap{{max-width:880px;margin:0 auto;padding:16px 14px 40px}}
header.top{{background:linear-gradient(135deg,#8a6d1f,#b8912f);color:#fff;border-radius:16px;
padding:22px 18px;text-align:center;margin-bottom:14px}}
header.top h1{{margin:0;font-size:26px;letter-spacing:2px}}
header.top p{{margin:6px 0 0;opacity:.88;font-size:13px}}
.card{{background:#fffdf7;border:1px solid #eadfc4;border-radius:14px;padding:16px 18px;margin-bottom:14px;
box-shadow:0 2px 10px rgba(138,109,31,.08)}}
.card h2{{margin:0 0 8px;font-size:17px;color:#8a6d1f}}
.grid{{display:grid;grid-template-columns:1fr;gap:14px}}
@media(min-width:720px){{.grid{{grid-template-columns:1fr 1fr 1fr}}}}
@media(min-width:720px){{.grid-1{{grid-template-columns:1fr}}.grid-2{{grid-template-columns:1fr 1fr}}}}
.hero-head{{display:flex;justify-content:space-between;align-items:center}}
.badge{{background:#f3e5bd;color:#8a6d1f;border-radius:6px;padding:2px 8px;font-size:12px}}
.big{{font-size:38px;font-weight:800;margin:6px 0}}
.big .chg{{font-size:15px;font-weight:600}}
.up{{color:#c0392b}}.down{{color:#1e8449}}.flat{{color:#777}}
.sub{{color:#8a7a5c;margin:2px 0;font-size:13px}}
.muted{{color:#9a8a6c}}.small{{font-size:12px}}
.ohlc{{display:grid;grid-template-columns:repeat(4,1fr);border-top:1px solid #f0e6cc;
margin-top:10px;padding-top:10px;text-align:center}}
.ohlc span{{display:block;color:#9a8a6c;font-size:12px}}
.ohlc b{{font-size:15px}}
.posbar{{height:12px;background:#f0e6cc;border-radius:6px;position:relative;margin:10px 0 4px}}
.posbar i{{position:absolute;left:0;top:0;bottom:0;background:linear-gradient(90deg,#1e8449,#b8912f);
border-radius:6px}}
.poslabels{{display:flex;justify-content:space-between;font-size:12px;color:#9a8a6c}}
.spark{{width:100%;height:auto}}.dot{{fill:#b8912f;stroke:#fff;stroke-width:1.5}}
.spark-labels{{display:flex;justify-content:space-between;font-size:12px;color:#9a8a6c}}
.table-wrap{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:14px}}
th{{background:#f7ecd2;color:#8a6d1f;text-align:left;padding:8px 10px}}
td{{padding:8px 10px;border-bottom:1px solid #f0e6cc}}
td:nth-child(n+2){{text-align:right}}th:nth-child(n+2){{text-align:right}}
.analysis p{{line-height:1.75;margin:6px 0}}
footer{{color:#9a8a6c;font-size:12px;line-height:1.7;text-align:center}}
a{{color:#8a6d1f}}
</style></head><body><div class="wrap">
<header class="top"><h1>每日黄金资讯</h1>
<p>{now:%Y年%m月%d日} 星期{'一二三四五六日'[now.weekday()]} · 上海金 / 伦敦金 / 纽约期金</p>
<p id="auto-status" style="font-size:12px;opacity:.85">每 10 分钟自动更新</p></header>

<div class="grid grid-1" id="quote-grid-au">
{quote_card(au_title, au_sub, snap.get("au9999"), "Au 99.99")}
</div>

<section class="card"><h2 id="core-title">{core_title}</h2>
<div id="core-wrap">{table(["项目", "数值", "项目", "数值"], core_rows)}</div>
<p class="sub" id="gc-core-line">美黄金 COMEX（美元/盎司）：开盘 {fmt(gc.get('open'))} · 最高 {fmt(gc.get('high'))} · 最低 {fmt(gc.get('low'))}</p>
</section>

<section class="card"><h2>近 7 日黄金走势（元/克）</h2>
<div id="last7-wrap">{table(["日期", "收盘", "涨跌"], last7_rows)}</div>
<p class="muted small" id="last7-note">{_last7_note(snap, len(snap['last7']))}</p></section>

<section class="card"><h2>品牌金价（测算参考 · 元/克）</h2>
<div id="brands-wrap">{table(["品牌", "足金饰品", "铂金饰品", "金条"], brand_rows)}</div>
<p class="muted small">基于 {html.escape(str(snap.get('cal_date') or ''))} 品牌挂牌价溢价关系随上海金联动测算，以门店公示为准</p></section>

<div class="grid grid-2" id="quote-grid-intl">
{quote_card("伦敦金（现货黄金）", "伦敦金银市场 · 美元/盎司", snap.get("xau"), "XAU", snap.get("xau_cny"))}
{quote_card("纽约期金（COMEX）", "纽约商品交易所 · 美元/盎司", snap.get("gc"), "GC", snap.get("gc_cny"))}
</div>

<section class="card analysis"><h2>AI 每日行情分析</h2>
<p class="sub">{analysis_sub}</p>
{analysis_html}
<p class="sub" id="month-pos-text" style="margin-top:12px">当前处于月内区间 {pos}% 位置
（月内最低 {fmt(month.get('low'))} · 月内最高 {fmt(month.get('high'))}）</p>
<div class="posbar"><i id="posbar-fill" style="width:{pos}%"></i></div>
<div class="poslabels"><span id="pos-low">{fmt(month.get('low'))}</span><span>月内价格区间定位</span><span id="pos-high">{fmt(month.get('high'))}</span></div>
<div id="spark-wrap">{sparkline(snap["last7"])}</div>
</section>

<section class="card"><h2>银行金条（测算参考 · 元/克）</h2>
<div id="banks-wrap">{table(["金条", "参考价", "较上海金溢价"], bank_rows)}</div>
<p class="muted small">为联动测算参考，实际以银行挂牌价为准</p></section>

<footer>数据来源：<span id="foot-source">{html.escape(str(snap.get('source') or ''))}</span>
（<a href="https://goldauprice.com/">goldauprice.com</a>）· 美元兑人民币 <span id="foot-usdcny">{fmt(snap.get('usdcny'), 4)}</span><br>
数据时间 <span id="foot-fetched">{html.escape(str(snap.get('fetched_at') or ''))}</span> · 本页为行情整理，不构成投资建议</footer>
</div>
<script>
(function(){{
  var INTERVAL = 600000; // 10 minutes (King 2026-12-31)
  var timer = null;
  var statusEl = document.getElementById('auto-status');
  function esc(v){{return String(v==null?'':v).replace(/[&<>"']/g,function(c){{
    return {{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c];}});}}
  function fmt(v,d){{if(v==null||isNaN(v))return '--';
    return Number(v).toLocaleString('en-US',{{minimumFractionDigits:d==null?2:d,maximumFractionDigits:d==null?2:d}});}}
  function signed(v){{if(v==null||isNaN(v))return '--';return (v>=0?'+':'')+fmt(v);}}
  function cls(v){{return !v?'flat':(v>0?'up':'down');}}
  function arrow(v){{return !v?'—':(v>0?'▲':'▼');}}
  function hhmm(d){{return ('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2);}}
  function card(title,sub,q,unit,cny){{
    if(!q)return '<section class="card"><h2>'+esc(title)+'</h2><p class="muted">数据暂缺</p></section>';
    var cnyLine = cny ? '<p class="sub">折合人民币 <b>'+fmt(cny)+'</b> 元/克</p>' : '';
    return '<section class="card hero"><div class="hero-head"><h2>'+esc(title)+
      '</h2><span class="badge">'+esc(unit)+'</span></div><p class="sub">'+esc(sub)+'</p>'+
      '<p class="big '+cls(q.change)+'">'+fmt(q.price)+' <span class="chg">'+arrow(q.change)+' '+
      signed(q.change)+' ('+signed(q.changePct)+'%)</span></p>'+cnyLine+
      '<div class="ohlc"><div><span>开盘</span><b>'+fmt(q.open)+'</b></div>'+
      '<div><span>最高</span><b class="up">'+fmt(q.high)+'</b></div>'+
      '<div><span>最低</span><b class="down">'+fmt(q.low)+'</b></div>'+
      '<div><span>昨收</span><b>'+fmt(q.prevClose)+'</b></div></div>'+
      '<p class="muted small">更新时间：'+esc(q.updatedAt||'')+'</p></section>';
  }}
  function table(headers,rows){{
    var h=headers.map(function(x){{return '<th>'+esc(x)+'</th>';}}).join('');
    var b=rows.map(function(r){{return '<tr>'+r.map(function(c){{return '<td>'+c+'</td>';}}).join('')+'</tr>';}}).join('');
    return '<div class="table-wrap"><table><thead><tr>'+h+'</tr></thead><tbody>'+b+'</tbody></table></div>';
  }}
  function spark(points){{
    if(!points||points.length<2)return '<p class="muted">暂无走势数据</p>';
    var closes=points.map(function(p){{return p.close;}});
    var lo=Math.min.apply(null,closes),hi=Math.max.apply(null,closes),span=(hi-lo)||1;
    var W=640,H=150,pad=14;
    var xs=closes.map(function(_,i){{return pad+i*(W-2*pad)/(closes.length-1);}});
    var ys=closes.map(function(c){{return H-pad-(c-lo)/span*(H-2*pad);}});
    var line=xs.map(function(x,i){{return x.toFixed(1)+','+ys[i].toFixed(1);}}).join(' ');
    var color=closes[closes.length-1]>=closes[0]?'#c0392b':'#1e8449';
    var dots=xs.map(function(x,i){{return '<circle cx="'+x.toFixed(1)+'" cy="'+ys[i].toFixed(1)+'" r="3.5" class="dot"/>';}}).join('');
    return '<svg viewBox="0 0 '+W+' '+H+'" class="spark" role="img" aria-label="近7日走势">'+
      '<polygon points="'+pad+','+(H-pad)+' '+line+' '+(W-pad)+','+(H-pad)+'" fill="'+color+'" opacity="0.10"/>'+
      '<polyline points="'+line+'" fill="none" stroke="'+color+'" stroke-width="2.5"/>'+dots+'</svg>'+
      '<div class="spark-labels"><span>'+esc(points[0].date.slice(5))+'</span><span>近 '+points.length+
      ' 个交易日</span><span>'+esc(points[points.length-1].date.slice(5))+'</span></div>';
  }}
  function setHtml(id,html){{var el=document.getElementById(id);if(el)el.innerHTML=html;}}
  function setText(id,text){{var el=document.getElementById(id);if(el)el.textContent=text;}}
  function apply(d){{
    var q=d.quotes||{{}},au=q.au9999||{{}},gc=q.gc||{{}};
    var closed=!!d.market_closed,pd=d.price_date||'';
    var pdLabel=pd.length===10?(parseInt(pd.slice(5,7),10)+'月'+parseInt(pd.slice(8,10),10)+'日'):'上一交易日';
    setHtml('quote-grid-au',closed
      ? card('黄金9999 上一交易日价格','上海黄金交易所休市 · 上一交易日（'+pdLabel+'）价格 · 元/克',q.au9999,'Au 99.99')
      : card('黄金9999 今日价格','上海黄金交易所 · 元/克',q.au9999,'Au 99.99'));
    setText('core-title',closed?'上一交易日核心数据 · 黄金（元/克）':'今日核心数据 · 黄金（元/克）');
    setHtml('quote-grid-intl',
      card('伦敦金（现货黄金）','伦敦金银市场 · 美元/盎司',q.xau,'XAU',d.xau_cny)+
      card('纽约期金（COMEX）','纽约商品交易所 · 美元/盎司',q.gc,'GC',d.gc_cny));
    setHtml('core-wrap',table(['项目','数值','项目','数值'],[
      ['开盘',fmt(au.open),'最高','<span class="up">'+fmt(au.high)+'</span>'],
      ['最低','<span class="down">'+fmt(au.low)+'</span>','比昨天',
       '<span class="'+cls(d.vs_yesterday)+'">'+signed(d.vs_yesterday)+'</span>'],
      ['比上周','<span class="'+cls(d.vs_week)+'">'+signed(d.vs_week)+'</span>','比上月',
       '<span class="'+cls(d.vs_month)+'">'+signed(d.vs_month)+'</span>']]));
    setText('gc-core-line','美黄金 COMEX（美元/盎司）：开盘 '+fmt(gc.open)+' · 最高 '+
      fmt(gc.high)+' · 最低 '+fmt(gc.low));
    var last7=d.last7||[];
    setHtml('last7-wrap',table(['日期','收盘','涨跌'],last7.map(function(p){{
      return [esc(p.date),fmt(p.close),
        '<span class="'+cls(p.change)+'">'+arrow(p.change)+' '+signed(p.change)+'</span>'];}})));
    setText('last7-note',closed
      ? '近 '+last7.length+' 个交易日收盘价，最新为上一交易日（'+pdLabel+'）收盘，今日休市'
      : '近 '+last7.length+' 个交易日收盘价，今日为实时价');
    setHtml('spark-wrap',spark(last7));
    var m=d.month||{{}},pos=m.position_pct||0;
    setText('month-pos-text','当前处于月内区间 '+pos+'% 位置（月内最低 '+fmt(m.low)+
      ' · 月内最高 '+fmt(m.high)+'）');
    var fill=document.getElementById('posbar-fill');if(fill)fill.style.width=pos+'%';
    setText('pos-low',fmt(m.low));setText('pos-high',fmt(m.high));
    setHtml('brands-wrap',table(['品牌','足金饰品','铂金饰品','金条'],
      (d.brands||[]).map(function(b){{return [esc(b.name),fmt(b.gold,0),fmt(b.pt,0),fmt(b.bar,0)];}})));
    setHtml('banks-wrap',table(['金条','参考价','较上海金溢价'],
      (d.banks||[]).map(function(b){{return [esc(b.name),fmt(b.price),signed(b.premium)];}})));
    setText('foot-source',d.source||'');
    setText('foot-usdcny',fmt(d.usdcny,4));
    setText('foot-fetched',d.fetched_at||'');
  }}
  function schedule(ms){{
    if(timer)clearTimeout(timer);
    var next=new Date(Date.now()+ms);
    timer=setTimeout(refresh,ms);
    return next;
  }}
  function refresh(){{
    fetch('/gold/api/gold',{{cache:'no-store'}})
      .then(function(r){{if(!r.ok)throw new Error(r.status);return r.json();}})
      .then(function(d){{
        apply(d);
        var next=schedule(INTERVAL);
        statusEl.textContent='每 10 分钟自动更新 · 已自动更新 '+hhmm(new Date())+
          ' · 下次更新 '+hhmm(next);
      }})
      .catch(function(){{
        var next=schedule(60000);
        statusEl.textContent='自动更新失败 · 将于 '+hhmm(next)+' 重试';
      }});
  }}
  var first=schedule(INTERVAL);
  statusEl.textContent='每 10 分钟自动更新 · 下次更新 '+hhmm(first);
  document.addEventListener('visibilitychange',function(){{
    if(document.hidden){{
      if(timer)clearTimeout(timer);
      statusEl.textContent='每 10 分钟自动更新 · 页面在后台，回到前台立即更新';
    }}else{{
      refresh();
    }}
  }});
}})();
</script>
</body></html>"""


# ---------------------------------------------------------------------------
# Screenshot card PNG (King 2026-12-31: Android ntfy gets an extra image
# push with the price cards + core data + last-7-days table).
# Rendered server-side with Pillow from the same snapshot as /gold.
# ---------------------------------------------------------------------------
_FONT_CANDIDATES = [
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
_FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    for path in (_FONT_BOLD_CANDIDATES if bold else _FONT_CANDIDATES):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


_card_cache = {"at": 0.0, "png": b""}
_card_lock = threading.Lock()


def cached_card_png(snap: dict) -> bytes:
    """60s in-memory PNG cache: public endpoint, avoid re-render per hit."""
    with _card_lock:
        if _card_cache["png"] and time.time() - _card_cache["at"] < 60:
            return _card_cache["png"]
        png = render_card_png(snap)
        _card_cache.update(at=time.time(), png=png)
        return png


def render_card_png(snap: dict) -> bytes:
    import io
    from PIL import Image, ImageDraw

    W, M = 750, 24            # canvas width / margin
    CW = W - 2 * M            # card width
    BG, CARD, LINE = "#f7f3ea", "#fffdf7", "#eadfc4"
    GOLD, GOLD_D, MUTED, INK = "#b8912f", "#8a6d1f", "#9a8a6c", "#2b2118"
    UP, DOWN = "#c0392b", "#1e8449"

    def color_of(v):
        return UP if (v or 0) > 0 else DOWN if (v or 0) < 0 else "#777777"

    img = Image.new("RGB", (W, 2200), BG)
    d = ImageDraw.Draw(img)
    y = M

    def card(height):
        nonlocal y
        d.rounded_rectangle([M, y, M + CW, y + height], 18,
                            fill=CARD, outline=LINE, width=2)
        top = y
        y += height + 20
        return top

    def text(x, yy, s, size=26, fill=INK, bold=False, anchor="la"):
        d.text((x, yy), str(s), font=_font(size, bold), fill=fill, anchor=anchor)

    # Header
    now = datetime.now(TZ)
    d.rounded_rectangle([M, y, M + CW, y + 150], 18, fill="#a8842a")
    text(W // 2, y + 28, "每日黄金资讯", 46, "#ffffff", True, "ma")
    text(W // 2, y + 92,
         f"{now:%Y年%m月%d日} 星期{'一二三四五六日'[now.weekday()]} · 上海金 / 伦敦金 / 纽约期金",
         24, "#f3e5bd", False, "ma")
    y += 170

    def quote_card(title, sub, q, badge, cny=None):
        top = card(345 if cny else 340)
        x = M + 28
        text(x, top + 24, title, 32, GOLD_D, True)
        bw = d.textlength(badge, font=_font(22)) + 28
        d.rounded_rectangle([M + CW - 28 - bw, top + 24, M + CW - 28, top + 64],
                            8, fill="#f3e5bd")
        text(M + CW - 28 - bw / 2, top + 31, badge, 22, GOLD_D, False, "ma")
        text(x, top + 72, sub, 24, MUTED)
        if not q:
            text(x, top + 130, "数据暂缺", 30, MUTED)
            return
        chg, pct = q.get("change"), q.get("changePct")
        text(x, top + 108, fmt(q.get("price")), 72, color_of(chg), True)
        pw = d.textlength(fmt(q.get("price")), font=_font(72, True))
        text(x + pw + 18, top + 148,
             f"{arrow(chg)} {signed(chg)} ({signed(pct)}%)", 28, color_of(chg), True)
        oy = top + (196 if cny else 196)
        if cny:
            text(x, top + 196, f"折合人民币 {fmt(cny)} 元/克", 26, MUTED)
            oy = top + 238
        d.line([x, oy, M + CW - 28, oy], fill="#f0e6cc", width=2)
        cols = [("开盘", fmt(q.get("open")), INK),
                ("最高", fmt(q.get("high")), UP),
                ("最低", fmt(q.get("low")), DOWN),
                ("昨收", fmt(q.get("prevClose")), INK)]
        colw = (CW - 56) / 4
        for i, (label, val, col) in enumerate(cols):
            cx = x + colw * i + colw / 2
            text(cx, oy + 14, label, 22, MUTED, False, "ma")
            text(cx, oy + 46, val, 28, col, True, "ma")
        if not cny:
            text(x, oy + 92, f"更新时间：{q.get('updatedAt') or ''}", 22, MUTED)

    _closed, _pd = _snap_market(snap)
    quote_card("黄金9999 上一交易日价格" if _closed else "黄金9999 今日价格",
               (f"上金所休市 · 上一交易日（{_price_date_label(_pd)}）· 元/克"
                if _closed else "上海黄金交易所 · 元/克"),
               snap.get("au9999"), "Au 99.99")
    quote_card("伦敦金（现货黄金）", "伦敦金银市场 · 美元/盎司",
               snap.get("xau"), "XAU", snap.get("xau_cny"))

    # Core data
    au = snap.get("au9999") or {}
    gc = snap.get("gc") or {}
    top = card(375)
    x = M + 28
    text(x, top + 24, "上一交易日核心数据 · 黄金（元/克）" if _closed
         else "今日核心数据 · 黄金（元/克）", 32, GOLD_D, True)
    rows = [
        ("开盘", fmt(au.get("open")), INK, "最高", fmt(au.get("high")), UP),
        ("最低", fmt(au.get("low")), DOWN, "比昨天",
         signed(snap.get("vs_yesterday")), color_of(snap.get("vs_yesterday"))),
        ("比上周", signed(snap.get("vs_week")), color_of(snap.get("vs_week")),
         "比上月", signed(snap.get("vs_month")), color_of(snap.get("vs_month"))),
    ]
    ty = top + 84
    d.rounded_rectangle([x, ty, M + CW - 28, ty + 48], 6, fill="#f7ecd2")
    for i, h in enumerate(["项目", "数值", "项目", "数值"]):
        hx = x + (CW - 56) * (i / 4) + (18 if i % 2 == 0 else (CW - 56) / 4 - 18)
        text(hx, ty + 9, h, 24, GOLD_D, True, "la" if i % 2 == 0 else "ra")
    ty += 48
    for r in rows:
        ty += 14
        text(x + 18, ty, r[0], 26)
        text(x + (CW - 56) / 2 - 18, ty, r[1], 26, r[2], False, "ra")
        text(x + (CW - 56) / 2 + 18, ty, r[3], 26)
        text(M + CW - 46, ty, r[4], 26, r[5], False, "ra")
        ty += 44
        d.line([x, ty, M + CW - 28, ty], fill="#f0e6cc", width=2)
    text(x, ty + 16,
         f"美黄金 COMEX 开盘 {fmt(gc.get('open'))} · 最高 {fmt(gc.get('high'))} · "
         f"最低 {fmt(gc.get('low'))}", 22, MUTED)

    # Last 7 days
    last7 = snap.get("last7") or []
    top = card(120 + 56 * (len(last7) + 1) + 50)
    text(x, top + 24, "近 7 日黄金走势（元/克）", 32, GOLD_D, True)
    ty = top + 84
    d.rounded_rectangle([x, ty, M + CW - 28, ty + 48], 6, fill="#f7ecd2")
    text(x + 18, ty + 9, "日期", 24, GOLD_D, True)
    text(x + (CW - 56) * 0.62, ty + 9, "收盘", 24, GOLD_D, True, "ra")
    text(M + CW - 46, ty + 9, "涨跌", 24, GOLD_D, True, "ra")
    ty += 48
    for p in last7:
        ty += 14
        text(x + 18, ty, p["date"], 26)
        text(x + (CW - 56) * 0.62, ty, fmt(p["close"]), 26, INK, False, "ra")
        text(M + CW - 46, ty, f"{arrow(p['change'])} {signed(p['change'])}",
             26, color_of(p["change"]), False, "ra")
        ty += 42
        d.line([x, ty, M + CW - 28, ty], fill="#f0e6cc", width=2)
    text(x, ty + 14, _last7_note(snap, len(last7)), 22, MUTED)

    text(W // 2, y + 2,
         f"数据来源 {snap.get('source') or ''} · 数据时间 {snap.get('fetched_at') or ''}",
         21, MUTED, False, "ma")
    y += 48
    img = img.crop((0, 0, W, y))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Server (page + JSON only; daily Bark push is sent by the Altare briefing
# app, which fetches /api/gold — plan B chosen by King 2026-12-31)
# ---------------------------------------------------------------------------
def gold_summary_payload(snap: dict, analysis: list[str]) -> dict:
    au = snap.get("au9999") or {}
    return {
        "date": snap["date"],
        "fetched_at": snap.get("fetched_at"),
        "source": snap.get("source"),
        "au9999_price": au.get("price"),
        "au9999_change": au.get("change"),
        "au9999_change_pct": au.get("changePct"),
        "au9999_updated_at": au.get("updatedAt"),
        "market_closed": _snap_market(snap)[0],
        "price_date": _snap_market(snap)[1],
        "xau_price": (snap.get("xau") or {}).get("price"),
        "xau_cny": snap.get("xau_cny"),
        "gc_price": (snap.get("gc") or {}).get("price"),
        "gc_cny": snap.get("gc_cny"),
        "usdcny": snap.get("usdcny"),
        "month": snap.get("month"),
        "last7": snap.get("last7"),
        "analysis": analysis,
        "brands": snap.get("brands"),
        "banks": snap.get("banks"),
        "recycle": snap.get("recycle"),
        "cal_date": snap.get("cal_date"),
        # Frontend 10-minute auto-refresh (King 2026-12-31): full quote
        # objects so the page can update in place; push fields above stay.
        "quotes": {"au9999": snap.get("au9999"), "xau": snap.get("xau"),
                   "gc": snap.get("gc")},
        "vs_yesterday": snap.get("vs_yesterday"),
        "vs_week": snap.get("vs_week"),
        "vs_month": snap.get("vs_month"),
        "refresh_interval_seconds": 600,
    }

# ---------------------------------------------------------------------------
# Public JSON API for mini-programs / web (King 2026-12-31).
# /gold/api/gold above keeps its legacy flat shape for the Altare push and
# the page auto-refresh; the newer endpoints below use a stable envelope:
#   {"code": 0, "message": "ok", "data": {...}, "updated_at": "..."}
# Prices are numbers (or null when unavailable, never fabricated).
# Public read-only, CORS *, server-side quote cache is 60s (fetch_quotes).
# ---------------------------------------------------------------------------
def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if v == v and abs(v) != float("inf") else None


def _quote_payload(snap: dict, key: str, name: str, unit: str,
                   cny_per_gram=None) -> dict:
    q = snap.get(key) or {}
    return {
        "key": key,
        "name": name,
        "unit": unit,
        "price": _num(q.get("price")),
        "change": _num(q.get("change")),
        "change_pct": _num(q.get("changePct")),
        "open": _num(q.get("open")),
        "high": _num(q.get("high")),
        "low": _num(q.get("low")),
        "prev_close": _num(q.get("prevClose")),
        "price_cny_per_gram": _num(cny_per_gram),
        "updated_at": q.get("updatedAt") or None,
    }


def _api_envelope(snap: dict, data: dict) -> dict:
    return {
        "code": 0,
        "message": "ok",
        "data": data,
        "updated_at": snap.get("fetched_at") or datetime.now(TZ).isoformat(),
    }


def gold_price_payload(snap: dict) -> dict:
    au_price = _num((snap.get("au9999") or {}).get("price"))
    return _api_envelope(snap, {
        "date": snap["date"],
        "market_closed": _snap_market(snap)[0],
        "price_date": _snap_market(snap)[1],
        "source": snap.get("source"),
        "usdcny": _num(snap.get("usdcny")),
        "quotes": {
            "au9999": _quote_payload(snap, "au9999", "黄金9999（上海黄金交易所）",
                                     "CNY/gram", au_price),
            "xau": _quote_payload(snap, "xau", "伦敦金（现货黄金）",
                                  "USD/troy_ounce", snap.get("xau_cny")),
            "gc": _quote_payload(snap, "gc", "纽约期金（COMEX）",
                                 "USD/troy_ounce", snap.get("gc_cny")),
        },
        "refresh_interval_seconds": 600,
        "cache_seconds": 60,
    })


def gold_history_payload(snap: dict) -> dict:
    month = snap.get("month") or {}
    return _api_envelope(snap, {
        "date": snap["date"],
        "market_closed": _snap_market(snap)[0],
        "price_date": _snap_market(snap)[1],
        "source": snap.get("source"),
        "unit": "CNY/gram",
        "current_price": _num((snap.get("au9999") or {}).get("price")),
        "last7": [{
            "date": p.get("date"),
            "close": _num(p.get("close")),
            "change": _num(p.get("change")),
        } for p in (snap.get("last7") or [])],
        "month": {
            "open": _num(month.get("open")),
            "high": _num(month.get("high")),
            "low": _num(month.get("low")),
            "position_pct": _num(month.get("position_pct")),
            "change": _num(month.get("change")),
        } if snap.get("month") else None,
        "vs_yesterday": _num(snap.get("vs_yesterday")),
        "vs_week": _num(snap.get("vs_week")),
        "vs_month": _num(snap.get("vs_month")),
    })


def gold_brands_payload(snap: dict) -> dict:
    return _api_envelope(snap, {
        "date": snap["date"],
        "market_closed": _snap_market(snap)[0],
        "price_date": _snap_market(snap)[1],
        "source": snap.get("source"),
        "unit": "CNY/gram",
        "estimated": True,
        "note": "品牌金价与银行金条为基于校准日挂牌价溢价关系随上海金联动测算的参考价，"
                "以门店/银行公示为准",
        "cal_date": snap.get("cal_date"),
        "base_price": _num((snap.get("au9999") or {}).get("price")),
        "brands": [{
            "name": b.get("name"),
            "gold_price": _num(b.get("gold")),
            "platinum_price": _num(b.get("pt")),
            "bar_price": _num(b.get("bar")),
        } for b in (snap.get("brands") or [])],
        "banks": [{
            "name": b.get("name"),
            "price": _num(b.get("price")),
            "premium": _num(b.get("premium")),
        } for b in (snap.get("banks") or [])],
    })


def gold_analysis_payload(snap: dict, analysis: list[str]) -> dict:
    lines = [str(ln) for ln in (analysis or [])]
    return _api_envelope(snap, {
        "date": snap["date"],
        "market_closed": _snap_market(snap)[0],
        "price_date": _snap_market(snap)[1],
        "generated_date": snap["date"],
        "lines": lines,
        "text": "\n".join(lines),
        "note": "AI 每日行情分析，每天生成一次；行情整理，不构成投资建议",
    })


def render_api_docs() -> str:
    def code_block(text: str) -> str:
        return f"<pre>{html.escape(text.strip())}</pre>"

    def field_table(rows) -> str:
        body = "".join(
            f"<tr><td><code>{html.escape(a)}</code></td><td>{html.escape(b)}</td>"
            f"<td>{html.escape(c)}</td></tr>" for a, b, c in rows)
        return ("<div class='tw'><table><thead><tr><th>字段</th><th>类型</th>"
                f"<th>说明</th></tr></thead><tbody>{body}</tbody></table></div>")

    wx_example = """
// 微信小程序示例（开发阶段先在开发者工具勾「不校验合法域名」）
wx.request({
  url: 'https://ai-gateway-lm607gfa-brave-otter-8.cloady.io/gold/api/price',
  method: 'GET',
  success(res) {
    if (res.data.code === 0) {
      const au = res.data.data.quotes.au9999;
      console.log('黄金9999', au.price, au.unit, au.updated_at);
    }
  },
  fail(err) { console.error('金价接口失败', err); }
});
"""
    cloud_example = """
// 云函数 goldApi/index.js（Node.js，服务端转发，不受合法域名限制）
const https = require('https');
const BASE = 'https://ai-gateway-lm607gfa-brave-otter-8.cloady.io/gold/api/';
const ALLOWED = new Set(['price', 'history', 'brands', 'analysis', 'gold']);

exports.main = async (event) => {
  const name = ALLOWED.has(event.name) ? event.name : 'price';
  return new Promise((resolve, reject) => {
    https.get(BASE + name, (res) => {
      let body = '';
      res.on('data', (chunk) => { body += chunk; });
      res.on('end', () => {
        try { resolve(JSON.parse(body)); }
        catch (e) { reject(e); }
      });
    }).on('error', reject);
  });
};

// 小程序端调用
wx.cloud.callFunction({
  name: 'goldApi',
  data: { name: 'price' }
}).then(res => {
  console.log('黄金9999', res.result.data.quotes.au9999.price);
}).catch(err => console.error('云函数调用失败', err));
"""
    price_example = """
{
  "code": 0,
  "message": "ok",
  "data": {
    "date": "2026-12-31",
    "market_closed": false,
    "price_date": "2026-12-31",
    "source": "金价通 goldauprice.com",
    "usdcny": 6.663,
    "quotes": {
      "au9999": {"key": "au9999", "name": "黄金9999（上海黄金交易所）",
        "unit": "CNY/gram", "price": 767.8, "change": 2.27,
        "change_pct": 0.2965, "open": 760.1, "high": 770.0, "low": 753.6,
        "prev_close": 765.53, "price_cny_per_gram": 767.8,
        "updated_at": "2026-12-31 14:04:30"},
      "xau": {"key": "xau", "unit": "USD/troy_ounce", "price": 3565.48,
        "price_cny_per_gram": 763.8, "updated_at": "2026-12-31 14:04:00"},
      "gc": {"key": "gc", "unit": "USD/troy_ounce", "price": 3578.451,
        "price_cny_per_gram": 766.58, "updated_at": "2026-12-31 14:04:41"}
    },
    "refresh_interval_seconds": 600,
    "cache_seconds": 60
  },
  "updated_at": "2026-12-31T14:04:43+08:00"
}
"""
    envelope_rows = [
        ("code", "number", "0 表示成功；非 0 为错误"),
        ("message", "string", "状态说明，成功为 ok"),
        ("data", "object", "业务数据，见各端点字段表"),
        ("updated_at", "string", "服务端数据抓取时间（北京时间，ISO 8601）"),
    ]
    quote_rows = [
        ("data.usdcny", "number|null", "美元兑人民币汇率"),
        ("data.quotes.au9999", "object", "黄金9999，单位 CNY/gram（元/克）"),
        ("data.quotes.xau", "object", "伦敦金，单位 USD/troy_ounce（美元/金衡盎司）"),
        ("data.quotes.gc", "object", "纽约期金 COMEX，单位 USD/troy_ounce"),
        ("quotes.*.price", "number|null", "最新价；取不到为 null，不编造"),
        ("quotes.*.change / change_pct", "number|null", "涨跌额 / 涨跌幅（%）"),
        ("quotes.*.open/high/low/prev_close", "number|null", "开盘 / 最高 / 最低 / 昨收"),
        ("quotes.*.price_cny_per_gram", "number|null", "折合人民币元/克"),
        ("quotes.*.updated_at", "string|null", "该品种行情更新时间（北京时间）"),
        ("data.market_closed", "boolean", "上海黄金交易所是否休市（黄金9999 报价日期不是今天时为 true，此时价格为上一交易日价格）"),
        ("data.price_date", "string|null", "黄金9999 报价日期 YYYY-MM-DD；解析不到为 null"),
    ]
    history_rows = [
        ("data.unit", "string", "固定 CNY/gram（元/克）"),
        ("data.current_price", "number|null", "黄金9999 当前价"),
        ("data.last7[].date/close/change", "string/number", "近 7 个交易日日期、收盘、较前一交易日涨跌（交易日今日为实时价；休市时最新一条为上一交易日收盘，不含休市日伪记录）"),
        ("data.market_closed / data.price_date", "boolean/string|null", "是否休市 / 黄金9999 报价日期；休市时 current_price 为上一交易日价格"),
        ("data.month.open/high/low", "number|null", "本月开盘 / 最高 / 最低；无数据时 month 为 null"),
        ("data.month.position_pct", "number|null", "当前价在月内区间的位置百分比 0–100"),
        ("data.month.change", "number|null", "当前价较本月开盘涨跌"),
        ("data.vs_yesterday/vs_week/vs_month", "number|null", "当前价比昨天 / 上周 / 上月涨跌（元/克）"),
    ]
    brand_rows = [
        ("data.estimated", "boolean", "固定 true：测算参考，不是门店实时挂牌"),
        ("data.cal_date", "string|null", "测算校准日（品牌挂牌价溢价关系基准日）"),
        ("data.base_price", "number|null", "测算基准：黄金9999 当前价（元/克）"),
        ("data.brands[].name", "string", "品牌名"),
        ("data.brands[].gold_price", "number|null", "足金饰品测算价（元/克）"),
        ("data.brands[].platinum_price", "number|null", "铂金饰品测算价（元/克），无则 null"),
        ("data.brands[].bar_price", "number|null", "品牌金条测算价（元/克）"),
        ("data.banks[].name/price/premium", "string/number", "银行金条名 / 参考价 / 较上海金溢价（元/克）"),
    ]
    analysis_rows = [
        ("data.date / generated_date", "string", "分析所属日期 / 生成日期（每天一次）"),
        ("data.lines", "string[]", "分析逐行文本"),
        ("data.text", "string", "lines 用换行拼接的全文"),
        ("data.note", "string", "说明：行情整理，不构成投资建议"),
    ]
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>每日黄金资讯 API 文档</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
background:#f7f3ea;color:#2b2118;line-height:1.7}}
.wrap{{max-width:880px;margin:0 auto;padding:16px 14px 40px}}
header{{background:linear-gradient(135deg,#8a6d1f,#b8912f);color:#fff;border-radius:16px;
padding:22px 18px;text-align:center;margin-bottom:14px}}
header h1{{margin:0;font-size:24px;letter-spacing:2px}}header p{{margin:6px 0 0;opacity:.9;font-size:13px}}
.card{{background:#fffdf7;border:1px solid #eadfc4;border-radius:14px;padding:16px 18px;margin-bottom:14px}}
.card h2{{margin:0 0 8px;font-size:17px;color:#8a6d1f}}
.card h3{{margin:14px 0 6px;font-size:15px;color:#8a6d1f}}
code{{background:#f7ecd2;border-radius:4px;padding:1px 5px;font-size:13px;word-break:break-all}}
pre{{background:#2b2118;color:#f7ecd2;border-radius:10px;padding:12px 14px;overflow-x:auto;
font-size:12.5px;line-height:1.6}}
.tw{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:13.5px}}
th{{background:#f7ecd2;color:#8a6d1f;text-align:left;padding:7px 9px}}
td{{padding:7px 9px;border-bottom:1px solid #f0e6cc;vertical-align:top}}
.warn{{background:#fdf3e3;border:1px solid #e8cf9a;border-radius:10px;padding:10px 14px}}
a{{color:#8a6d1f}}
</style></head><body><div class="wrap">
<header><h1>每日黄金资讯 API</h1>
<p>公开只读 JSON 接口 · 无需令牌 · 支持 CORS（Access-Control-Allow-Origin: *）</p></header>

<section class="card"><h2>端点清单</h2>
<div class="tw"><table><thead><tr><th>端点</th><th>说明</th></tr></thead><tbody>
<tr><td><code>GET /gold/api/gold</code></td><td>全量数据（旧格式保持兼容：推送摘要 + 完整报价 + 品牌/银行/回收 + 分析 + 近7日/月内区间）</td></tr>
<tr><td><code>GET /gold/api/price</code></td><td>实时价格：黄金9999 / 伦敦金 / 纽约期金 / 汇率</td></tr>
<tr><td><code>GET /gold/api/history</code></td><td>近 7 日走势 + 月内区间 + 比昨天/上周/上月</td></tr>
<tr><td><code>GET /gold/api/brands</code></td><td>品牌金价 + 银行金条（测算参考，含校准日）</td></tr>
<tr><td><code>GET /gold/api/analysis</code></td><td>AI 每日行情分析（每天生成一次）</td></tr>
<tr><td><code>GET /gold/api/docs</code></td><td>本接口文档页</td></tr>
</tbody></table></div>
<p>基础地址：<code>https://ai-gateway-lm607gfa-brave-otter-8.cloady.io</code>。
无请求参数。价格服务端缓存 60 秒，建议客户端每 10 分钟拉一次即可（与黄金页一致）。
所有价格字段为数字类型，取不到时为 <code>null</code>，不会编造；时间均为北京时间。</p>
<h3>统一响应格式（新端点）</h3>{field_table(envelope_rows)}
<p><code>/gold/api/gold</code> 为兼容已有推送保持旧的扁平格式（字段含
<code>date/fetched_at/source/au9999_price/au9999_updated_at/market_closed/price_date/xau_price/gc_price/usdcny/month/last7/analysis/brands/banks/recycle/cal_date/quotes/vs_yesterday/vs_week/vs_month/refresh_interval_seconds</code>，
其中 <code>market_closed=true</code> 表示上海黄金交易所休市、<code>au9999_price</code> 为 <code>price_date</code>（上一交易日）价格），
新接入建议用下面的分端点。</p></section>

<section class="card"><h2>GET /gold/api/price 实时价格</h2>
{field_table(quote_rows)}<h3>示例响应</h3>{code_block(price_example)}</section>

<section class="card"><h2>GET /gold/api/history 近7日与月内区间</h2>
{field_table(history_rows)}</section>

<section class="card"><h2>GET /gold/api/brands 品牌与银行金条</h2>
{field_table(brand_rows)}</section>

<section class="card"><h2>GET /gold/api/analysis AI 每日分析</h2>
{field_table(analysis_rows)}</section>

<section class="card"><h2>微信小程序接入</h2>
{code_block(wx_example)}
<div class="warn"><b>备案提醒：</b>微信小程序正式版的 request 合法域名必须是
<b>ICP 备案域名</b>，且要在小程序后台配置。当前接口域名
<code>ai-gateway-lm607gfa-brave-otter-8.cloady.io</code> 和简报站域名
<code>ai-daily-brief.go.altare.global</code> 都是境外域名、无 ICP 备案，
小程序正式版 request 合法域名都过不了，直接 wx.request 会请求失败。</div>
<h3>路线一：开发调试直连（免费）</h3>
<p>开发阶段在微信开发者工具里勾选「不校验合法域名、web-view（业务域名）、
TLS 版本以及 HTTPS 证书」，即可用上面的 wx.request 示例直连接口调试；
真机预览/体验版也需在对应设置里放行。正式发布版不能靠这个办法。</p>
<h3>路线二：正式版用微信云开发云函数转发</h3>
<p>小程序端用 <code>wx.cloud.callFunction</code> 调云函数，云函数在服务端请求
黄金接口再把 JSON 返回小程序。云函数服务端请求不受小程序 request
合法域名限制，因此不需要备案域名。示例（云函数名 goldApi，只允许转发
price/history/brands/analysis/gold 五个端点，避免变成开放代理）：</p>
{code_block(cloud_example)}
<p><b>云开发费用（如实标注，以微信官方当前页面为准）：</b>云开发有免费体验期；
正式发布后免费环境到期时间为上线后第 15 天，长期使用需转付费环境，
基础套餐约 19.9 元/月（连续包月活动价，刊例价更高）。是否走这条路线、
是否付费，由 King 后续决定；也可以改用自有 ICP 备案域名做转发/绑定后直连。</p>
<p>数据来源：金价通 goldauprice.com 实时接口，备用 Yahoo Finance / 新浪财经；
品牌/银行金条为测算参考。本接口为行情整理，不构成投资建议。</p></section>
</div></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Max-Age", "86400")
    def send_json(self, code, obj, cors=False):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cors:
            self.send_cors_headers()
            self.send_header("Cache-Control", "public, max-age=60")
        self.end_headers()
        self.wfile.write(body)
    def do_OPTIONS(self):
        path = self.path.split("?")[0]
        if path.startswith("/gold/api/"):
            self.send_response(204)
            self.send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self.send_json(404, {"error": {"message": "not found"}})
    def send_html(self, page):
        body = page.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
    def send_png(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
    def authed(self):
        return TOKEN and self.headers.get("Authorization", "") == f"Bearer {TOKEN}"
    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/gold", "/gold/", "/gold/index.html"):
            try:
                snap = build_snapshot()
                return self.send_html(render_page(snap, ai_analysis(snap)))
            except Exception as e:
                return self.send_json(500, {"ok": False, "error": type(e).__name__})
        if path == "/gold/card.png":
            try:
                return self.send_png(cached_card_png(build_snapshot()))
            except Exception as e:
                return self.send_json(500, {"ok": False, "error": type(e).__name__})
        if path in ("/gold/api/gold", "/api/gold"):
            try:
                snap = build_snapshot()
                return self.send_json(200, gold_summary_payload(snap, ai_analysis(snap)),
                                      cors=True)
            except Exception as e:
                return self.send_json(500, {"ok": False, "error": type(e).__name__},
                                      cors=True)
        if path == "/gold/api/docs":
            return self.send_html(render_api_docs())
        if path in ("/gold/api/price", "/gold/api/history",
                    "/gold/api/brands", "/gold/api/analysis"):
            try:
                snap = build_snapshot()
                if path == "/gold/api/price":
                    payload = gold_price_payload(snap)
                elif path == "/gold/api/history":
                    payload = gold_history_payload(snap)
                elif path == "/gold/api/brands":
                    payload = gold_brands_payload(snap)
                else:
                    payload = gold_analysis_payload(snap, ai_analysis(snap))
                return self.send_json(200, payload, cors=True)
            except Exception as e:
                return self.send_json(500, {
                    "code": 500, "message": type(e).__name__, "data": None,
                    "updated_at": datetime.now(TZ).isoformat()}, cors=True)
        if self.path in ("/", "/health"):
            return self.send_json(200, {"ok": True, "service": "ai-gateway"})
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            if not self.authed():
                return self.send_json(401, {"error": {"message": "unauthorized"}})
            data = []
            for up in ("amd", "or"):
                code, d = call(up, "/models")
                if code == 200:
                    for m in d.get("data", []):
                        if up == "or" and not str(m.get("id", "")).endswith(":free"):
                            continue
                        data.append(m)
            return self.send_json(200, {"object": "list", "data": data})
        return self.send_json(404, {"error": {"message": "not found"}})
    def do_POST(self):
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            return self.send_json(404, {"error": {"message": "not found"}})
        if not self.authed():
            return self.send_json(401, {"error": {"message": "unauthorized"}})
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except Exception:
            return self.send_json(400, {"error": {"message": "bad json"}})
        up, model = route(str(payload.get("model", "")))
        payload["model"] = model
        if payload.get("stream"):
            return self.stream(up, payload)
        code, d = call(up, "/chat/completions", payload)
        return self.send_json(code, d)
    def stream(self, up, payload):
        base, key = UPSTREAMS[up]
        if not key:
            return self.send_json(503, {"error": {"message": f"{up} key not configured"}})
        req = urllib.request.Request(
            base + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                     "User-Agent": "Mozilla/5.0"}, method="POST")
        try:
            r = urllib.request.urlopen(req, timeout=300)
        except urllib.error.HTTPError as e:
            return self.send_json(e.code, {"error": {"message": e.read().decode()[:300]}})
        except Exception as e:
            return self.send_json(502, {"error": {"message": str(e)[:200]}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            while True:
                chunk = r.read(4096)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception:
            pass

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"ai-gateway on :{port}, amd={'yes' if UPSTREAMS['amd'][1] else 'no'}, "
          f"or={'yes' if UPSTREAMS['or'][1] else 'no'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
