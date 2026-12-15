import os, json, math, requests
import pandas as pd
import numpy as np

ACTIVOS = ["OPUSDT", "LINKUSDT", "ATOMUSDT", "ZECUSDT", "NEARUSDT", "APTUSDT", "LTCUSDT"]
REGLAS = {
    "OPUSDT":   {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0},
    "LINKUSDT": {"step": 0.01,  "min_q": 0.01,  "min_n": 20.0},
    "ATOMUSDT": {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0},
    "ZECUSDT":  {"step": 0.001, "min_q": 0.001, "min_n": 5.0},
    "NEARUSDT": {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0},
    "APTUSDT":  {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0},
    "LTCUSDT":  {"step": 0.01,  "min_q": 0.01,  "min_n": 5.0}
}
PROTO = "https" + ":" + "//"

def enviar_telegram(msg):
    tk = os.getenv("TELEGRAM_TOKEN", "").strip()
    cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tk and cid:
        url = PROTO + "/".join(["api.telegram.org", "bot" + tk, "sendMessage"])
        try:
            requests.post(url, json={"chat_id": cid, "text": msg, "parse_mode": "Markdown"}, timeout=15)
        except Exception as e:
            print("Error Telegram:", e)

def cargar_estado():
    if os.path.exists("estado_bot.json"):
        try:
            with open("estado_bot.json", "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {"balance": 60.00, "ultimas_velas": {}, "posiciones": {}, "historial": []}

def guardar_estado(st):
    with open("estado_bot.json", "w") as f:
        json.dump(st, f, indent=2)
    if st["historial"]:
        pd.DataFrame(st["historial"]).to_csv("historial_trades.csv", index=False)

def ajustar_lote(sym, qty_t, precio):
    r = REGLAS[sym]
    qty = round(math.floor(qty_t / r["step"]) * r["step"], 6)
    return qty if (qty >= r["min_q"] and (qty * precio) >= r["min_n"]) else 0.0

def descargar_futuros_15m(sym, limite=220):
    try:
        url_b = PROTO + "/".join(["https://bybit.com", "v5", "market", "kline"])
        r = requests.get(url_b, params={"category": "linear", "symbol": sym, "interval": "15", "limit": min(limite, 1000)}, timeout=15)
        if r.status_code == 200:
            lista = r.json().get("result", {}).get("list", [])
            if lista:
                df = pd.DataFrame(list(reversed(lista)), columns=["open_time","open","high","low","close","volume","to"])[["open_time","open","high","low","close","volume"]].iloc[:-1].reset_index(drop=True)
                for col in ["open","high","low","close","volume"]: df[col] = df[col].astype(float)
                df["open_time"] = df["open_time"].astype(np.int64)
                return preparar_datos(df)
    except Exception:
        pass
    try:
        url_o = PROTO + "/".join(["https://okx.com", "api", "v5", "market", "candles"])
        r = requests.get(url_o, params={"instId": sym.replace("USDT", "-USDT-SWAP"), "bar": "15m", "limit": 220}, timeout=15)
        if r.status_code == 200:
            lista = r.json().get("data", [])
            if lista:
                df = pd.DataFrame(list(reversed(lista))).iloc[:-1, :6].reset_index(drop=True)
                df.columns = ["open_time","open","high","low","close","volume"]
                for col in ["open","high","low","close","volume"]: df[col] = df[col].astype(float)
                df["open_time"] = df["open_time"].astype(np.int64)
                return preparar_datos(df)
    except Exception:
        pass
    return pd.DataFrame()

def preparar_datos(df):
    df["dt_utc"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df["dt_vet"] = df["dt_utc"].dt.tz_convert("Etc/GMT+4")
    df["dt_ny"]  = df["dt_utc"].dt.tz_convert("America/New_York")
    return df

def evaluar_b01_short(df):
    opens, highs, lows = df["open"].values, df["high"].values, df["low"].values
    closes, vols = df["close"].values, df["volume"].values
    dts_v, dts_n = df["dt_vet"].tolist(), df["dt_ny"].tolist()
    sma20 = pd.Series(vols).rolling(20).mean().values
    alto_p = bajo_p = np.nan
    p_acum = p_caza = ba = False
    brujula, est_A, est_B, ra = "RANGO", None, None, 0
    sen_final = None

    for i in range(40, len(df)):
        dv, dn, o, h, l, c, v = dts_v[i], dts_n[i], opens[i], highs[i], lows[i], closes[i], vols[i]
        rv, cv = h - l, abs(c - o)
        en_acum = (dn.weekday() < 5) and (300 <= (dn.hour * 60 + dn.minute) < 480)
        en_caza = (dv.weekday() < 5) and (510 <= (dv.hour * 60 + dv.minute) < 1080)
        if en_acum:
            alto_p, bajo_p = (h, l) if (not p_acum or np.isnan(alto_p)) else (max(h, alto_p), min(l, bajo_p))
        p_acum = en_acum
        inicio_caza = en_caza and not p_caza
        if inicio_caza:
            est_A = est_B = None; ra = 0; ba = False
            rng10 = np.max(highs[i-40:i+1]) - np.min(lows[i-40:i+1])
            imp = ((c - opens[i-40]) / rng10) if rng10 > 0 else 0.0
            brujula = "BAJISTA" if imp < -0.30 else "RANGO"
        p_caza = en_caza
        if not en_caza or np.isnan(alto_p): continue

        peq = (rv > 0) and ((cv / rv) < 0.40)
        ra = (ra + 1) if ((l <= alto_p <= h) and peq) else 0
        if ra > 4: ba = True

        sen = None
        if est_A is not None:
            da, ea, ca, va = est_A
            if va + 1 > 8 or c > ea: est_A = None
            elif c < ca: sen, est_A = ("SHORT", ea, "A_Sweep"), None
            else: est_A = ("SHORT", ea, ca, va + 1)
        if sen is None and est_B is not None:
            db, sb, r_v, vb = est_B
            if vb + 1 > 8 or c > bajo_p: est_B = None
            elif h >= r_v and c < o: sen, est_B = ("SHORT", sb, "B_BOS"), None
            else: est_B = ("SHORT", sb, r_v, vb + 1)

        if i == len(df) - 1:
            sen_final = sen
            break
        v_ok = (not np.isnan(sma20[i])) and (v >= 1.20 * sma20[i])
        if not ba and h > alto_p and c < alto_p and rv > 0 and ((h - max(o, c)) / rv >= 0.40) and v_ok:
            est_A = ("SHORT", h, l, 0)
        fuerte = (rv > 0) and ((cv / rv) >= 0.60)
        if brujula == "BAJISTA" and c < bajo_p and fuerte and (h < lows[i-2]):
            est_B = ("SHORT", h, lows[i-2], 0)
    return sen_final

def ejecutar_ciclo():
    st = cargar_estado()
    for sym in ACTIVOS:
        df = descargar_futuros_15m(sym, 220)
        if df.empty or len(df) < 50: continue
        ult_ms = int(df["open_time"].iloc[-1])
        if ult_ms <= st.get("ultimas_velas", {}).get(sym, 0): continue
        vela = df.iloc[-1]
        h_vet = vela["dt_vet"].strftime("%Y-%m-%d %H:%M")
        h_tv = (vela["dt_vet"] + pd.Timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M")
        if sym in st["posiciones"]:
            p = st["posiciones"][sym]
            p["barras"] = p.get("barras", 0) + 1
            cerrar, xp, mot = False, float(vela["close"]), ""
            if vela["high"] >= p["sl"]: cerrar, xp, mot = True, p["sl"], "SL"
            elif vela["low"] <= p["tp"]: cerrar, xp, mot = True, p["tp"], "TP"
            elif p["barras"] >= 192: cerrar, xp, mot = True, float(vela["close"]), "48h"
            if cerrar:
                neto = ((p["ep"] - xp) * p["qty"]) - ((p["qty"] * p["ep"] + p["qty"] * xp) * 0.0005)
                st["balance"] = round(st["balance"] + neto, 2)
                st["historial"].append({"Activo": sym, "Dir": "SHORT", "Entrada": p["tin"], "Salida": h_vet, "Motivo": mot, "PyG": round(neto, 2), "Balance": st["balance"]})
                del st["posiciones"][sym]
                enviar_telegram(f"[CIERRE] *BOT 01 ({sym})*\nMotivo: `{mot}` | PyG: `${neto:+.2f}`\nBalance: `${st['balance']:.2f}` | VET: `{h_vet}`")
        sen = evaluar_b01_short(df)
        if sen is not None and sym not in st["posiciones"] and st["balance"] > 10.0:
            ds, sle, esc = sen
            c = float(vela["close"])
            slc = sle * 1.0015
            dist = abs(c - slc)
            if 0.0040 <= (dist / c) <= 0.0250:
                tp = c - (dist * 2.8)
                qty = ajustar_lote(sym, min((st["balance"] * 0.0040) / dist, (st["balance"] * 10.0) / c), c)
                if qty > 0:
                    st["posiciones"][sym] = {"dir": "SHORT", "ep": c, "sl": round(slc, 4), "tp": round(tp, 4), "qty": qty, "tin": h_vet, "barras": 0}
                    enviar_telegram(f"[ENTRADA] *BOT 01 - {sym}*\nLado: *SHORT* (`{esc}`)\nPrecio: `{c:.4f}` | SL: `{slc:.4f}` | TP: `{tp:.4f}`\nVET: `{h_vet}` | *TV: `{h_tv}`*")
        st.setdefault("ultimas_velas", {})[sym] = ult_ms
    guardar_estado(st)
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        enviar_telegram(f"[B01-Futuros] Test Shadow OK. Balance: `${st['balance']:.2f}`.")

if __name__ == "__main__":
    ejecutar_ciclo()
