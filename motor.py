"""
MOTOR DE VALORACIÓN — PER x BPA normalizado (5 años) + margen de seguridad
==========================================================================

Uso:
    python motor.py                -> actualización normal (precios cada día, fundamentales si tienen > 7 días)
    python motor.py --completo     -> fuerza volver a descargar todos los fundamentales
    python motor.py --limite 30    -> solo las 30 primeras empresas (para probar rápido)

Genera:
    datos/fundamentales.csv   BPA anuales, PER histórico, sector, deuda... (se refresca cada 7 días)
    datos/precios.csv         último precio (cada día)
    valoracion.xlsx           el Excel con fórmulas vivas, parámetros y ranking
"""
from __future__ import annotations

import argparse
import os
import datetime as dt
import io
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATOS = BASE / "datos"
DATOS.mkdir(exist_ok=True)
F_FUND = DATOS / "fundamentales.csv"
F_PREC = DATOS / "precios.csv"
F_UNIV_EXTRA = BASE / "universo_extra.csv"
F_EXCEL = BASE / "valoracion.xlsx"
WEB = BASE / "docs"            # carpeta que publica GitHub Pages

N_ANIOS = 5            # años de BPA para normalizar

# La SEC (EDGAR) da 5+ años exactos de BPA de empresas de EE. UU. gratis, pero exige un email de contacto
# en las peticiones. PON AQUÍ TU EMAIL (no se publica en ningún sitio, solo se envía a la SEC):
SEC_EMAIL = os.environ.get("SEC_EMAIL") or "pon-tu-email@ejemplo.com"
DIAS_FUNDAMENTALES = 7  # cada cuántos días se vuelven a bajar los fundamentales
MAX_MINUTOS_FUND = float(os.environ.get("MAX_MINUTOS_FUND", "0") or 0)  # 0 = sin límite; el robot usa 75

# Parámetros por defecto (se pueden cambiar luego en el Excel y en la app)
PARAMS_DEFECTO = {
    "metodo_per": "Histórico",   # "Histórico" (PER medio propio) o "Fijo"
    "per_fijo": 15.0,
    "per_min": 8.0,
    "per_max": 25.0,
    "mos_comprar": 0.30,
    "mos_vigilar": 0.15,
    "ratio_ttm_min": 0.70,
    "de_max": 2.0,
    "anios_min": 4,
}

# ----------------------------------------------------------------------------- universo
def _leer_wiki(url: str, nombre_indice: str, minimo: int) -> pd.DataFrame:
    import requests
    html = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (radar-valor)"}, timeout=30).text
    for t in pd.read_html(io.StringIO(html)):
        cols = [str(c) for c in t.columns]
        col = next((c for c in ("Symbol", "Ticker", "Ticker symbol") if c in cols), None)
        if col and len(t) >= minimo:
            df = pd.DataFrame({"ticker": t[col].astype(str).str.strip().str.replace(".", "-", regex=False)})
            df["indice"] = nombre_indice
            df["region"] = "EE. UU."
            return df
    raise ValueError(f"No encuentro la tabla en {url}")


def cargar_universo() -> pd.DataFrame:
    partes = []
    cache = DATOS / "universo_usa.csv"
    trozos = []
    for url, nombre, minimo in (("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "S&P 500", 400),):
        try:
            trozos.append(_leer_wiki(url, nombre, minimo))
        except Exception as e:
            print(f"[aviso] No pude leer {nombre} de Wikipedia ({e}).")
    if trozos:
        usa = pd.concat(trozos).drop_duplicates("ticker", keep="first")
        usa.to_csv(cache, index=False)
    else:  # sin internet o Wikipedia cambia el formato -> usa la última lista guardada
        print("[aviso] Uso la última lista de EE. UU. guardada.")
        usa = pd.read_csv(cache) if cache.exists() else pd.DataFrame(columns=["ticker", "indice", "region"])
    partes.append(usa)
    if F_UNIV_EXTRA.exists():
        partes.append(pd.read_csv(F_UNIV_EXTRA))
    return pd.concat(partes).drop_duplicates("ticker", keep="first").reset_index(drop=True)


# ----------------------------------------------------------------------------- descarga
_fx_cache: dict[str, float] = {}


def _fx(de: str, a: str) -> float:
    """Tipo de cambio para pasar importes en divisa `de` a divisa `a`."""
    if not de or not a or de == a:
        return 1.0
    clave = f"{de}{a}"
    if clave not in _fx_cache:
        import yfinance as yf
        h = yf.Ticker(f"{de}{a}=X").history(period="5d")
        _fx_cache[clave] = float(h["Close"].dropna().iloc[-1]) if len(h) else np.nan
    return _fx_cache[clave]


def _fila_eps(df: pd.DataFrame) -> pd.Series | None:
    if df is None or df.empty:
        return None
    for fila in ("Diluted EPS", "DilutedEPS", "Basic EPS", "BasicEPS"):
        if fila in df.index:
            s = pd.to_numeric(df.loc[fila], errors="coerce").dropna()
            if len(s):
                return s
    return None


# ---- SEC EDGAR (solo EE. UU.)
import threading
_sec_lock = threading.RLock()       # reentrante: _sec_cik llama a _sec_get con el lock tomado
_sec_ultimo = [0.0]
_sec_ciks: dict[str, int] | None = None


def _sec_get(url: str):
    import requests
    with _sec_lock:                       # la SEC permite máx. 10 peticiones/segundo
        espera = 0.15 - (time.time() - _sec_ultimo[0])
        if espera > 0:
            time.sleep(espera)
        _sec_ultimo[0] = time.time()
    r = requests.get(url, headers={"User-Agent": f"ValoracionPersonal {SEC_EMAIL}"}, timeout=30)
    r.raise_for_status()
    return r.json()


def _sec_cik(ticker: str) -> int | None:
    global _sec_ciks
    if _sec_ciks is None:
        with _sec_lock:
            if _sec_ciks is None:
                try:
                    j = _sec_get("https://www.sec.gov/files/company_tickers.json")
                    _sec_ciks = {v["ticker"].upper().replace(".", "-"): int(v["cik_str"]) for v in j.values()}
                except Exception as e:
                    print(f"[aviso] SEC no disponible ({e}); uso solo Yahoo.")
                    _sec_ciks = {}
    return _sec_ciks.get(ticker.upper())


def eps_sec(ticker: str) -> pd.Series | None:
    """BPA anual (10-K) de la SEC: Serie indexada por fecha de cierre, de antiguo a reciente."""
    cik = _sec_cik(ticker)
    if not cik:
        return None
    facts = _sec_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json").get("facts", {}).get("us-gaap", {})
    for concepto in ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted", "EarningsPerShareBasic"):
        filas = facts.get(concepto, {}).get("units", {}).get("USD/shares", [])
        d = pd.DataFrame(filas)
        if d.empty or "start" not in d:
            continue
        d = d[d["form"].astype(str).str.startswith("10-K") & d["start"].notna()]
        dur = (pd.to_datetime(d["end"]) - pd.to_datetime(d["start"])).dt.days
        d = d[(dur > 330) & (dur < 400)]                       # solo periodos anuales
        if d.empty:
            continue
        d = d.sort_values("filed").drop_duplicates("end", keep="last")   # última versión (reexpresiones)
        s = pd.Series(d["val"].astype(float).values, index=pd.to_datetime(d["end"])).sort_index()
        if len(s) >= 3:
            return s.iloc[-N_ANIOS:]
    return None


def _fila(df: pd.DataFrame, nombres) -> pd.Series | None:
    for n in nombres:
        if df is not None and not df.empty and n in df.index:
            s = pd.to_numeric(df.loc[n], errors="coerce")
            if s.notna().any():
                return s
    return None


def bpa_desde_cuentas(df: pd.DataFrame, acciones_actuales) -> pd.Series | None:
    """BPA por ejercicio. Usa la fila de BPA si viene rellena; si no, beneficio atribuible / acciones diluidas medias
    (o, si faltan, acciones actuales). Devuelve Serie de antiguo a reciente sin huecos."""
    if df is None or df.empty:
        return None
    eps = _fila(df, ("Diluted EPS", "DilutedEPS", "Basic EPS", "BasicEPS"))
    bn = _fila(df, ("Diluted NI Availto Com Stockholders", "Net Income Common Stockholders", "Net Income"))
    acc = _fila(df, ("Diluted Average Shares", "Basic Average Shares"))
    calc = None
    if bn is not None:
        den = acc if acc is not None else pd.Series(acciones_actuales, index=bn.index, dtype=float)
        if acc is not None and acciones_actuales:      # años sin dato de acciones medias -> acciones actuales
            den = den.fillna(float(acciones_actuales))
        calc = bn / den.replace(0, np.nan)
    if eps is not None and calc is not None:
        eps = eps.fillna(calc)                           # completa huecos de la fila oficial
    elif eps is None:
        eps = calc
    if eps is None:
        return None
    eps = eps.dropna()
    eps.index = pd.to_datetime(eps.index)
    return eps.sort_index() if len(eps) else None


def descargar_fundamentales(ticker: str) -> dict | None:
    import yfinance as yf
    for intento in range(3):
        try:
            t = yf.Ticker(ticker)
            info = t.info or {}
            acciones = info.get("sharesOutstanding") or info.get("impliedSharesOutstanding")
            eps = bpa_desde_cuentas(t.get_income_stmt(freq="yearly", pretty=True), acciones)
            if eps is None:
                return {"ticker": ticker, "error": "sin BPA"}
            eps = eps.sort_index().iloc[-N_ANIOS:]          # de más antiguo a más reciente
            fuente = "Yahoo"
            if "." not in ticker:                           # EE. UU.: intenta la SEC (5 años exactos)
                try:
                    s_sec = eps_sec(ticker)
                    if s_sec is not None and len(s_sec) >= len(eps) and s_sec.index[-1] >= eps.index[-1] - pd.Timedelta(days=45):
                        eps, fuente = s_sec, "SEC 10-K"
                except Exception:
                    pass

            div_px = info.get("currency") or ""
            div_fin = info.get("financialCurrency") or div_px
            factor_px = 0.01 if div_px in ("GBp", "GBX", "ILA", "ZAc") else 1.0   # cotiza en peniques
            div_px_real = {"GBp": "GBP", "GBX": "GBP", "ILA": "ILS", "ZAc": "ZAR"}.get(div_px, div_px)
            fx = _fx(div_fin, div_px_real)
            eps = eps * fx

            try:
                ttm = bpa_desde_cuentas(t.ttm_income_stmt, acciones)
            except Exception:
                ttm = None
            eps_ttm = float(ttm.iloc[-1]) * fx if ttm is not None else (info.get("trailingEps") or np.nan)

            # PER histórico: precio al cierre de cada ejercicio / BPA de ese ejercicio
            hist = t.history(period=f"{N_ANIOS + 1}y", auto_adjust=False)["Close"] * factor_px
            hist.index = hist.index.tz_localize(None)
            pers = []
            for fecha, v in eps.items():
                previos = hist[hist.index <= pd.Timestamp(fecha)]
                if len(previos) and v > 0:
                    pers.append(previos.iloc[-1] / v)
            per_hist = float(np.median(pers)) if pers else np.nan

            sector = info.get("sector") or ""
            de = info.get("debtToEquity")
            de = (de / 100.0) if (de is not None and sector != "Financial Services") else np.nan

            fila = {
                "ticker": ticker,
                "nombre": info.get("shortName") or info.get("longName") or ticker,
                "pais": info.get("country") or "",
                "sector": sector,
                "divisa": div_px_real,
                "cap_mm": (info.get("marketCap") or np.nan) / 1e6,
                "per_hist": per_hist,
                "deuda_patrimonio": de,
                "bpa_ttm": eps_ttm,
                "ultimo_ejercicio": pd.Timestamp(eps.index[-1]).date().isoformat(),
                "fecha_fund": dt.date.today().isoformat(),
                "fuente_bpa": fuente,
                "error": "",
            }
            vals = list(eps.values)
            vals = [np.nan] * (N_ANIOS - len(vals)) + vals        # rellena por la izquierda
            for i, v in enumerate(vals):
                fila[f"bpa_{i + 1}"] = v                         # bpa_1 = más antiguo ... bpa_5 = último
            return fila
        except Exception as e:
            if intento == 2:
                return {"ticker": ticker, "error": str(e)[:120]}
            limitado = "Too Many Requests" in str(e) or "Rate limit" in str(e)
            time.sleep((30 if limitado else 2) * (intento + 1))   # Yahoo frena: espera más antes de reintentar


def actualizar_fundamentales(universo: pd.DataFrame, forzar: bool = False) -> pd.DataFrame:
    previo = pd.read_csv(F_FUND) if F_FUND.exists() else pd.DataFrame(columns=["ticker", "fecha_fund"])
    limite = (dt.date.today() - dt.timedelta(days=DIAS_FUNDAMENTALES)).isoformat()
    frescos = set() if forzar else set(previo.loc[previo["fecha_fund"].astype(str) >= limite, "ticker"])
    pendientes = [t for t in universo["ticker"] if t not in frescos]
    print(f"Fundamentales: {len(frescos)} al día, {len(pendientes)} por descargar…")

    nuevos, hechos, t0 = [], 0, time.time()

    def guardar():
        d = pd.concat([previo[~previo["ticker"].isin([n["ticker"] for n in nuevos])], pd.DataFrame(nuevos)], ignore_index=True)
        d.to_csv(F_FUND, index=False)

    ex = ThreadPoolExecutor(max_workers=4)
    futuros = {ex.submit(descargar_fundamentales, t): t for t in pendientes}
    from concurrent.futures import TimeoutError as FutTimeout
    try:
      for f in as_completed(futuros, timeout=(MAX_MINUTOS_FUND * 60) if MAX_MINUTOS_FUND else None):
        r = f.result()
        if r:
            nuevos.append(r)
        hechos += 1
        if hechos % 25 == 0 or hechos == len(pendientes):
            print(f"  {hechos}/{len(pendientes)} ({(time.time() - t0) / 60:.0f} min)", flush=True)
            guardar()                                    # punto de control: no se pierde lo descargado
    except FutTimeout:
        print(f"[aviso] Límite de {MAX_MINUTOS_FUND:.0f} min alcanzado ({hechos}/{len(pendientes)}): el resto en la próxima ejecución.")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    df = pd.concat([previo[~previo["ticker"].isin([n["ticker"] for n in nuevos])], pd.DataFrame(nuevos)],
                   ignore_index=True)
    df = df[df["ticker"].isin(universo["ticker"])]
    for c in ("error", "divisa", "fecha_fund"):
        if c not in df:
            df[c] = np.nan
    errs = pd.Series([n.get("error") for n in nuevos if n.get("error")])
    print(f"Fundamentales nuevos OK: {len(nuevos) - len(errs)} · con error: {len(errs)}")
    if len(errs):
        print("  Errores más frecuentes:", errs.str[:80].value_counts().head(5).to_dict())
    df.to_csv(F_FUND, index=False)
    return df


def actualizar_precios(tickers: list[str], divisas: dict[str, str]) -> pd.DataFrame:
    import yfinance as yf
    print(f"Precios: descargando {len(tickers)} cotizaciones…")
    px = yf.download(tickers, period="7d", auto_adjust=False, progress=False, threads=True, group_by="column")
    cierre = px["Close"] if isinstance(px.columns, pd.MultiIndex) else px[["Close"]].rename(columns={"Close": tickers[0]})
    ult = cierre.ffill().iloc[-1]
    filas = []
    for t in tickers:
        p = ult.get(t, np.nan)
        filas.append({"ticker": t, "precio": p, "fecha_precio": cierre.index[-1].date().isoformat()})
    df = pd.DataFrame(filas)
    # Londres cotiza en peniques: lo pasamos a libras para que case con el BPA
    pen = [t for t in tickers if t.endswith(".L") and divisas.get(t) == "GBP"]
    df.loc[df["ticker"].isin(pen), "precio"] /= 100.0
    df.to_csv(F_PREC, index=False)
    return df


# ----------------------------------------------------------------------------- cálculo (espejo de las fórmulas del Excel)
def calcular(df: pd.DataFrame, p: dict | None = None) -> pd.DataFrame:
    p = {**PARAMS_DEFECTO, **(p or {})}
    d = df.copy()
    bpa = d[[f"bpa_{i}" for i in range(1, N_ANIOS + 1)]]
    d["anios"] = bpa.notna().sum(axis=1)
    d["bpa_norm"] = np.where(d["anios"] >= p["anios_min"], bpa.mean(axis=1), np.nan)
    d["todos_positivos"] = np.where((bpa <= 0).sum(axis=1) == 0, "Sí", "No")
    d["per_actual"] = np.where(d["bpa_ttm"] > 0, d["precio"] / d["bpa_ttm"], np.nan)
    d["per_norm"] = np.where(d["bpa_norm"] > 0, d["precio"] / d["bpa_norm"], np.nan)
    if p["metodo_per"] == "Histórico":
        d["per_justo"] = np.where(d["per_hist"] > 0, d["per_hist"].clip(p["per_min"], p["per_max"]), p["per_fijo"])
    else:
        d["per_justo"] = p["per_fijo"]
    d["valor_intrinseco"] = np.where(d["bpa_norm"] > 0, d["bpa_norm"] * d["per_justo"], np.nan)
    d["margen_seguridad"] = (d["valor_intrinseco"] - d["precio"]) / d["valor_intrinseco"]
    d["potencial"] = d["valor_intrinseco"] / d["precio"] - 1
    d["ratio_ttm"] = np.where(d["bpa_norm"] > 0, d["bpa_ttm"] / d["bpa_norm"], np.nan)
    ok_de = d["deuda_patrimonio"].isna() | (d["deuda_patrimonio"] <= p["de_max"])
    ok = (d["todos_positivos"] == "Sí") & (d["ratio_ttm"] >= p["ratio_ttm_min"]) & ok_de
    d["calidad"] = np.where(ok, "Sí", "No")
    ms = d["margen_seguridad"]
    d["senal"] = np.select(
        [ms.isna(), (ms >= p["mos_comprar"]) & ok, ms >= p["mos_vigilar"]],
        ["Sin datos", "COMPRAR", "VIGILAR"], default="NO")
    return d


def tabla_completa() -> pd.DataFrame:
    fund = pd.read_csv(F_FUND)
    prec = pd.read_csv(F_PREC)
    univ = pd.read_csv(DATOS / "universo.csv") if (DATOS / "universo.csv").exists() else None
    df = fund[fund["error"].fillna("") == ""].merge(prec, on="ticker", how="left")
    if univ is not None:
        df = df.merge(univ[["ticker", "indice", "region"]], on="ticker", how="left")
    return df


# ----------------------------------------------------------------------------- Excel
def escribir_excel(df: pd.DataFrame, ruta: Path = F_EXCEL, titulo_extra: str = "") -> Path:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.formatting.rule import CellIsRule, FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    calc = calcular(df)
    df = df.assign(_ms=calc["margen_seguridad"]).sort_values("_ms", ascending=False, na_position="last")

    F = "Arial"
    azul, negro, verde = Font(name=F, color="0000FF"), Font(name=F), Font(name=F, color="008000")
    cab = Font(name=F, bold=True, color="FFFFFF")
    fill_dato, fill_calc = PatternFill("solid", fgColor="595959"), PatternFill("solid", fgColor="1F4E79")
    amarillo = PatternFill("solid", fgColor="FFFF00")
    fino = Border(bottom=Side(style="thin", color="BFBFBF"))

    wb = Workbook()

    # ---------- Parámetros
    wp = wb.active
    wp.title = "Parámetros"
    wp["A1"] = "PARÁMETROS — cambia las celdas amarillas y todo el libro se recalcula"
    wp["A1"].font = Font(name=F, bold=True, size=13)
    filas_p = [
        ("Método PER justo", "metodo_per", "Histórico = PER mediano de la propia empresa (cierre de cada ejercicio / BPA), acotado entre mín y máx. Fijo = el PER fijo de abajo para todas.", "@"),
        ("PER fijo", "per_fijo", "Se usa si el método es Fijo, o si no hay PER histórico. 15 = referencia clásica de Graham.", "0.0x"),
        ("PER mínimo (suelo)", "per_min", "Evita que un PER histórico deprimido infravalore.", "0.0x"),
        ("PER máximo (techo)", "per_max", "Evita pagar múltiplos de burbuja aunque la empresa los haya tenido siempre.", "0.0x"),
        ("Margen seguridad para COMPRAR", "mos_comprar", "Margen = (Valor intrínseco − Precio) / Valor intrínseco.", "0%"),
        ("Margen seguridad para VIGILAR", "mos_vigilar", "Por encima de esto pero sin llegar a COMPRAR (o sin pasar calidad).", "0%"),
        ("BPA actual / normalizado mínimo", "ratio_ttm_min", "Filtro anti-trampa de valor: si el beneficio de los últimos 12 meses ha caído mucho frente a la media, la media engaña.", "0%"),
        ("Deuda / Patrimonio máximo", "de_max", "No se aplica a bancos/aseguradoras (Financial Services).", "0.0x"),
        ("Años mínimos de BPA", "anios_min", "Si una empresa tiene menos ejercicios disponibles, no se valora.", "0"),
    ]
    wp.append([])
    wp.append(["Parámetro", "", "Valor", "Explicación"])
    for c in "ACD":
        wp[f"{c}3"].font = cab
        wp[f"{c}3"].fill = fill_calc
    ref = {}
    for i, (nom, clave, expl, fmt) in enumerate(filas_p, start=4):
        wp[f"A{i}"] = nom
        wp[f"C{i}"] = PARAMS_DEFECTO[clave]
        wp[f"C{i}"].font, wp[f"C{i}"].fill, wp[f"C{i}"].number_format = azul, amarillo, fmt
        wp[f"D{i}"] = expl
        for c in "AD":
            wp[f"{c}{i}"].font = negro
        ref[clave] = f"'Parámetros'!$C${i}"
    dv = DataValidation(type="list", formula1='"Histórico,Fijo"', allow_blank=False)
    wp.add_data_validation(dv)
    dv.add("C4")
    wp.column_dimensions["A"].width = 34
    wp.column_dimensions["C"].width = 14
    wp.column_dimensions["D"].width = 110
    r0 = 4 + len(filas_p) + 1
    wp[f"A{r0}"] = "Leyenda: texto azul + fondo amarillo = editable · texto negro = fórmula · gris oscuro = dato descargado"
    wp[f"A{r0 + 1}"] = f"Última actualización: {dt.datetime.now():%d/%m/%Y %H:%M}{titulo_extra}"
    wp[f"A{r0 + 2}"] = "Fuentes: SEC EDGAR (BPA diluido de los 10-K, EE. UU.) y Yahoo Finance vía yfinance (resto de BPA, precios, sector, deuda)."
    for k in range(3):
        wp[f"A{r0 + k}"].font = Font(name=F, italic=True, color="595959")

    # ---------- Análisis
    wa = wb.create_sheet("Análisis")
    cols_dato = [
        ("Ticker", "ticker", "@", 10), ("Empresa", "nombre", "@", 28), ("Índice", "indice", "@", 11),
        ("Región", "region", "@", 9), ("Sector", "sector", "@", 20), ("Divisa", "divisa", "@", 7),
        ("Cap. (mill.)", "cap_mm", "#,##0", 11), ("Precio", "precio", "#,##0.00", 10),
    ] + [(f"BPA año {i - N_ANIOS}" if i < N_ANIOS else "BPA último ejercicio", f"bpa_{i}", "#,##0.00;(#,##0.00)", 10)
         for i in range(1, N_ANIOS + 1)] + [
        ("BPA últ. 12 meses", "bpa_ttm", "#,##0.00;(#,##0.00)", 10), ("PER histórico mediano", "per_hist", "0.0x", 10),
        ("Deuda / Patrimonio", "deuda_patrimonio", "0.00x", 10), ("Cierre último ejercicio", "ultimo_ejercicio", "@", 12),
        ("Fuente BPA", "fuente_bpa", "@", 9),
    ]
    nd = len(cols_dato)
    L = {clave: get_column_letter(i + 1) for i, (_, clave, _, _) in enumerate(cols_dato)}
    b1, bN = L["bpa_1"], L[f"bpa_{N_ANIOS}"]

    cols_calc = [
        ("Años con BPA", "anios", "0", 8, lambda r: f"=COUNT({b1}{r}:{bN}{r})"),
        ("BPA normalizado (media 5a)", "bpa_norm", "#,##0.00;(#,##0.00)", 12,
         lambda r: f'=IF({{anios}}{r}>={ref["anios_min"]},AVERAGE({b1}{r}:{bN}{r}),"")'),
        ("BPA positivo todos los años", "todos_pos", "@", 10,
         lambda r: f'=IF(COUNTIF({b1}{r}:{bN}{r},"<=0")=0,"Sí","No")'),
        ("PER actual", "per_actual", "0.0x", 9,
         lambda r: f'=IF(AND(ISNUMBER({L["bpa_ttm"]}{r}),ISNUMBER({L["precio"]}{r})),IF({L["bpa_ttm"]}{r}>0,{L["precio"]}{r}/{L["bpa_ttm"]}{r},""),"")'),
        ("PER s/ BPA normalizado", "per_norm", "0.0x", 10,
         lambda r: f'=IF(AND(ISNUMBER({{bpa_norm}}{r}),ISNUMBER({L["precio"]}{r})),IF({{bpa_norm}}{r}>0,{L["precio"]}{r}/{{bpa_norm}}{r},""),"")'),
        ("PER justo", "per_justo", "0.0x", 9,
         lambda r: f'=IF({ref["metodo_per"]}="Histórico",IF(AND(ISNUMBER({L["per_hist"]}{r}),{L["per_hist"]}{r}>0),'
                   f'MIN(MAX({L["per_hist"]}{r},{ref["per_min"]}),{ref["per_max"]}),{ref["per_fijo"]}),{ref["per_fijo"]})'),
        ("Valor intrínseco", "vi", "#,##0.00", 11,
         lambda r: f'=IF(ISNUMBER({{bpa_norm}}{r}),IF({{bpa_norm}}{r}>0,{{bpa_norm}}{r}*{{per_justo}}{r},""),"")'),
        ("Margen de seguridad", "ms", "0.0%;-0.0%", 11,
         lambda r: f'=IF(AND(ISNUMBER({{vi}}{r}),ISNUMBER({L["precio"]}{r})),({{vi}}{r}-{L["precio"]}{r})/{{vi}}{r},"")'),
        ("Potencial (VI/Precio − 1)", "pot", "0.0%;-0.0%", 11,
         lambda r: f'=IF(AND(ISNUMBER({{vi}}{r}),ISNUMBER({L["precio"]}{r})),IF({L["precio"]}{r}>0,{{vi}}{r}/{L["precio"]}{r}-1,""),"")'),
        ("BPA 12m / normalizado", "ratio", "0%", 10,
         lambda r: f'=IF(AND(ISNUMBER({{bpa_norm}}{r}),ISNUMBER({L["bpa_ttm"]}{r})),IF({{bpa_norm}}{r}>0,{L["bpa_ttm"]}{r}/{{bpa_norm}}{r},""),"")'),
        ("Pasa calidad", "calidad", "@", 8,
         lambda r: f'=IF(AND({{todos_pos}}{r}="Sí",'
                   f'IF(ISNUMBER({{ratio}}{r}),{{ratio}}{r}>={ref["ratio_ttm_min"]},FALSE),'
                   f'IF(ISNUMBER({L["deuda_patrimonio"]}{r}),{L["deuda_patrimonio"]}{r}<={ref["de_max"]},TRUE)),"Sí","No")'),
        ("SEÑAL", "senal", "@", 11,
         lambda r: f'=IF(NOT(ISNUMBER({{ms}}{r})),"Sin datos",IF(AND({{ms}}{r}>={ref["mos_comprar"]},{{calidad}}{r}="Sí"),"COMPRAR",'
                   f'IF({{ms}}{r}>={ref["mos_vigilar"]},"VIGILAR","NO")))'),
        ("aux rank comprar", "k1", "0.000000000", 6,
         lambda r: f'=IF({{senal}}{r}="COMPRAR",{{ms}}{r}+ROW()/1000000000,"")'),
        ("aux rank todas", "k2", "0.000000000", 6,
         lambda r: f'=IF(ISNUMBER({{ms}}{r}),{{ms}}{r}+ROW()/1000000000,"")'),
    ]
    for j, (_, clave, _, _, _) in enumerate(cols_calc):
        L[clave] = get_column_letter(nd + j + 1)
    sust = {c: L[c] for _, c, _, _, _ in cols_calc}

    for j, (h, _, _, w) in enumerate(cols_dato, start=1):
        c = wa.cell(row=1, column=j, value=h)
        c.font, c.fill = cab, fill_dato
        wa.column_dimensions[get_column_letter(j)].width = w
    for j, (h, _, _, w, _) in enumerate(cols_calc, start=nd + 1):
        c = wa.cell(row=1, column=j, value=h)
        c.font, c.fill = cab, fill_calc
        wa.column_dimensions[get_column_letter(j)].width = w
    for c in wa[1]:
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    wa.row_dimensions[1].height = 45

    for i, (_, fila) in enumerate(df.iterrows(), start=2):
        for j, (_, clave, fmt, _) in enumerate(cols_dato, start=1):
            v = fila.get(clave, None)
            if isinstance(v, float) and np.isnan(v):
                v = None
            c = wa.cell(row=i, column=j, value=v)
            c.font, c.number_format = azul, fmt
        for j, (_, clave, fmt, _, fx) in enumerate(cols_calc, start=nd + 1):
            c = wa.cell(row=i, column=j, value=fx(i).format(**sust))
            c.font, c.number_format = negro, fmt
    ult = max(2, len(df) + 1)
    wa.freeze_panes = "C2"
    wa.auto_filter.ref = f"A1:{get_column_letter(nd + len(cols_calc))}{ult}"
    wa.column_dimensions[L["k1"]].hidden = True
    wa.column_dimensions[L["k2"]].hidden = True
    rs = f"{L['senal']}2:{L['senal']}{ult}"
    wa.conditional_formatting.add(rs, FormulaRule(formula=[f'{L["senal"]}2="COMPRAR"'], fill=PatternFill("solid", fgColor="C6EFCE"), font=Font(name=F, bold=True, color="006100")))
    wa.conditional_formatting.add(rs, FormulaRule(formula=[f'{L["senal"]}2="VIGILAR"'], fill=PatternFill("solid", fgColor="FFEB9C"), font=Font(name=F, color="9C5700")))
    rm = f"{L['ms']}2:{L['ms']}{ult}"
    wa.conditional_formatting.add(rm, CellIsRule(operator="lessThan", formula=["0"], font=Font(name=F, color="C00000")))
    wa[f"{L['bpa_norm']}1"].comment = Comment("Media simple de los BPA anuales disponibles (hasta 5 ejercicios).", "Modelo")
    wa[f"{L['vi']}1"].comment = Comment("BPA normalizado × PER justo.", "Modelo")
    wa[f"{L['ms']}1"].comment = Comment("(Valor intrínseco − Precio) / Valor intrínseco. Negativo = cotiza por encima de su valor.", "Modelo")

    # ---------- Ranking (fórmulas: se reordena solo al cambiar parámetros)
    wr = wb.create_sheet("Ranking", 0)
    wr["A1"] = "RANKING POR MARGEN DE SEGURIDAD"
    wr["A1"].font = Font(name=F, bold=True, size=14)
    wr["A2"] = "Se recalcula solo con los parámetros de la hoja Parámetros. Detalle de cada empresa en Análisis."
    wr["A2"].font = Font(name=F, italic=True, color="595959")
    A = "'Análisis'!"
    rango = lambda k: f"{A}${L[k]}$2:${L[k]}${ult}"
    campos = [("Ticker", "ticker", "@", 10), ("Empresa", "nombre", "@", 28), ("Sector", "sector", "@", 20),
              ("Precio", "precio", "#,##0.00", 10), ("BPA normalizado", "bpa_norm", "#,##0.00", 11),
              ("PER justo", "per_justo", "0.0x", 9), ("Valor intrínseco", "vi", "#,##0.00", 11),
              ("Margen de seguridad", "ms", "0.0%;-0.0%", 11), ("Potencial", "pot", "0.0%;-0.0%", 10),
              ("Señal", "senal", "@", 10)]

    def bloque(fila0: int, titulo: str, clave_k: str, n: int):
        wr.cell(row=fila0, column=1, value=titulo).font = Font(name=F, bold=True, size=12, color="1F4E79")
        hdr = ["#"] + [c[0] for c in campos]
        for j, h in enumerate(hdr, start=1):
            c = wr.cell(row=fila0 + 1, column=j, value=h)
            c.font, c.fill = cab, fill_calc
            c.alignment = Alignment(horizontal="center", wrap_text=True)
        for k in range(1, n + 1):
            r = fila0 + 1 + k
            wr.cell(row=r, column=1, value=k).font = negro
            fila_match = f"MATCH(LARGE({rango(clave_k)},{k}),{rango(clave_k)},0)"
            for j, (_, clave, fmt, _) in enumerate(campos, start=2):
                c = wr.cell(row=r, column=j, value=f'=IFERROR(INDEX({rango(clave)},{fila_match}),"")')
                c.font, c.number_format, c.border = verde, fmt, fino
        return fila0 + n + 3

    sig = bloque(4, "▶ Top 30 con señal COMPRAR (margen ≥ umbral y pasa filtros de calidad)", "k1", 30)
    bloque(sig, "▶ Top 50 por margen de seguridad (todas, sin filtro de calidad)", "k2", 50)
    for j, w in enumerate([5] + [c[3] for c in campos], start=1):
        wr.column_dimensions[get_column_letter(j)].width = w
    wr.freeze_panes = "A4"
    col_senal = get_column_letter(len(campos) + 1)
    wr.conditional_formatting.add(f"{col_senal}5:{col_senal}200", FormulaRule(formula=[f'{col_senal}5="COMPRAR"'], fill=PatternFill("solid", fgColor="C6EFCE"), font=Font(name=F, bold=True, color="006100")))
    wr.conditional_formatting.add(f"{col_senal}5:{col_senal}200", FormulaRule(formula=[f'{col_senal}5="VIGILAR"'], fill=PatternFill("solid", fgColor="FFEB9C"), font=Font(name=F, color="9C5700")))

    # ---------- Cómo funciona
    wc = wb.create_sheet("Cómo funciona")
    texto = [
        "CÓMO FUNCIONA EL MODELO",
        "",
        "1) BPA normalizado = media de los BPA diluidos de los últimos 5 ejercicios (mínimo 4). Suaviza años excepcionales buenos o malos.",
        "2) PER justo = PER mediano histórico de la propia empresa (precio al cierre de cada ejercicio / BPA de ese ejercicio), acotado entre un suelo y un techo.",
        "   Alternativa: método Fijo (p. ej. 15x para todas, a lo Graham).",
        "3) Valor intrínseco = BPA normalizado × PER justo.",
        "4) Margen de seguridad = (Valor intrínseco − Precio) / Valor intrínseco.",
        "5) Señal COMPRAR si: margen ≥ umbral  Y  BPA positivo los 5 años  Y  BPA últimos 12 meses ≥ X% del normalizado  Y  deuda/patrimonio ≤ máximo.",
        "   VIGILAR si el margen supera el umbral menor (o supera el mayor pero falla algún filtro de calidad). NO en el resto.",
        "",
        "LIMITACIONES IMPORTANTES",
        "· EE. UU.: BPA de los 10-K de la SEC (5 ejercicios). Europa: Yahoo Finance gratuito, que suele dar 4. La columna 'Años con BPA' dice cuántos se usan.",
        "· El BPA incluye extraordinarios (ventas de negocios, deterioros). Revisa la empresa antes de comprar: el ranking es un filtro, no una decisión.",
        "· Cíclicas (materias primas, autos, navieras): la media de 5 años puede caer en el pico del ciclo y dar márgenes engañosos.",
        "· Bancos y aseguradoras: el filtro de deuda no se aplica; valóralas mejor también por P/VC y ROE.",
        "· Empresas con BPA en otra divisa (ADR, algunas europeas): se convierte al tipo de cambio actual.",
        "· Esto es una herramienta de cribado, no asesoramiento financiero.",
    ]
    for i, t in enumerate(texto, start=1):
        wc[f"A{i}"] = t
        wc[f"A{i}"].font = Font(name=F, bold=(i in (1, 11)), size=13 if i == 1 else 10)
    wc.column_dimensions["A"].width = 150

    wb.move_sheet("Parámetros", offset=-1)  # orden: Ranking, Parámetros, Análisis, Cómo funciona
    wb.active = 0
    try:
        wb.save(ruta)
    except PermissionError:   # el Excel está abierto (Windows lo bloquea): guardo una copia con fecha
        ruta = ruta.with_name(f"{ruta.stem}_{dt.datetime.now():%Y%m%d_%H%M}.xlsx")
        wb.save(ruta)
        print(f"[aviso] valoracion.xlsx estaba abierto; guardado como {ruta.name}")
    return ruta


# ----------------------------------------------------------------------------- web
def exportar_web(df: pd.DataFrame, excel: Path) -> None:
    """Datos para la web-app: docs/data.json, docs/valoracion.xlsx y docs/historial.json."""
    import json
    import shutil
    WEB.mkdir(exist_ok=True)

    def num(v, dec=4):
        return None if v is None or (isinstance(v, float) and not np.isfinite(v)) or pd.isna(v) else round(float(v), dec)

    emp = []
    for _, r in df.iterrows():
        emp.append({
            "t": r["ticker"], "n": r.get("nombre", ""), "s": r.get("sector", "") or "", "r": r.get("region", "") or "",
            "i": r.get("indice", "") or "", "d": r.get("divisa", "") or "", "cap": num(r.get("cap_mm"), 0),
            "p": num(r.get("precio")), "e": [num(r.get(f"bpa_{k}")) for k in range(1, N_ANIOS + 1)],
            "ttm": num(r.get("bpa_ttm")), "ph": num(r.get("per_hist")), "de": num(r.get("deuda_patrimonio")),
            "ue": str(r.get("ultimo_ejercicio", "") or ""), "fb": str(r.get("fuente_bpa", "") or "Yahoo"),
        })
    hoy = dt.date.today().isoformat()
    res = calcular(df)
    f_hist = WEB / "historial.json"
    hist = json.loads(f_hist.read_text()) if f_hist.exists() else {}
    hist[hoy] = sorted(res.loc[res["senal"] == "COMPRAR", "ticker"].tolist())
    hist = dict(sorted(hist.items())[-90:])                    # 90 días de historial
    f_hist.write_text(json.dumps(hist))
    fp = df["fecha_precio"].dropna().max() if "fecha_precio" in df else ""
    (WEB / "data.json").write_text(json.dumps({
        "actualizado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "fecha_precios": str(fp), "params": PARAMS_DEFECTO, "n_anios": N_ANIOS, "empresas": emp,
    }, ensure_ascii=False, separators=(",", ":")))
    shutil.copy(excel, WEB / "valoracion.xlsx")


# ----------------------------------------------------------------------------- orquestación
def actualizar(forzar: bool = False, limite: int | None = None) -> Path:
    t0 = time.time()
    univ = cargar_universo()
    if limite:
        univ = univ.head(limite)
    univ.to_csv(DATOS / "universo.csv", index=False)
    print(f"Universo: {len(univ)} empresas")
    fund = actualizar_fundamentales(univ, forzar)
    ok = fund[fund["error"].fillna("") == ""]
    if ok.empty:
        raise RuntimeError("No se pudo descargar ninguna empresa (mira los errores de arriba).")
    actualizar_precios(ok["ticker"].tolist(), dict(zip(ok["ticker"], ok["divisa"])))
    df = tabla_completa()
    ruta = escribir_excel(df)
    exportar_web(df, ruta)
    res = calcular(df)
    print(f"\nListo en {time.time() - t0:.0f}s · {len(df)} empresas valoradas · "
          f"{(res['senal'] == 'COMPRAR').sum()} con señal COMPRAR · Excel: {ruta}")
    return ruta


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--completo", action="store_true", help="vuelve a descargar todos los fundamentales")
    ap.add_argument("--limite", type=int, default=None, help="solo las N primeras empresas (prueba)")
    a = ap.parse_args()
    try:
        actualizar(a.completo, a.limite)
        codigo = 0
    except Exception as e:
        print(f"ERROR: {e}")
        codigo = 1
    sys.stdout.flush()
    os._exit(codigo)   # no espera a descargas colgadas en segundo plano
