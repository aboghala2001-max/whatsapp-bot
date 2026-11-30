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
API_TOKEN = os.getenv("MARKETDATA_TOKEN", "") or os.getenv("FINNHUB_API_KEY", "")
LAST_CHAT_ID = 0

print("BOT_TOKEN found:", bool(TELEGRAM_TOKEN))
print("MARKETDATA found:", bool(API_TOKEN))
print("MARKETDATA key start:", API_TOKEN[:4] if API_TOKEN else "EMPTY")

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

def get_quote(symbol):
    try:
        url = f"https://api.marketdata.app/v1/stocks/quotes/{symbol}/?token={API_TOKEN}"
        r = requests.get(url, timeout=10).json()
        print(f"QUOTE {symbol}: {r}")
        if r.get("s") != "ok":
            return {}
        price = r.get("last", 0) or r.get("close", 0) or 0
        prev = r.get("previousClose", 0) or r.get("prevClose", 0) or 0
        return {"c": price, "pc": prev, "v": r.get("volume", 0)}
    except Exception as e:
        print("price error:", e)
        return {}

def get_candle(symbol):
    try:
        now = int(time.time())
        url = f"https://api.marketdata.app/v1/stocks/candles/D/{symbol}/?from={now-7*86400}&to={now}&token={API_TOKEN}"
        r = requests.get(url, timeout=10).json()
        if r.get("s") == "ok" and len(r.get("v", [])) >= 2:
            return r
        return {}
    except:
        return {}

def get_intraday(symbol):
    try:
        now = int(time.time())
        url = f"https://api.marketdata.app/v1/stocks/candles/5/{symbol}/?from={now-86400}&to={now}&token={API_TOKEN}"
        r = requests.get(url, timeout=10).json()
        if r.get("s") == "ok" and len(r.get("l", [])) >= 2:
            return r
        return {}
    except:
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
                        spy = get_quote("SPY").get("c", 0)
                        qqq = get_quote("QQQ").get("c", 0)
                        if spy == 0 and qqq == 0:
                            send_telegram(chat, "❌ ما وصلت أسعار من MarketData\nتأكد من MARKETDATA_TOKEN في Render")
                        else:
                            send_telegram(chat, f"📊 الأسعار:\nSPY: ${spy}\nQQQ: ${qqq}")
                    elif text == "/scan":
                        send_telegram(chat, "🔍 جاري فحص 40 شركة...")
                        result = scan_market()
                        if result == "CLOSED":
                            send_telegram(chat, "⏰ السوق مقفل الحين")
                        elif result == "API_FAIL":
                            send_telegram(chat, "❌ ما وصلت أسعار من MarketData\nتأكد من MARKETDATA_TOKEN في Render")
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
