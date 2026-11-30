import os
import time
import requests
import threading
from datetime import datetime, timezone, timedelta
from flask import Flask

app = Flask(__name__)
@app.route('/')
def home():
    return "Bot is running"

TELEGRAM_TOKEN = os.getenv("BOT_TOKEN", "")
MARKETDATA_TOKEN = os.getenv("MARKETDATA_TOKEN", "")
LAST_CHAT_ID = 0

COMPANIES = [
    "AAPL","NVDA","AMD","INTC","MU","QCOM","CRM","UBER","ABNB","SHOP",
    "SQ","PYPL","COIN","HOOD","PLTR","SOFI","NIO","RIVN","F","GM",
    "BAC","C","WFC","XOM","PFE","BA","DAL","UAL","AAL","LUV",
    "M","BBY","TGT","MRNA","MARA","RIOT","LCID","CVX","AVGO","MSFT"
]

HEADERS = {"User-Agent": "Mozilla/5.0"}

def send_telegram(chat_id, text):
    if not TELEGRAM_TOKEN or not chat_id:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        requests.post(url, json={"chat_id": chat_id, "text": text}, timeout=10)
    except Exception as e:
        print("send error:", e)

# --- Yahoo - مباشر ---
def get_quote_yahoo(symbol):
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=1d"
        r = requests.get(url, headers=HEADERS, timeout=8).json()
        meta = r["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice", 0) or 0
        prev = meta.get("chartPreviousClose", 0) or meta.get("previousClose", 0) or 0
        vol = meta.get("regularMarketVolume", 0) or 0
        if price == 0:
            return {}
        return {"c": price, "pc": prev, "v": vol, "src": "yahoo"}
    except Exception as e:
        print(f"yahoo fail {symbol}: {e}")
        return {}

# --- MarketData - احتياط ---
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

# --- الدالة الرئيسية - ما تخلط بينهم ---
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
    # نحاول Yahoo أول
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=7d"
        r = requests.get(url, headers=HEADERS, timeout=8).json()
        result = r["chart"]["result"][0]
        vols = result["indicators"]["quote"][0].get("volume", [])
        vols = [v for v in vols if v is not None]
        if len(vols) >= 2:
            return {"v": vols}
    except:
        pass
    # احتياط MarketData
    try:
        if MARKETDATA_TOKEN:
            url = f"https://api.marketdata.app/v1/stocks/candles/D/{symbol}/?to={datetime.now().strftime('%Y-%m-%d')}&from={(datetime.now()-timedelta(days=10)).strftime('%Y-%m-%d')}"
            r = requests.get(url, headers={"Authorization": f"Bearer {MARKETDATA_TOKEN}"}, timeout=8).json()
            if r.get("s") == "ok":
                return {"v": r.get("v", [])}
    except:
        pass
    return {}

def get_intraday(symbol):
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=5m&range=1d"
        r = requests.get(url, headers=HEADERS, timeout=8).json()
        result = r["chart"]["result"][0]
        lows = result["indicators"]["quote"][0].get("low", [])
        lows = [l for l in lows if l is not None]
        if len(lows) >= 2:
            return {"l": lows}
    except:
        pass
    return {}

def is_market_time():
    saudi = datetime.now(timezone(timedelta(hours=3)))
    if saudi.weekday() >= 5:
        return False
    h = saudi.hour + saudi.minute/60
    return 17 <= h < 24

def scan_market():
    if not is_market_time():
        return "CLOSED"
    strong, medium, rebound = [], [], []
    failed = 0
    for sym in COMPANIES:
        q = get_quote(sym)
        price = q.get("c", 0)
        prev = q.get("pc", 0)
        if price == 0 or prev == 0:
            failed += 1
            continue
        if not (50 <= price <= 200):
            continue
        change = (price - prev) / prev * 100
        candle = get_candle(sym)
        vol_ratio = 1.0
        liquidity = 0
        if candle:
            vols = candle.get("v", [])
            if len(vols) >= 2 and vols[-2] > 0:
                vol_ratio = vols[-1] / vols[-2]
            if vols:
                liquidity = price * vols[-1]
        if liquidity < 10000000:
            continue
        if vol_ratio >= 1.5 and change > 0:
            target = round(price * 1.04, 2)
            stop = round(price * 0.97, 2)
            strong.append(f"🔥 {sym}\nالسعر: ${price}\nالتغير: +{round(change,2)}% | الحجم: {round(vol_ratio,2)}x\n🎯 الهدف: ${target}\n🛑 الوقف: ${stop}")
        elif vol_ratio >= 1.2 and change > 0:
            target = round(price * 1.025, 2)
            stop = round(price * 0.98, 2)
            medium.append(f"⚡ {sym}\nالسعر: ${price}\nالتغير: +{round(change,2)}% | الحجم: {round(vol_ratio,2)}x\n🎯 الهدف: ${target}\n🛑 الوقف: ${stop}")
        else:
            intra = get_intraday(sym)
            support = 0
            touches = 0
            if intra:
                lows = intra.get("l", [])
                if lows:
                    support = min(lows)
                    if support > 0:
                        touches = sum(1 for l in lows if abs(l - support) / support <= 0.005)
            if support > 0:
                dist = (price - support) / support * 100
                if touches >= 2 and 0 <= dist <= 2 and change > 0.3 and vol_ratio >= 1.2:
                    target = round(price * 1.03, 2)
                    stop = round(support * 0.99, 2)
                    rebound.append(f"🔄 {sym}\nالسعر: ${price}\nالدعم اليومي: ${round(support,2)} | بعده: {round(dist,2)}% | لمسه: {touches} مرات اليوم\nالتغير: +{round(change,2)}% | الحجم: {round(vol_ratio,2)}x\n🎯 الهدف: ${target}\n🛑 الوقف: ${stop} (تحت الدعم)")
        time.sleep(0.3)
    if failed >= 35:
        return "API_FAIL"
    if not strong and not medium and not rebound:
        return None
    msg = "📊 فحص السوق الأمريكي (50$ - 200$):\n\n"
    if strong:
        msg += "🔥 فرص قوية:\n" + "\n\n".join(strong) + "\n\n"
    if medium:
        msg += "⚡ فرص متوسطة:\n" + "\n\n".join(medium) + "\n\n"
    if rebound:
        msg += "🔄 فرص ارتداد من الدعم:\n" + "\n\n".join(rebound) + "\n\n"
    return msg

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
                        send_telegram(chat, "✅ البوت شغال\nارسل /scan عشان تفحص السوق\nارسل /status عشان SPY و QQQ")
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
                    elif text == "/scan":
                        send_telegram(chat, "🔍 جاري فحص 40 شركة...")
                        result = scan_market()
                        if result == "CLOSED":
                            send_telegram(chat, "⏰ السوق مقفل الحين")
                        elif result == "API_FAIL":
                            send_telegram(chat, "❌ ما وصلت أسعار من الاثنين")
                        elif result is None:
                            send_telegram(chat, "📊 ما فيه فرص الحين حسب الشروط (50$ - 200$)")
                        else:
                            send_telegram(chat, result)
        except Exception as e:
            print("poll error:", e)
        time.sleep(2)

threading.Thread(target=poll_telegram, daemon=True).start()

if __name__ == "__main__":
    port = int(os.getenv("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
