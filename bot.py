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
    "AAPL","NVDA","AMD","INTC","MU","QCOM","CRM","UBER","ABNB","SHOP",
    "SQ","PYPL","COIN","HOOD","PLTR","SOFI","NIO","RIVN","F","GM",
    "BAC","C","WFC","XOM","PFE","BA","DAL","UAL","AAL","LUV",
    "M","BBY","TGT","MRNA","MARA","RIOT","LCID","CVX","AVGO","MSFT"
]

def send_telegram(chat_id, text):
    if not TELEGRAM_TOKEN or not chat_id:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        requests.post(url, json={"chat_id": chat_id, "text": text}, timeout=10)
    except Exception as e:
        print("send error:", e)

# --- Yahoo عبر yfinance - مباشر ---
def get_quote_yahoo(symbol):
    try:
        t = yf.Ticker(symbol)
        fi = t.fast_info
        price = float(fi.get("lastPrice", 0) or 0)
        prev = float(fi.get("previousClose", 0) or 0)
        vol = float(fi.get("lastVolume", 0) or 0)
        if price == 0:
            # محاولة ثانية من history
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
        if not h.empty and "Low" in h:
            lows = [float(v) for v in h["Low"].tolist() if v is not None]
            if len(lows) >= 2:
                return {"l": lows}
    except Exception as e:
        print(f"intraday yahoo fail {symbol}: {e}")
    try:
        if MARKETDATA_TOKEN:
            today = datetime.now().strftime('%Y-%m-%d')
            url = f"https://api.marketdata.app/v1/stocks/candles/5/{symbol}/?to={today}&from={today}"
            r = requests.get(url, headers={"Authorization": f"Bearer {MARKETDATA_TOKEN}"}, timeout=8).json()
            if r.get("s") == "ok":
                lows = r.get("l", [])
                if len(lows) >= 2:
                    return {"l": lows}
    except Exception as e:
        print(f"intraday marketdata fail {symbol}: {e}")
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
        if not (30 <= price <= 200):
            continue
        change = (price - prev) / prev * 100
        candle = get_candle(sym)
        vol_ratio = 1.0
        liquidity = 0
        if candle:
            vols = candle.get("v", [])
            if vols:
                # الحجم: حجم اليوم ضد متوسط آخر 5 أيام
                if len(vols) >= 6 and sum(vols[-6:-1]) > 0:
                    avg_vol = sum(vols[-6:-1]) / 5
                    vol_ratio = vols[-1] / avg_vol
                elif len(vols) >= 2 and vols[-2] > 0:
                    vol_ratio = vols[-1] / vols[-2]
                liquidity = price * vols[-1]
        if liquidity < 2000000:
            continue
        if vol_ratio >= 1.0 and change > 0:
            target = round(price * 1.04, 2)
            stop = round(price * 0.97, 2)
            strong.append(f"🔥 {sym}\nالسعر: ${price}\nالتغير: +{round(change,2)}% | الحجم: {round(vol_ratio,2)}x\n🎯 الهدف: ${target}\n🛑 الوقف: ${stop}")
        elif vol_ratio >= 0.6 and change > -2:
            target = round(price * 1.025, 2)
            stop = round(price * 0.98, 2)
            medium.append(f"⚡ {sym}\nالسعر: ${price}\nالتغير: {round(change,2)}% | الحجم: {round(vol_ratio,2)}x\n🎯 الهدف: ${target}\n🛑 الوقف: ${stop}")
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
                if touches >= 2 and 0 <= dist <= 3 and vol_ratio >= 0.5:
                    target = round(price * 1.03, 2)
                    stop = round(support * 0.99, 2)
                    rebound.append(f"🔄 {sym}\nالسعر: ${price}\nالدعم اليومي: ${round(support,2)} | بعده: {round(dist,2)}% | لمسه: {touches} مرات اليوم\nالتغير: {round(change,2)}% | الحجم: {round(vol_ratio,2)}x\n🎯 الهدف: ${target}\n🛑 الوقف: ${stop} (تحت الدعم)")
        time.sleep(0.2)
    if failed >= 35:
        return "API_FAIL"
    if not strong and not medium and not rebound:
        return None
    msg = "📊 فحص السوق الأمريكي (30$ - 200$):\n\n"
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
                            send_telegram(chat, "📊 ما فيه فرص الحين حسب الشروط (30$ - 200$)")
                        else:
                            send_telegram(chat, result)
        except Exception as e:
            print("poll error:", e)
        time.sleep(2)

threading.Thread(target=poll_telegram, daemon=True).start()

if __name__ == "__main__":
    port = int(os.getenv("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
