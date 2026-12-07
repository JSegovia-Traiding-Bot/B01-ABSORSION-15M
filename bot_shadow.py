import os, json, math, requests
import pandas as pd
import numpy as np

ACTIVOS = ["RENDERUSDT"]
REGLAS = {"RENDERUSDT": {"step": 0.1, "min_q": 0.1, "min_n": 5.0}}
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
    else:
        print("Alerta: Secretos TELEGRAM_TOKEN o TELEGRAM_CHAT_ID vacios.")

def descargar_binance_15m(sym, limite=200):
    endpoints = [
        PROTO + "/".join(["https://binance.com", "fapi", "v1", "klines"]),
        PROTO + "/".join(["data-api.binance.vision", "api", "v3", "klines"])
    ]
    raw = None
    for url in endpoints:
        try:
            r = requests.get(url, params={"symbol": sym, "interval": "15m", "limit": limite}, timeout=15)
            if r.status_code == 200 and isinstance(r.json(), list):
                raw = r.json()
                break
        except Exception:
            continue
    if not raw:
        return pd.DataFrame()
    df = pd.DataFrame(raw, columns=["open_time","open","high","low","close","volume","ct","qv","tr","tb","tq","ig"])
    df = df[["open_time", "open", "high", "low", "close", "volume"]].iloc[:-1].reset_index(drop=True)
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype(float)
    df["open_time"] = df["open_time"].astype(np.int64)
    df["dt_utc"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df["dt_vet"] = df["dt_utc"].dt.tz_convert("Etc/GMT+4")
    df["dt_ny"]  = df["dt_utc"].dt.tz_convert("America/New_York")
    return df

def cargar_estado():
    if os.path.exists("estado_bot.json"):
        try:
            with open("estado_bot.json", "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {"balance": 100.00, "ultima_vela_ms": 0, "posiciones": {}, "historial": [], "radar_dia": ""}

def guardar_estado(st):
    with open("estado_bot.json", "w") as f:
        json.dump(st, f, indent=2)
    if st["historial"]:
        pd.DataFrame(st["historial"]).to_csv("historial_trades.csv", index=False)

def ajustar_lote(sym, qty_t, precio):
    r = REGLAS[sym]
    qty = round(math.floor(qty_t / r["step"]) * r["step"], 6)
    return qty if (qty >= r["min_q"] and (qty * precio) >= r["min_n"]) else 0.0

def evaluar_vela_bot01(df):
    opens, highs, lows = df["open"].values, df["high"].values, df["low"].values
    closes, vols = df["close"].values, df["volume"].values
    dts_v, dts_n = df["dt_vet"].tolist(), df["dt_ny"].tolist()
    sma20 = pd.Series(vols).rolling(20).mean().values
    alto_p = bajo_p = np.nan
    p_acum = p_caza = ba = bb = False
    brujula, est_A, est_B, ra, rb = "RANGO", None, None, 0, 0
    sen_final, niv_hoy = None, (np.nan, np.nan, "RANGO", False)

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
            est_A = est_B = None; ra = rb = 0; ba = bb = False
            rng10 = np.max(highs[i-40:i+1]) - np.min(lows[i-40:i+1])
            imp = ((c - opens[i-40]) / rng10) if rng10 > 0 else 0.0
            brujula = "ALCISTA" if imp > 0.30 else ("BAJISTA" if imp < -0.30 else "RANGO")
        p_caza = en_caza
        if i == len(df) - 1:
            niv_hoy = (alto_p, bajo_p, brujula, inicio_caza)
        if not en_caza or np.isnan(alto_p): continue
        peq = (rv > 0) and ((cv / rv) < 0.40)
        ra = (ra + 1) if ((l <= alto_p <= h) and peq) else 0
        if ra > 4: ba = True
        rb = (rb + 1) if ((l <= bajo_p <= h) and peq) else 0
        if rb > 4: bb = True
        sen = None
        if est_A is not None:
            da, ea, ca, va = est_A
            if va + 1 > 8 or (da == "SHORT" and c > ea) or (da == "LONG" and c < ea): est_A = None
            elif (da == "SHORT" and c < ca) or (da == "LONG" and c > ca): sen, est_A = (da, ea, "A_Sweep"), None
            else: est_A = (da, ea, ca, va + 1)
        if sen is None and est_B is not None:
            db, sb, r_v, vb = est_B
            if vb + 1 > 8 or (db == "LONG" and c < alto_p) or (db == "SHORT" and c > bajo_p): est_B = None
            elif (db == "LONG" and l <= r_v and c > o) or (db == "SHORT" and h >= r_v and c < o): sen, est_B = (db, sb, "B_BOS"), None
            else: est_B = (db, sb, r_v, vb + 1)
        if i == len(df) - 1:
            sen_final = sen
            break
        v_ok = (not np.isnan(sma20[i])) and (v >= 1.20 * sma20[i])
        if not ba and h > alto_p and c < alto_p and rv > 0 and ((h - max(o, c)) / rv >= 0.40) and v_ok: est_A = ("SHORT", h, l, 0)
        elif not bb and l < bajo_p and c > bajo_p and rv > 0 and ((min(o, c) - l) / rv >= 0.40) and v_ok: est_A = ("LONG", l, h, 0)
        fuerte = (rv > 0) and ((cv / rv) >= 0.60)
        if not ba and brujula == "ALCISTA" and c > alto_p and fuerte and (l > highs[i-2]): est_B = ("LONG", l, highs[i-2], 0)
        elif not bb and brujula == "BAJISTA" and c < bajo_p and fuerte and (h < lows[i-2]): est_B = ("SHORT", h, lows[i-2], 0)
    return sen_final, niv_hoy

def ejecutar_ciclo():
    st = cargar_estado()
    df = descargar_binance_15m("RENDERUSDT", 200)
    if df.empty or len(df) < 50:
        print("Sin datos de Binance Futuros UM.")
        return

    ult_ms = int(df["open_time"].iloc[-1])
    if ult_ms <= st.get("ultima_vela_ms", 0):
        print("Vela ya procesada:", ult_ms)
        return

    vela = df.iloc[-1]
    h_vet = vela["dt_vet"].strftime("%Y-%m-%d %H:%M")
    h_tv  = (vela["dt_vet"] + pd.Timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M")

    # 1. Gestion de posicion abierta
    if "RENDERUSDT" in st["posiciones"]:
        p = st["posiciones"]["RENDERUSDT"]
        p["barras"] += 1
        cerrar, xp, mot = False, float(vela["close"]), ""
        if p["dir"] == "LONG":
            if vela["low"] <= p["sl"]: cerrar, xp, mot = True, p["sl"], "SL"
            elif vela["high"] >= p["tp"]: cerrar, xp, mot = True, p["tp"], "TP"
            elif p["barras"] >= 192: cerrar, xp, mot = True, float(vela["close"]), "48h"
        else:
            if vela["high"] >= p["sl"]: cerrar, xp, mot = True, p["sl"], "SL"
            elif vela["low"] <= p["tp"]: cerrar, xp, mot = True, p["tp"], "TP"
            elif p["barras"] >= 192: cerrar, xp, mot = True, float(vela["close"]), "48h"
        if cerrar:
            bruto = (xp - p["ep"]) * p["qty"] if p["dir"] == "LONG" else (p["ep"] - xp) * p["qty"]
            neto = bruto - ((p["qty"] * p["ep"] + p["qty"] * xp) * 0.0003)
            st["balance"] = round(st["balance"] + neto, 2)
            st["historial"].append({"Activo": "RENDERUSDT", "Dir": p["dir"], "Entrada": p["tin"],
                                    "Salida": h_vet, "Motivo": mot, "PyG": round(neto, 2), "Balance": st["balance"]})
            del st["posiciones"]["RENDERUSDT"]
            enviar_telegram(f"[CIERRE] *BOT 01 (RENDERUSDT)*\nMotivo: `{mot}` | PyG: `${neto:+.2f}`\nBalance Shadow: `${st['balance']:.2f}`\nVela VET: `{h_vet}` (TV: `{h_tv}`)")

    # 2. Evaluacion de Radar Diario y Nueva Entrada
    sen, (alto_p, bajo_p, brujula, ini_caza) = evaluar_vela_bot01(df)
    if ini_caza and not np.isnan(alto_p):
        enviar_telegram(f"[RADAR] *DIARIO BOT 01 - RENDERUSDT*\nBrujula 10H: `{brujula}`\nAlto Pre-NY: `{alto_p:.4f}` | Bajo Pre-NY: `{bajo_p:.4f}`\nHora VET: `{h_tv}`")

    if sen is not None and "RENDERUSDT" not in st["posiciones"] and st["balance"] > 15.0:
        ds, sle, esc = sen
        c = float(vela["close"])
        slc = sle * 0.9985 if ds == "LONG" else sle * 1.0015
        if 0.0040 <= (abs(c - slc) / c) <= 0.0250:
            tp = c + ((c - slc) * 2.8) if ds == "LONG" else c - ((slc - c) * 2.8)
            qty = ajustar_lote("RENDERUSDT", min((st["balance"] * 0.0075) / abs(c - slc), (st["balance"] * 10.0) / c), c)
            if qty > 0:
                st["posiciones"]["RENDERUSDT"] = {"dir": ds, "ep": c, "sl": round(slc, 4), "tp": round(tp, 4), "qty": qty, "tin": h_vet, "barras": 0}
                enviar_telegram(f"[ENTRADA] *BOT 01 - RENDERUSDT*\nLado: *{ds}* (`{esc}`)\nPrecio: `{c:.4f}` | SL: `{slc:.4f}` | TP: `{tp:.4f}`\nVela Gatillo VET: `{h_vet}` | *Hora TV: `{h_tv}`*")

    st["ultima_vela_ms"] = ult_ms
    guardar_estado(st)

if __name__ == "__main__":
    ejecutar_ciclo()
