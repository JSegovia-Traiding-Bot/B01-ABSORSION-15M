import os, json, math, requests
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta

ACTIVOS = ["ETHUSDT", "XRPUSDT", "LINKUSDT", "RENDERUSDT"]
REGLAS = {
    "ETHUSDT":    {"step": 0.001, "min_q": 0.001, "min_n": 20.0},
    "XRPUSDT":    {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0},
    "LINKUSDT":   {"step": 0.01,  "min_q": 0.01,  "min_n": 20.0},
    "RENDERUSDT": {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0}
}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
PROTO = "https" + ":" + "//"

def enviar_telegram(msg):
    tk = os.getenv("TELEGRAM_TOKEN", "").strip()
    cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tk and cid:
        host = ".".join(["api", "telegram", "org"])
        url = PROTO + "/".join([host, "bot" + tk, "sendMessage"])
        try:
            requests.post(url, json={"chat_id": cid, "text": msg, "parse_mode": "Markdown"}, timeout=15)
        except Exception as e:
            print("Error Telegram:", e)

def descargar_velas_futuros(sym):
    # 1. MEXC Futuros Perpetuos USDT
    mx_sym = sym.replace("USDT", "_USDT")
    host_mx = ".".join(["contract", "mexc", "com"])
    url_mx = PROTO + "/".join([host_mx, "api", "v1", "contract", "kline", mx_sym])
    try:
        r = requests.get(url_mx, params={"interval": "Min15"}, headers=HEADERS, timeout=15).json()
        d = r.get("data", {})
        if d and "time" in d and len(d["time"]) >= 60:
            df = pd.DataFrame({
                "open_time": [int(t) * 1000 for t in d["time"]],
                "open": d["open"], "high": d["high"], "low": d["low"],
                "close": d["close"], "volume": d["vol"]
            })
            df = df.drop_duplicates("open_time").sort_values("open_time").reset_index(drop=True)
            for col in ["open", "high", "low", "close", "volume"]:
                df[col] = df[col].astype(float)
            df = df.iloc[:-1].reset_index(drop=True)
            df["dt_utc"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
            df["dt_vet"] = df["dt_utc"] - timedelta(hours=4)
            df["dt_ny"]  = df["dt_utc"].dt.tz_convert("America/New_York")
            return df
    except Exception as e:
        print("Aviso MEXC Futures:", sym, e)

    # 2. Respaldo KuCoin Futuros Perpetuos USDT
    kc_sym = sym + "M"
    host_kc = ".".join(["api-futures", "kucoin", "com"])
    url_kc = PROTO + "/".join([host_kc, "api", "v1", "kline", "query"])
    ahora_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    inicio_ms = ahora_ms - (150 * 15 * 60 * 1000)
    r2 = requests.get(url_kc, params={"symbol": kc_sym, "granularity": 15, "from": inicio_ms, "to": ahora_ms}, headers=HEADERS, timeout=15).json()
    filas = r2.get("data", [])
    if not filas:
        raise RuntimeError(f"Sin datos de Futuros Perpetuos USDT para {sym}")
    df = pd.DataFrame(filas, columns=["open_time", "open", "high", "low", "close", "volume"])
    df["open_time"] = df["open_time"].astype(np.int64)
    df = df.drop_duplicates("open_time").sort_values("open_time").reset_index(drop=True)
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype(float)
    df = df.iloc[:-1].reset_index(drop=True)
    df["dt_utc"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df["dt_vet"] = df["dt_utc"] - timedelta(hours=4)
    df["dt_ny"]  = df["dt_utc"].dt.tz_convert("America/New_York")
    return df

def ajustar_lote(sym, qty_t, precio):
    r = REGLAS[sym]
    qty = round(math.floor(qty_t / r["step"]) * r["step"], 6)
    return qty if (qty >= r["min_q"] and (qty * precio) >= r["min_n"]) else 0.0

def cargar_estado():
    if os.path.exists("estado_bot.json"):
        with open("estado_bot.json", "r") as f:
            return json.load(f)
    return {"balance": 100.00, "ultima_vela_ms": 0, "posiciones": {}, "historial": [], "iniciado": False}

def guardar_estado(st):
    with open("estado_bot.json", "w") as f:
        json.dump(st, f, indent=2)
    if st["historial"]:
        pd.DataFrame(st["historial"]).to_csv("historial_trades.csv", index=False)
def revisar_cierre(st, sym, row):
    pos = st["posiciones"][sym]
    pos["barras"] += 1
    h, l, c, dt_v = row["high"], row["low"], row["close"], row["dt_vet"]
    cerrar, exit_p, mot = False, c, ""
    if pos["dir"] == "LONG":
        if l <= pos["sl"]: cerrar, exit_p, mot = True, pos["sl"], "SL_Estructural"
        elif h >= pos["tp"]: cerrar, exit_p, mot = True, pos["tp"], "TP_2.8R"
        elif pos["barras"] >= 192: cerrar, exit_p, mot = True, c, "Tiempo_48h"
    else:
        if h >= pos["sl"]: cerrar, exit_p, mot = True, pos["sl"], "SL_Estructural"
        elif l <= pos["tp"]: cerrar, exit_p, mot = True, pos["tp"], "TP_2.8R"
        elif pos["barras"] >= 192: cerrar, exit_p, mot = True, c, "Tiempo_48h"

    if cerrar:
        mult = 1.0 if pos["dir"] == "LONG" else -1.0
        pnl_b = (exit_p - pos["entry"]) * pos["qty"] * mult
        if mot == "SL_Estructural":
            pnl_b = min(pnl_b, 0.0)
        com = (pos["qty"] * pos["entry"] + pos["qty"] * exit_p) * 0.0003
        pnl_n = round(pnl_b - com, 2)
        st["balance"] = round(st["balance"] + pnl_n, 2)
        st["historial"].append({
            "Activo": sym, "Escenario": pos["esc"], "Dir": pos["dir"],
            "Entrada_VET": pos["t_in"], "Salida_VET": dt_v.strftime("%Y-%m-%d %H:%M"),
            "P_In": pos["entry"], "P_Out": round(exit_p, 5), "Motivo": mot,
            "PyG_USDT": pnl_n, "Balance_USDT": st["balance"]
        })
        del st["posiciones"][sym]
        icono = "🟢" if pnl_n > 0 else "🔴"
        enviar_telegram(
            f"{icono} *CIERRE {sym} ({mot})*\n"
            f"• Dir: *{pos['dir']}* | Salida: `${round(exit_p, 5)}`\n"
            f"• PyG Neto: `${pnl_n:+.2f} USDT`\n"
            f"• Balance Actual: `${st['balance']:.2f} USDT`"
        )

def evaluar_entrada(st, sym, df):
    row = df.iloc[-1]
    c, dt_v, dt_n = row["close"], row["dt_vet"], row["dt_ny"]
    en_caza = (dt_v.weekday() < 5) and (510 <= (dt_v.hour * 60 + dt_v.minute) < 1080)
    if not en_caza:
        return

    df_hoy = df[df["dt_ny"].dt.date == dt_n.date()]
    df_pm = df_hoy[(df_hoy["dt_ny"].dt.hour * 60 + df_hoy["dt_ny"].dt.minute >= 300) &
                   (df_hoy["dt_ny"].dt.hour * 60 + df_hoy["dt_ny"].dt.minute < 480)]
    if df_pm.empty:
        return
    alto_p, bajo_p = df_pm["high"].max(), df_pm["low"].min()

    idx_ap = df[df["dt_vet"] == dt_v.replace(hour=8, minute=30, second=0, microsecond=0)].index
    if len(idx_ap) == 0 or int(idx_ap.item(0)) < 40:
        return
    ia = int(idx_ap.item(0))
    rng10 = df["high"].iloc[ia-40:ia+1].max() - df["low"].iloc[ia-40:ia+1].min()
    imp = ((df["close"].iloc[ia] - df["open"].iloc[ia-40]) / rng10) if rng10 > 0 else 0.0
    brujula = "ALCISTA" if imp > 0.30 else ("BAJISTA" if imp < -0.30 else "RANGO")

    sma20 = df["volume"].rolling(20).mean().values
    est_A, est_B, ra, rb, ba, bb = None, None, 0, 0, False, False
    senal_final = None

    for k in range(ia, len(df)):
        rk = df.iloc[k]
        ok, hk, lk, ck, vk = rk["open"], rk["high"], rk["low"], rk["close"], rk["volume"]
        rvk, cvk = hk - lk, abs(ck - ok)
        peq = (rvk > 0) and ((cvk / rvk) < 0.40)
        ra = (ra + 1) if ((lk <= alto_p <= hk) and peq) else 0
        if ra > 4: ba = True
        rb = (rb + 1) if ((lk <= bajo_p <= hk) and peq) else 0
        if rb > 4: bb = True

        s_k = None
        if est_A is not None:
            da, ea, ca, va = est_A
            if va + 1 > 8 or (da == "SHORT" and ck > ea) or (da == "LONG" and ck < ea): est_A = None
            elif (da == "SHORT" and ck < ca) or (da == "LONG" and ck > ca): s_k, est_A = (da, ea, "A_Sweep_Abs"), None
            else: est_A = (da, ea, ca, va + 1)

        if s_k is None and est_B is not None:
            db, sb, rb_v, vb = est_B
            if vb + 1 > 8 or (db == "LONG" and ck < alto_p) or (db == "SHORT" and ck > bajo_p): est_B = None
            elif (db == "LONG" and lk <= rb_v and ck > ok) or (db == "SHORT" and hk >= rb_v and ck < ok): s_k, est_B = (db, sb, "B_BOS_Retest"), None
            else: est_B = (db, sb, rb_v, vb + 1)

        if k == len(df) - 1:
            senal_final = s_k
            break

        v_ok = (not np.isnan(sma20[k])) and (vk >= 1.20 * sma20[k])
        if not ba and hk > alto_p and ck < alto_p and rvk > 0 and ((hk - max(ok, ck)) / rvk >= 0.40) and v_ok: est_A = ("SHORT", hk, lk, 0)
        elif not bb and lk < bajo_p and ck > bajo_p and rvk > 0 and ((min(ok, ck) - lk) / rvk >= 0.40) and v_ok: est_A = ("LONG", lk, hk, 0)
        fuerte = (rvk > 0) and ((cvk / rvk) >= 0.60)
        if not ba and brujula == "ALCISTA" and ck > alto_p and fuerte and (lk > df["high"].iloc[k-2]): est_B = ("LONG", lk, df["high"].iloc[k-2], 0)
        elif not bb and brujula == "BAJISTA" and ck < bajo_p and fuerte and (hk < df["low"].iloc[k-2]): est_B = ("SHORT", hk, df["low"].iloc[k-2], 0)

    if senal_final is not None and st["balance"] > 15.0:
        ds, sle, esc = senal_final
        abiertas = st["posiciones"].values()
        if len(abiertas) < 4 and sum(1 for p in abiertas if p["dir"] == ds) < 2:
            slc = sle * 0.9985 if ds == "LONG" else sle * 1.0015
            if 0.0040 <= (abs(c - slc) / c) <= 0.0250:
                qty_t = min((st["balance"] * 0.0075) / abs(c - slc), (st["balance"] * 10.0) / c)
                qty_r = ajustar_lote(sym, qty_t, c)
                if qty_r > 0:
                    tpc = c + ((c - slc) * 2.8) if ds == "LONG" else c - ((slc - c) * 2.8)
                    st["posiciones"][sym] = {
                        "dir": ds, "esc": esc, "entry": round(c, 5), "sl": round(slc, 5), "tp": round(tpc, 5),
                        "qty": qty_r, "t_in": dt_v.strftime("%Y-%m-%d %H:%M"), "barras": 0
                    }
                    enviar_telegram(
                        f"⚡ *NUEVA ENTRADA SHADOW*\n"
                        f"• Activo: `{sym}` | Dir: *{ds}*\n"
                        f"• Escenario: `{esc}` | Brújula: `{brujula}`\n"
                        f"• Entrada: `${round(c, 5)}` | SL: `${round(slc, 5)}` | TP: `${round(tpc, 5)}`\n"
                        f"• Lote: `{qty_r}` | Balance: `${st['balance']:.2f} USDT`"
                    )

def ejecutar_ciclo():
    st = cargar_estado()
    if not st["iniciado"]:
        st["iniciado"] = True
        enviar_telegram("🚀 *BOT SMC ABSORCIÓN V1.0 INICIADO*\n• Modo: *Shadow ($100.00 USDT)*\n• Activos: `ETH, XRP, LINK, RENDER` (15m Futuros USDT)")
    dfs = {sym: descargar_velas_futuros(sym) for sym in ACTIVOS}
    ts_actual = int(dfs["ETHUSDT"]["open_time"].iloc[-1])
    if ts_actual <= st["ultima_vela_ms"]:
        print("Vela ya procesada.")
        return
    for sym in ACTIVOS:
        if sym in st["posiciones"]:
            revisar_cierre(st, sym, dfs[sym].iloc[-1])
        else:
            evaluar_entrada(st, sym, dfs[sym])
    st["ultima_vela_ms"] = ts_actual
    guardar_estado(st)
    print(f"Ciclo OK | Balance: ${st['balance']:.2f} USDT")

if __name__ == "__main__":
    ejecutar_ciclo()
