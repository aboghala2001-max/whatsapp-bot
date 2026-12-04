import os
import time
import requests
import threading
from datetime import datetime, timezone, timedelta
from flask import Flask
import yfinance as yf

app = Flask(__name__)
@app.route('/')
def home():
    return "Bot is running"

TELEGRAM_TOKEN = os.getenv("BOT_TOKEN", "")
MARKETDATA_TOKEN = os.getenv("MARKETDATA_TOKEN", "")
LAST_CHAT_ID = 0

print("BOT_TOKEN found:", bool(TELEGRAM_TOKEN))
print("MARKETDATA_TOKEN found:", bool(MARKETDATA_TOKEN))

COMPANIES = [
    "NVDA","INTC","QCOM","CRM","UBER","ABNB","SHOP","PYPL","COIN",
    "HOOD","PLTR","GM","BAC","C","WFC","XOM","BA","DAL","UAL",
    "LUV","BBY","TGT","RDDT","AFRM","U","RBLX","DDOG","TOST",
    "CELH","BROS","ONON","ELF","DIS","NKE","SBUX","EA","DECK",
    "CROX","ANF","MRVL"
]

ACTIVE_TRADES = {}
FINISHED_COUNT = {"win": 0, "loss": 0, "expired": 0}
DAILY_SENT = {"date": "", "sent": 0}

NASDAQ_TRADES = {}
NASDAQ_DAILY = {"date": "", "long_sent": 0, "short_sent": 0, "last_sent_time": None, "last_entry": 0, "last_type": ""}
NASDAQ_FINISHED = {"win": 0, "loss": 0, "expired": 0}

def send_telegram(chat_id, text):
    if not TELEGRAM_TOKEN or not chat_id:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        if len(text) <= 4000:
            requests.post(url, json={"chat_id": chat_id, "text": text}, timeout=10)
        else:
            chunk = ""
            for line in text.split("\n"):
                if len(chunk) + len(line) + 1 > 4000:
                    requests.post(url, json={"chat_id": chat_id, "text": chunk}, timeout=10)
                    chunk = line + "\n"
                    time.sleep(0.5)
                else:
                    chunk += line + "\n"
            if chunk.strip():
                requests.post(url, json={"chat_id": chat_id, "text": chunk}, timeout=10)
    except Exception as e:
        print("send error:", e)

def get_quote_yahoo(symbol):
    try:
        t = yf.Ticker(symbol)
        fi = t.fast_info
        price = float(fi.get("lastPrice", 0) or 0)
        prev = float(fi.get("previousClose", 0) or 0)
        vol = float(fi.get("lastVolume", 0) or 0)
        if price == 0:
            h = t.history(period="1d", interval="1d")
            if not h.empty:
                price = float(h["Close"].iloc[-1])
                prev = float(h["Close"].iloc[-1])
        if price == 0 or prev == 0:
            return {}
        return {"c": price, "pc": prev, "v": vol, "src": "yahoo"}
    except Exception as e:
        print(f"yahoo fail {symbol}: {e}")
        return {}

def get_quote_marketdata(symbol):
    try:
        if not MARKETDATA_TOKEN:
            return {}
        url = f"https://api.marketdata.app/v1/stocks/quotes/{symbol}/"
        r = requests.get(url, headers={"Authorization": f"Bearer {MARKETDATA_TOKEN}"}, timeout=8).json()
        if r.get("s") != "ok":
            return {}
        price = r.get("last", [0])[0] or 0
        prev = r.get("previousClose", [0])[0] or 0
        vol = r.get("volume", [0])[0] or 0
        if price == 0:
            return {}
        return {"c": price, "pc": prev, "v": vol, "src": "marketdata"}
    except Exception as e:
        print(f"marketdata fail {symbol}: {e}")
        return {}

def get_quote(symbol):
    q = get_quote_yahoo(symbol)
    if q:
        print(f"QUOTE {symbol} from YAHOO: {q['c']}")
        return q
    q2 = get_quote_marketdata(symbol)
    if q2:
        print(f"QUOTE {symbol} from MARKETDATA fallback: {q2['c']}")
        return q2
    return {}

def get_candle(symbol):
    try:
        h = yf.Ticker(symbol).history(period="7d", interval="1d")
        if not h.empty and "Volume" in h:
            vols = [float(v) for v in h["Volume"].tolist() if v is not None]
            if len(vols) >= 2:
                return {"v": vols}
    except Exception as e:
        print(f"candle yahoo fail {symbol}: {e}")
    try:
        if MARKETDATA_TOKEN:
            today = datetime.now().strftime('%Y-%m-%d')
            ten_days = (datetime.now()-timedelta(days=10)).strftime('%Y-%m-%d')
            url = f"https://api.marketdata.app/v1/stocks/candles/D/{symbol}/?to={today}&from={ten_days}"
            r = requests.get(url, headers={"Authorization": f"Bearer {MARKETDATA_TOKEN}"}, timeout=8).json()
            if r.get("s") == "ok":
                return {"v": r.get("v", [])}
    except Exception as e:
        print(f"candle marketdata fail {symbol}: {e}")
    return {}

def get_intraday(symbol):
    try:
        h = yf.Ticker(symbol).history(period="1d", interval="5m")
        if not h.empty and "Low" in h and "High" in h:
            lows = [float(v) for v in h["Low"].tolist() if v is not None]
            highs = [float(v) for v in h["High"].tolist() if v is not None]
            if len(lows) >= 2 and len(highs) >= 2:
                return {"l": lows, "h": highs}
    except Exception as e:
        print(f"intraday yahoo fail {symbol}: {e}")
    try:
        if MARKETDATA_TOKEN:
            today = datetime.now().strftime('%Y-%m-%d')
            url = f"https://api.marketdata.app/v1/stocks/candles/5/{symbol}/?to={today}&from={today}"
            r = requests.get(url, headers={"Authorization": f"Bearer {MARKETDATA_TOKEN}"}, timeout=8).json()
            if r.get("s") == "ok":
                lows = r.get("l", [])
                highs = r.get("h", [])
                if len(lows) >= 2 and len(highs) >= 2:
                    return {"l": lows, "h": highs}
    except Exception as e:
        print(f"intraday marketdata fail {symbol}: {e}")
    return {}

# ===== دعم ومقاومة الناسداك من آخر 3 أيام + اليوم =====
def get_nasdaq_levels(price):
    try:
        # 1. قيعان وقمم آخر 3 أيام (يومي)
        h_daily = yf.Ticker("^NDX").history(period="5d", interval="1d")
        daily_lows = []
        daily_highs = []
        if not h_daily.empty:
            # آخر 3 أيام فقط، بدون اليوم لو كان موجود
            # ناخذ آخر 4 شموع ونستبعد آخر واحدة لو كانت اليوم
            lows_all = [float(v) for v in h_daily["Low"].tolist() if v is not None]
            highs_all = [float(v) for v in h_daily["High"].tolist() if v is not None]
            # آخر 3 أيام مكتملة
            daily_lows = lows_all[-4:-1] if len(lows_all) >= 4 else lows_all[:-1]
            daily_highs = highs_all[-4:-1] if len(highs_all) >= 4 else highs_all[:-1]
        # 2. شمعات اليوم كل 5 دقايق
        intra = get_intraday("^NDX")
        lows_today = intra.get("l", []) if intra else []
        highs_today = intra.get("h", []) if intra else []
        # 3. نجمع كل المستويات
        all_lows = daily_lows + lows_today
        all_highs = daily_highs + highs_today
        if not all_lows or not all_highs:
            return None
        # الدعم = أقرب قاع تحت السعر أو قريب منه
        # ندور على أعلى قاع أقل من السعر أو فوقه بـ 0.5% كحد أقصى
        support_candidates = [l for l in all_lows if l <= price * 1.005]
        if support_candidates:
            support = max(support_candidates)
        else:
            support = min(all_lows)
        # المقاومة = أقرب قمة فوق السعر أو قريبة منه
        res_candidates = [h for h in all_highs if h >= price * 0.995]
        if res_candidates:
            resistance = min(res_candidates)
        else:
            resistance = max(all_highs)
        if support <= 0 or resistance <= 0 or resistance <= support:
            return None
        # كم مرة لمس الدعم والمقاومة اليوم + آخر 3 أيام؟
        # نحسب اللمسات من شمعات اليوم (أدق) + قيعان الأيام الماضية
        touches_support = 0
        touches_res = 0
        for l in lows_today:
            if abs(l - support) / support <= 0.003:
                touches_support += 1
        for l in daily_lows:
            if abs(l - support) / support <= 0.003:
                touches_support += 1
        for h in highs_today:
            if abs(h - resistance) / resistance <= 0.003:
                touches_res += 1
        for h in daily_highs:
            if abs(h - resistance) / resistance <= 0.003:
                touches_res += 1
        print(f"NASDAQ LEVELS 3D: price {price} support {support} touches {touches_support} (daily {daily_lows}) resistance {resistance} touches {touches_res} (daily {daily_highs})")
        return {"support": support, "resistance": resistance, "touches_support": touches_support, "touches_res": touches_res, "daily_lows": daily_lows, "daily_highs": daily_highs}
    except Exception as e:
        print(f"nasdaq levels fail: {e}")
        return None

def calc_vol_ratio(vols):
    if not vols or len(vols) < 2:
        return 1.0
    if len(vols) >= 6 and sum(vols[-6:-1]) > 0:
        avg_vol = sum(vols[-6:-1]) / 5
    elif vols[-2] > 0:
        avg_vol = vols[-2]
    else:
        return 1.0
    today_vol = vols[-1]
    if avg_vol <= 0:
        return 1.0
    saudi = datetime.now(timezone(timedelta(hours=3)))
    now_mins = saudi.hour * 60 + saudi.minute
    open_mins = 17 * 60 + 30
    close_mins = 24 * 60
    if now_mins < open_mins:
        return today_vol / avg_vol
    if now_mins >= close_mins:
        return today_vol / avg_vol
    elapsed = now_mins - open_mins
    if elapsed > 390:
        elapsed = 390
    if elapsed < 10:
        fraction = 10 / 390
    else:
        fraction = elapsed / 390
    expected_today = today_vol / fraction
    return expected_today / avg_vol

def is_market_time():
    saudi = datetime.now(timezone(timedelta(hours=3)))
    if saudi.weekday() >= 5:
        return False
    h = saudi.hour + saudi.minute/60
    return 17 <= h < 24

def get_expiry(typ):
    return datetime.now(timezone(timedelta(hours=3))) + timedelta(hours=48)

def register_trade(sym, price, target1, target2, stop, typ, chat_id):
    if sym in ACTIVE_TRADES:
        return False
    ACTIVE_TRADES[sym] = {
        "entry": price, "target1": target1, "target2": target2, "stop": stop, "type": typ,
        "start": datetime.now(timezone(timedelta(hours=3))),
        "expiry": get_expiry(typ), "chat_id": chat_id, "stage": 0
    }
    print(f"TRACKING {sym} entry {price} TP1 {target1} TP2 {target2} stop {stop}")
    return True

# ===== فحص الناسداك - دعم ومقاومة 3 أيام =====
def scan_nasdaq(chat_id=0, force=False):
    if not is_market_time():
        return "CLOSED"
    saudi_now = datetime.now(timezone(timedelta(hours=3)))
    today_str = saudi_now.strftime('%Y-%m-%d')
    if NASDAQ_DAILY["date"] != today_str:
        NASDAQ_DAILY["date"] = today_str
        NASDAQ_DAILY["long_sent"] = 0
        NASDAQ_DAILY["short_sent"] = 0
        NASDAQ_DAILY["last_sent_time"] = None
        NASDAQ_DAILY["last_entry"] = 0
        NASDAQ_DAILY["last_type"] = ""
    if not force and NASDAQ_DAILY["last_sent_time"] is not None:
        mins_since = (saudi_now - NASDAQ_DAILY["last_sent_time"]).total_seconds() / 60
        if mins_since < 60:
            return None
    q = get_quote("^NDX")
    price = q.get("c", 0)
    prev = q.get("pc", 0)
    if price == 0 or prev == 0:
        return "API_FAIL"
    levels = get_nasdaq_levels(price)
    if not levels:
        return None
    support = levels["support"]
    resistance = levels["resistance"]
    touches_support = levels["touches_support"]
    touches_res = levels["touches_res"]
    dist_support = (price - support) / support * 100
    dist_res = (resistance - price) / resistance * 100
    print(f"NASDAQ price {price} support {support} ({touches_support} touches, {round(dist_support,2)}% above) resistance {resistance} ({touches_res} touches, {round(dist_res,2)}% below)")

    # ===== 1. قبل الطلوع - ارتداد من دعم 3 أيام =====
    if NASDAQ_DAILY["long_sent"] < 3:
        if touches_support >= 2 and 0 <= dist_support <= 0.3:
            if not (not force and NASDAQ_DAILY["last_type"] == "long" and NASDAQ_DAILY["last_entry"] > 0 and abs(price - NASDAQ_DAILY["last_entry"]) / NASDAQ_DAILY["last_entry"] * 100 < 0.3):
                target1 = round(price * 1.005, 2)
                target2 = round(price * 1.015, 2)
                target3 = round(price * 1.02, 2)
                stop = round(price * 0.99, 2)
                trade_id = f"NDX_LONG_{NASDAQ_DAILY['long_sent']+1}_{saudi_now.strftime('%H%M')}"
                NASDAQ_TRADES[trade_id] = {
                    "entry": price, "target1": target1, "target2": target2, "target3": target3, "stop": stop,
                    "type": "ناسداك صعود 🟢", "direction": "long",
                    "start": datetime.now(timezone(timedelta(hours=3))),
                    "expiry": get_expiry("nasdaq"), "chat_id": chat_id, "stage": 0
                }
                NASDAQ_DAILY["long_sent"] += 1
                NASDAQ_DAILY["last_sent_time"] = saudi_now
                NASDAQ_DAILY["last_entry"] = price
                NASDAQ_DAILY["last_type"] = "long"
                print(f"TRACKING NASDAQ LONG {trade_id} entry {price} support {support} (3D)")
                p1 = round(target1 - price, 2)
                p2 = round(target2 - price, 2)
                p3 = round(target3 - price, 2)
                pstop = round(price - stop, 2)
                return f"🟢 فرصة ناسداك قبل الطلوع {NASDAQ_DAILY['long_sent']}/3 - ارتداد من دعم 3 أيام:\n\n🔥 الناسداك لمس دعم قوي وبدأ يرتد\nالدخول: {round(price,2)} (قبل الطلوع)\nالدعم: {round(support,2)} | لمسه: {touches_support} مرات (آخر 3 أيام + اليوم) | فوقه: {round(dist_support,2)}%\nالمقاومة: {round(resistance,2)}\n🎯 هدف أول: {target1} (+0.5% = +{p1} نقطة)\n🎯 هدف ثاني: {target2} (+1.5% = +{p2} نقطة)\n🎯 هدف ثالث: {target3} (+2% = +{p3} نقطة)\n🛑 الوقف: {stop} (-1% = -{pstop} نقطة)\n⏳ المدة: 48 ساعة\n\n📌 ادخل الحين على القاع، قبل ما يطلع\n📌 عند الهدف الأول (+0.5%): نبيع ثلث ونحرك الوقف لسعر الدخول\n📌 عند الهدف الثاني (+1.5%): نبيع ثلث ثاني ونحرك الوقف للهدف الأول"

    # ===== 2. قبل النزول - فشل عند مقاومة 3 أيام =====
    if NASDAQ_DAILY["short_sent"] < 3:
        if touches_res >= 2 and 0 <= dist_res <= 0.3:
            if not (not force and NASDAQ_DAILY["last_type"] == "short" and NASDAQ_DAILY["last_entry"] > 0 and abs(price - NASDAQ_DAILY["last_entry"]) / NASDAQ_DAILY["last_entry"] * 100 < 0.3):
                target1 = round(price * 0.995, 2)
                target2 = round(price * 0.985, 2)
                target3 = round(price * 0.98, 2)
                stop = round(price * 1.01, 2)
                trade_id = f"NDX_SHORT_{NASDAQ_DAILY['short_sent']+1}_{saudi_now.strftime('%H%M')}"
                NASDAQ_TRADES[trade_id] = {
                    "entry": price, "target1": target1, "target2": target2, "target3": target3, "stop": stop,
                    "type": "ناسداك نزول 🔴", "direction": "short",
                    "start": datetime.now(timezone(timedelta(hours=3))),
                    "expiry": get_expiry("nasdaq"), "chat_id": chat_id, "stage": 0
                }
                NASDAQ_DAILY["short_sent"] += 1
                NASDAQ_DAILY["last_sent_time"] = saudi_now
                NASDAQ_DAILY["last_entry"] = price
                NASDAQ_DAILY["last_type"] = "short"
                print(f"TRACKING NASDAQ SHORT {trade_id} entry {price} resistance {resistance} (3D)")
                p1 = round(price - target1, 2)
                p2 = round(price - target2, 2)
                p3 = round(price - target3, 2)
                pstop = round(stop - price, 2)
                return f"🔴 تنبيه ناسداك قبل النزول {NASDAQ_DAILY['short_sent']}/3 - فشل عند مقاومة 3 أيام:\n\n⚠️ الناسداك وصل مقاومة قوية وما قدر يكسرها وبدأ ينزل\nالدخول (شورت / بيع): {round(price,2)} (قبل النزول)\nالمقاومة: {round(resistance,2)} | لمسها: {touches_res} مرات (آخر 3 أيام + اليوم) | تحتها: {round(dist_res,2)}%\nالدعم: {round(support,2)}\n🎯 هدف أول نزول: {target1} (-0.5% = -{p1} نقطة)\n🎯 هدف ثاني نزول: {target2} (-1.5% = -{p2} نقطة)\n🎯 هدف ثالث نزول: {target3} (-2% = -{p3} نقطة)\n🛑 الوقف: {stop} (+1% = +{pstop} نقطة)\n⏳ المدة: 48 ساعة\n\n📌 لا تدخل صعود الحين، المقاومة صدته\n📌 لو انت داخل صعود، انتبه، ممكن ينزل\n📌 عند الهدف الأول (-0.5%): نبيع ثلث ونحرك الوقف لسعر الدخول"
    return None

def debug_scan(chat_id):
    lines = []
    strong_n = medium_n = rebound_n = 0
    for sym in COMPANIES:
        q = get_quote(sym)
        price = q.get("c", 0)
        prev = q.get("pc", 0)
        if price == 0 or prev == 0:
            lines.append(f"{sym}: ❌ ما وصل سعر")
            continue
        change = (price - prev) / prev * 100
        candle = get_candle(sym)
        vol_ratio = 1.0
        liquidity = 0
        vols = []
        if candle:
            vols = candle.get("v", [])
            if vols:
                vol_ratio = calc_vol_ratio(vols)
                liquidity = price * vols[-1]
        if not (30 <= price <= 200):
            reason = f"سعر خارج النطاق ${round(price,2)}"
        elif liquidity < 2000000:
            reason = f"سيولة ضعيفة {round(liquidity)}"
        elif vol_ratio >= 1.0 and change > 0:
            reason = "✅ قوية"
            strong_n += 1
        elif vol_ratio >= 0.6 and change > -2:
            reason = "✅ متوسطة"
            medium_n += 1
        else:
            intra = get_intraday(sym)
            support = 0
            touches = 0
            dist = 999
            if intra:
                lows = intra.get("l", [])
                if lows:
                    support = min(lows)
                    if support > 0:
                        touches = sum(1 for l in lows if abs(l - support) / support <= 0.005)
                        dist = (price - support) / support * 100
            if support > 0 and 2 <= touches <= 5 and 0 <= dist <= 3 and vol_ratio >= 0.5:
                reason = f"✅ ارتداد دعم ${round(support,2)} لمسه {touches} بعده {round(dist,2)}%"
                rebound_n += 1
            else:
                reason = f"مرفوض: تغير {round(change,2)}% حجم {round(vol_ratio,2)}x دعم ${round(support,2)} لمسه {touches} بعده {round(dist,2)}%"
        lines.append(f"{sym}: ${round(price,2)} | تغير {round(change,2)}% | حجم {round(vol_ratio,2)}x | {reason}")
        time.sleep(0.1)
    msg = f"🔍 تشخيص - فحص 40 شركة:\nقوية: {strong_n} | متوسطة: {medium_n} | ارتداد: {rebound_n}\n\n" + "\n".join(lines[:40])
    return msg

def scan_market(chat_id=0):
    if not is_market_time():
        return "CLOSED"
    saudi_now = datetime.now(timezone(timedelta(hours=3)))
    today_str = saudi_now.strftime('%Y-%m-%d')
    if DAILY_SENT["date"] != today_str:
        DAILY_SENT["date"] = today_str
        DAILY_SENT["sent"] = 0
    if DAILY_SENT["sent"] >= 10:
        return None
    remaining = 10 - DAILY_SENT["sent"]
    max_strong = min(5, remaining)
    max_medium = min(2, remaining)
    max_rebound = min(3, remaining)
    strong_candidates, medium_candidates, rebound_candidates = [], [], []
    failed = 0
    for sym in COMPANIES:
        if sym in ACTIVE_TRADES:
            continue
        q = get_quote(sym)
        price = q.get("c", 0)
        prev = q.get("pc", 0)
        if price == 0 or prev == 0:
            failed += 1
            continue
        if not (30 <= price <= 200):
            continue
        change = (price - prev) / prev * 100
        candle = get_candle(sym)
        vol_ratio = 1.0
        liquidity = 0
        if candle:
            vols = candle.get("v", [])
            if vols:
                vol_ratio = calc_vol_ratio(vols)
                liquidity = price * vols[-1]
        if liquidity < 2000000:
            continue
        if vol_ratio >= 1.0 and change > 0:
            target1 = round(price * 1.10, 2)
            target2 = round(price * 1.20, 2)
            stop = round(price * 0.97, 2)
            score = change * vol_ratio
            strong_candidates.append({"sym": sym, "price": price, "change": change, "vol": vol_ratio, "t1": target1, "t2": target2, "stop": stop, "score": score})
        elif vol_ratio >= 0.6 and change > -2:
            target1 = round(price * 1.10, 2)
            target2 = round(price * 1.20, 2)
            stop = round(price * 0.97, 2)
            score = change * vol_ratio + vol_ratio
            medium_candidates.append({"sym": sym, "price": price, "change": change, "vol": vol_ratio, "t1": target1, "t2": target2, "stop": stop, "score": score})
        else:
            intra = get_intraday(sym)
            support = 0
            resistance = 0
            touches = 0
            if intra:
                lows = intra.get("l", [])
                highs = intra.get("h", [])
                if lows:
                    support = min(lows)
                    if support > 0:
                        touches = sum(1 for l in lows if abs(l - support) / support <= 0.005)
                if highs:
                    resistance = max(highs)
            if support > 0:
                dist = (price - support) / support * 100
                if 2 <= touches <= 5 and 0 <= dist <= 3 and vol_ratio >= 0.5:
                    if resistance > price:
                        target1 = round(min(resistance, price * 1.10), 2)
                    else:
                        target1 = round(price * 1.10, 2)
                    target2 = round(price * 1.20, 2)
                    stop = round(price * 0.97, 2)
                    score = vol_ratio * 10 - dist
                    rebound_candidates.append({"sym": sym, "price": price, "change": change, "vol": vol_ratio, "t1": target1, "t2": target2, "stop": stop, "score": score, "support": support, "resistance": resistance, "touches": touches, "dist": dist})
        time.sleep(0.2)
    if failed >= 35:
        return "API_FAIL"
    strong_candidates = sorted(strong_candidates, key=lambda x: x["score"], reverse=True)[:max_strong]
    medium_candidates = sorted(medium_candidates, key=lambda x: x["score"], reverse=True)[:max_medium]
    rebound_candidates = sorted(rebound_candidates, key=lambda x: x["score"], reverse=True)[:max_rebound]
    strong, medium, rebound = [], [], []
    sent_now = 0
    for c in strong_candidates:
        if register_trade(c["sym"], c["price"], c["t1"], c["t2"], c["stop"], "قوية 🔥", chat_id):
            sent_now += 1
            strong.append(f"🔥 {c['sym']}\nالسعر: ${c['price']}\nالتغير: +{round(c['change'],2)}% | الحجم: {round(c['vol'],2)}x\n🎯 هدف أول: ${c['t1']} (+10%)\n🎯 هدف ثاني: ${c['t2']} (+20%)\n🛑 الوقف: ${c['stop']} (-3%)\n⏳ المدة: 48 ساعة")
    for c in medium_candidates:
        if register_trade(c["sym"], c["price"], c["t1"], c["t2"], c["stop"], "متوسطة ⚡", chat_id):
            sent_now += 1
            medium.append(f"⚡ {c['sym']}\nالسعر: ${c['price']}\nالتغير: {round(c['change'],2)}% | الحجم: {round(c['vol'],2)}x\n🎯 هدف أول: ${c['t1']} (+10%)\n🎯 هدف ثاني: ${c['t2']} (+20%)\n🛑 الوقف: ${c['stop']} (-3%)\n⏳ المدة: 48 ساعة")
    for c in rebound_candidates:
        if register_trade(c["sym"], c["price"], c["t1"], c["t2"], c["stop"], "ارتداد 🔄", chat_id):
            sent_now += 1
            rebound.append(f"🔄 {c['sym']}\nالسعر: ${c['price']}\nالدعم اليومي: ${round(c['support'],2)} | بعده: {round(c['dist'],2)}% | لمسه: {c['touches']} مرات\nالمقاومة: ${round(c['resistance'],2) if c['resistance'] else 0}\nالتغير: {round(c['change'],2)}% | الحجم: {round(c['vol'],2)}x\n🎯 هدف أول: ${c['t1']}\n🎯 هدف ثاني: ${c['t2']} (+20%)\n🛑 الوقف: ${c['stop']} (-3%)\n⏳ المدة: 48 ساعة")
    if not strong and not medium and not rebound:
        return None
    DAILY_SENT["sent"] += sent_now
    msg = f"📊 فحص السوق الأمريكي (30$ - 200$) - فحص تلقائي:\nأرسلنا اليوم: {DAILY_SENT['sent']}/10\n\n"
    if strong:
        msg += "🔥 فرص قوية (أقوى 5):\n" + "\n\n".join(strong) + "\n\n"
    if medium:
        msg += "⚡ فرص متوسطة (أقوى 2):\n" + "\n\n".join(medium) + "\n\n"
    if rebound:
        msg += "🔄 فرص ارتداد (أقوى 3):\n" + "\n\n".join(rebound) + "\n\n"
    msg += "📌 عند الهدف الأول (+10%): نبيع نص ونحرك الوقف لسعر الدخول\n📌 البوت بيتابع لمدة 48 ساعة وينبهك."
    return msg

def check_trades():
    while True:
        try:
            if NASDAQ_TRADES:
                now = datetime.now(timezone(timedelta(hours=3)))
                for tid in list(NASDAQ_TRADES.keys()):
                    t = NASDAQ_TRADES[tid]
                    chat_id = t["chat_id"] or LAST_CHAT_ID
                    q = get_quote("^NDX")
                    price = q.get("c", 0)
                    if price == 0:
                        continue
                    entry = t["entry"]
                    direction = t.get("direction", "long")
                    mins = int((now - t["start"]).total_seconds() / 60)
                    if direction == "long":
                        pnl = (price - entry) / entry * 100
                        if price >= t["target3"]:
                            NASDAQ_FINISHED["win"] += 1
                            send_telegram(chat_id, f"✅✅ نجحت فرصة الناسداك كاملة 📊 {tid}\n\nالدخول: {entry}\nهدف أول: {t['target1']} ✅\nهدف ثاني: {t['target2']} ✅\nهدف ثالث: {t['target3']} ✅ وصل له\nالسعر الآن: {round(price,2)}\nالربح الكلي: +{round(pnl,2)}%\nالمدة: {mins} دقيقة")
                            del NASDAQ_TRADES[tid]
                        elif price >= t["target2"] and t["stage"] == 1:
                            t["stage"] = 2
                            t["stop"] = t["target1"]
                            send_telegram(chat_id, f"🎯 وصل الهدف الثاني للناسداك 📊 {tid}\n\nالدخول: {entry}\nهدف ثاني: {t['target2']} ✅ وصل له\nالسعر الآن: {round(price,2)}\nالربح: +{round(pnl,2)}%\n\n✅ بعنا ثلث ثاني\n✅ حركت الوقف للهدف الأول {t['target1']}\n🎯 نكمل للهدف الثالث: {t['target3']} (+2%)")
                        elif price >= t["target1"] and t["stage"] == 0:
                            t["stage"] = 1
                            t["stop"] = entry
                            send_telegram(chat_id, f"🎯 وصل الهدف الأول للناسداك 📊 {tid}\n\nالدخول: {entry}\nهدف أول: {t['target1']} ✅ وصل له\nالسعر الآن: {round(price,2)}\nالربح: +{round(pnl,2)}%\n\n✅ بعنا ثلث\n✅ حركت الوقف لسعر الدخول {entry}\n🎯 نكمل للهدف الثاني: {t['target2']} (+1.5%)")
                        elif price <= t["stop"]:
                            if t["stage"] == 2:
                                NASDAQ_FINISHED["win"] += 1
                                send_telegram(chat_id, f"⚖️ خرجنا بربح من الناسداك 📊 {tid}\n\nالدخول: {entry}\nوصل الهدف الأول والثاني ✅ وبعنا ثلثين\nرجع للهدف الأول {t['target1']} وخرجنا من الثلث الأخير بربح")
                            elif t["stage"] == 1:
                                NASDAQ_FINISHED["win"] += 1
                                send_telegram(chat_id, f"⚖️ خرجنا متعادل من الناسداك 📊 {tid}\n\nالدخول: {entry}\nوصل الهدف الأول {t['target1']} ✅ وبعنا ثلث\nرجع لسعر الدخول {entry} وخرجنا بدون خسارة")
                            else:
                                NASDAQ_FINISHED["loss"] += 1
                                send_telegram(chat_id, f"🛑 ضرب الوقف للناسداك 📊 {tid}\n\nالدخول: {entry}\nالوقف: {t['stop']} 🛑 ضرب\nالسعر الآن: {round(price,2)}\nالخسارة: {round(pnl,2)}%")
                            del NASDAQ_TRADES[tid]
                        elif now >= t["expiry"]:
                            NASDAQ_FINISHED["expired"] += 1
                            send_telegram(chat_id, f"⏰ انتهت مدة فرصة الناسداك 📊 {tid}\n\nالدخول: {entry}\nالسعر عند الانتهاء: {round(price,2)}\nالنتيجة: {round(pnl,2)}% (ما وصل لا هدف ولا وقف)")
                            del NASDAQ_TRADES[tid]
                    else:
                        pnl = (entry - price) / entry * 100
                        if price <= t["target3"]:
                            NASDAQ_FINISHED["win"] += 1
                            send_telegram(chat_id, f"✅✅ نجح تنبيه النزول كامل 📊 {tid}\n\nالدخول (شورت): {entry}\nهدف أول نزول: {t['target1']} ✅\nهدف ثاني نزول: {t['target2']} ✅\nهدف ثالث نزول: {t['target3']} ✅ وصل له\nالسعر الآن: {round(price,2)}\nالربح الكلي: +{round(pnl,2)}%\nالمدة: {mins} دقيقة")
                            del NASDAQ_TRADES[tid]
                        elif price <= t["target2"] and t["stage"] == 1:
                            t["stage"] = 2
                            t["stop"] = t["target1"]
                            send_telegram(chat_id, f"🎯 وصل الهدف الثاني نزول 📊 {tid}\n\nالدخول: {entry}\nهدف ثاني: {t['target2']} ✅ وصل له\nالسعر الآن: {round(price,2)}\nالربح: +{round(pnl,2)}%\n\n✅ بعنا ثلث ثاني\n✅ حركت الوقف للهدف الأول {t['target1']}\n🎯 نكمل للهدف الثالث: {t['target3']} (-2%)")
                        elif price <= t["target1"] and t["stage"] == 0:
                            t["stage"] = 1
                            t["stop"] = entry
                            send_telegram(chat_id, f"🎯 وصل الهدف الأول نزول 📊 {tid}\n\nالدخول: {entry}\nهدف أول: {t['target1']} ✅ وصل له\nالسعر الآن: {round(price,2)}\nالربح: +{round(pnl,2)}%\n\n✅ بعنا ثلث\n✅ حركت الوقف لسعر الدخول {entry}\n🎯 نكمل للهدف الثاني: {t['target2']} (-1.5%)")
                        elif price >= t["stop"]:
                            if t["stage"] == 2:
                                NASDAQ_FINISHED["win"] += 1
                                send_telegram(chat_id, f"⚖️ خرجنا بربح من تنبيه النزول 📊 {tid}\n\nالدخول: {entry}\nوصل الهدف الأول والثاني ✅ وبعنا ثلثين\nرجع للهدف الأول {t['target1']} وخرجنا من الثلث الأخير بربح")
                            elif t["stage"] == 1:
                                NASDAQ_FINISHED["win"] += 1
                                send_telegram(chat_id, f"⚖️ خرجنا متعادل من تنبيه النزول 📊 {tid}\n\nالدخول: {entry}\nوصل الهدف الأول {t['target1']} ✅ وبعنا ثلث\nرجع لسعر الدخول {entry} وخرجنا بدون خسارة")
                            else:
                                NASDAQ_FINISHED["loss"] += 1
                                send_telegram(chat_id, f"🛑 ضرب الوقف لتنبيه النزول 📊 {tid}\n\nالدخول: {entry}\nالوقف: {t['stop']} 🛑 ضرب - يعني كسر المقاومة وطلع\nالسعر الآن: {round(price,2)}\nالخسارة: {round(pnl,2)}%")
                            del NASDAQ_TRADES[tid]
                        elif now >= t["expiry"]:
                            NASDAQ_FINISHED["expired"] += 1
                            send_telegram(chat_id, f"⏰ انتهت مدة تنبيه النزول 📊 {tid}\n\nالدخول: {entry}\nالسعر عند الانتهاء: {round(price,2)}\nالنتيجة: {round(pnl,2)}% (ما وصل لا هدف ولا وقف)")
                            del NASDAQ_TRADES[tid]
            if ACTIVE_TRADES:
                now = datetime.now(timezone(timedelta(hours=3)))
                for sym in list(ACTIVE_TRADES.keys()):
                    t = ACTIVE_TRADES[sym]
                    chat_id = t["chat_id"] or LAST_CHAT_ID
                    q = get_quote(sym)
                    price = q.get("c", 0)
                    if price == 0:
                        continue
                    entry = t["entry"]
                    pnl = (price - entry) / entry * 100
                    mins = int((now - t["start"]).total_seconds() / 60)
                    if price >= t["target2"]:
                        FINISHED_COUNT["win"] += 1
                        send_telegram(chat_id, f"✅✅ نجحت الفرصة كاملة {sym} {t['type']}\n\nالدخول: ${entry}\nهدف أول: ${t['target1']} ✅\nهدف ثاني: ${t['target2']} ✅ وصل له\nالسعر الآن: ${price}\nالربح الكلي: +{round(pnl,2)}%\nالمدة: {mins} دقيقة\n\n📊 الملخص: نجحت ✅ | الناجحة: {FINISHED_COUNT['win']} | الفاشلة: {FINISHED_COUNT['loss']}")
                        del ACTIVE_TRADES[sym]
                    elif price >= t["target1"] and t["stage"] == 0:
                        t["stage"] = 1
                        t["stop"] = entry
                        send_telegram(chat_id, f"🎯 وصل الهدف الأول {sym} {t['type']}\n\nالدخول: ${entry}\nهدف أول: ${t['target1']} ✅ وصل له\nالسعر الآن: ${price}\nالربح: +{round(pnl,2)}%\n\n✅ بعنا نص الكمية\n✅ حركت الوقف لسعر الدخول ${entry} - الحين ما فيه خسارة\n🎯 نكمل للهدف الثاني: ${t['target2']} (+20%)\nالمدة: {mins} دقيقة")
                    elif price <= t["stop"]:
                        if t["stage"] == 1:
                            FINISHED_COUNT["win"] += 1
                            send_telegram(chat_id, f"⚖️ خرجنا متعادل {sym} {t['type']}\n\nالدخول: ${entry}\nوصل الهدف الأول ${t['target1']} ✅ وبعنا نص\nرجع لسعر الدخول ${entry} وخرجنا من النص الثاني بدون خسارة\nالسعر الآن: ${price}\nالنتيجة: +5% تقريبا (نص الكمية ربحت 10%)\nالمدة: {mins} دقيقة\n\n📊 الملخص: متعادل ✅ | الناجحة: {FINISHED_COUNT['win']} | الفاشلة: {FINISHED_COUNT['loss']}")
                        else:
                            FINISHED_COUNT["loss"] += 1
                            send_telegram(chat_id, f"🛑 ضرب الوقف {sym} {t['type']}\n\nالدخول: ${entry}\nالوقف: ${t['stop']} 🛑 ضرب\nالسعر الآن: ${price}\nالخسارة: {round(pnl,2)}%\nالمدة: {mins} دقيقة\n\n📊 الملخص: فشلت ❌ | الناجحة: {FINISHED_COUNT['win']} | الفاشلة: {FINISHED_COUNT['loss']}")
                        del ACTIVE_TRADES[sym]
                    elif now >= t["expiry"]:
                        FINISHED_COUNT["expired"] += 1
                        send_telegram(chat_id, f"⏰ انتهت مدة الفرصة {sym} {t['type']}\n\nالدخول: ${entry}\nالسعر عند الانتهاء: ${price}\nالنتيجة: {round(pnl,2)}% (ما وصل لا هدف ولا وقف)\nالمدة: {mins} دقيقة\n\n📊 الملخص: انتهت بدون نتيجة | الناجحة: {FINISHED_COUNT['win']} | الفاشلة: {FINISHED_COUNT['loss']} | المنتهية: {FINISHED_COUNT['expired']}")
                        del ACTIVE_TRADES[sym]
        except Exception as e:
            print("check_trades error:", e)
        time.sleep(60)

def auto_scan_loop():
    counter = 0
    while True:
        try:
            time.sleep(5 * 60)
            if not LAST_CHAT_ID or not is_market_time():
                continue
            print("AUTO NASDAQ SCAN running...")
            result_nasdaq = scan_nasdaq(chat_id=LAST_CHAT_ID)
            if result_nasdaq and result_nasdaq not in ["CLOSED", "API_FAIL"]:
                send_telegram(LAST_CHAT_ID, result_nasdaq)
            counter += 1
            if counter >= 6:
                counter = 0
                print("AUTO SCAN running...")
                result = scan_market(chat_id=LAST_CHAT_ID)
                if result and result not in ["CLOSED", "API_FAIL"]:
                    send_telegram(LAST_CHAT_ID, result)
                else:
                    print("AUTO SCAN: no new opportunities")
        except Exception as e:
            print("auto_scan error:", e)

def poll_telegram():
    global LAST_CHAT_ID
    offset = 0
    while True:
        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates?offset={offset}&timeout=20"
            r = requests.get(url, timeout=30).json()
            for upd in r.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message", {})
                chat = msg.get("chat", {}).get("id")
                text = msg.get("text", "").strip().lower()
                if chat:
                    if LAST_CHAT_ID != chat:
                        LAST_CHAT_ID = chat
                    if text == "/start":
                        send_telegram(chat, "✅ البوت شغال\nيفحص كل 30 دقيقة - 10 في اليوم: قوية 5 / متوسطة 2 / ارتداد 3\nهدف أول 10% / هدف ثاني 20% / وقف 3%\n+ ناسداك: 3 صعود قبل الطلوع + 3 نزول قبل النزول - دعم ومقاومة 3 أيام\nارسل /scan عشان تفحص الحين\nارسل /debug عشان تشخيص\nارسل /status عشان SPY و QQQ\nارسل /active عشان تشوف الفرص اللي يتابعها الحين\nارسل /nasdaq عشان تفحص الناسداك لحاله")
                    elif text == "/status":
                        q_spy = get_quote("SPY")
                        q_qqq = get_quote("QQQ")
                        spy = q_spy.get("c", 0)
                        qqq = q_qqq.get("c", 0)
                        src = q_spy.get("src", "?")
                        if spy == 0 and qqq == 0:
                            send_telegram(chat, "❌ ما وصلت أسعار من الاثنين")
                        else:
                            send_telegram(chat, f"📊 الأسعار (مباشر - {src}):\nSPY: ${spy}\nQQQ: ${qqq}")
                    elif text == "/nasdaq":
                        send_telegram(chat, "📊 جاري فحص الناسداك...")
                        result = scan_nasdaq(chat_id=chat, force=True)
                        if result == "CLOSED":
                            send_telegram(chat, "⏰ السوق مقفل الحين")
                        elif result == "API_FAIL":
                            send_telegram(chat, "❌ ما وصل سعر الناسداك")
                        elif result is None:
                            send_telegram(chat, "📊 ما فيه فرصة ناسداك جديدة الحين - لا ارتداد من دعم 3 أيام ولا فشل عند مقاومة 3 أيام")
                        else:
                            send_telegram(chat, result)
                    elif text == "/active":
                        if not ACTIVE_TRADES and not NASDAQ_TRADES:
                            send_telegram(chat, "📭 ما فيه فرص فعالة الحين يتابعها البوت")
                        else:
                            m = "📌 الفرص الفعالة اللي يتابعها البوت:\n\n"
                            for tid, t in NASDAQ_TRADES.items():
                                q = get_quote("^NDX")
                                cur = q.get("c", 0)
                                if t.get("direction", "long") == "long":
                                    pnl = (cur - t["entry"]) / t["entry"] * 100 if cur else 0
                                else:
                                    pnl = (t["entry"] - cur) / t["entry"] * 100 if cur else 0
                                m += f"📊 الناسداك {tid} {t['type']}\nدخول: {t['entry']} | الآن: {round(cur,2)} ({round(pnl,2)}%)\nهدف1: {t['target1']} | هدف2: {t['target2']} | هدف3: {t['target3']} | وقف: {t['stop']}\n⏳ تنتهي: {t['expiry'].strftime('%d/%m %H:%M')}\n\n"
                            for sym, t in ACTIVE_TRADES.items():
                                q = get_quote(sym)
                                cur = q.get("c", 0)
                                pnl = (cur - t["entry"]) / t["entry"] * 100 if cur else 0
                                stage_txt = "✅ وصل الهدف الأول - الوقف على الدخول" if t["stage"] == 1 else "⏳ بانتظار الهدف الأول"
                                m += f"{sym} {t['type']}\nدخول: ${t['entry']} | الآن: ${cur} ({round(pnl,2)}%)\nهدف1: ${t['target1']} | هدف2: ${t['target2']} | وقف: ${t['stop']}\n{stage_txt}\n⏳ تنتهي: {t['expiry'].strftime('%d/%m %H:%M')}\n\n"
                            send_telegram(chat, m)
                    elif text == "/debug":
                        send_telegram(chat, "🔍 جاري تشخيص 40 شركة... بياخذ دقيقة تقريبا، انتظر")
                        send_telegram(chat, debug_scan(chat))
                    elif text == "/scan":
                        send_telegram(chat, "🔍 جاري فحص الناسداك + 40 شركة...")
                        result_n = scan_nasdaq(chat_id=chat, force=True)
                        if result_n == "CLOSED":
                            send_telegram(chat, "⏰ السوق مقفل الحين")
                        elif result_n and result_n not in ["CLOSED", "API_FAIL"]:
                            send_telegram(chat, result_n)
                        result = scan_market(chat_id=chat)
                        if result == "CLOSED":
                            send_telegram(chat, "⏰ السوق مقفل الحين")
                        elif result == "API_FAIL":
                            send_telegram(chat, "❌ ما وصلت أسعار من الاثنين")
                        elif result is None:
                            send_telegram(chat, "📊 ما فيه فرص جديدة الحين، البوت يتابع القديمة")
                        else:
                            send_telegram(chat, result)
        except Exception as e:
            print("poll error:", e)
        time.sleep(2)

threading.Thread(target=poll_telegram, daemon=True).start()
threading.Thread(target=check_trades, daemon=True).start()
threading.Thread(target=auto_scan_loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.getenv("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
