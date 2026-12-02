"""
App de cribado por margen de seguridad.
Arrancar:  streamlit run app.py
"""
import datetime as dt
import os

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import motor

st.set_page_config(page_title="Margen de seguridad", page_icon="📉", layout="wide")


@st.cache_data(ttl=3600)
def cargar(_marca):
    if os.environ.get("VALOR_DEMO"):
        return pd.read_pickle(os.environ["VALOR_DEMO"])
    if not (motor.F_FUND.exists() and motor.F_PREC.exists()):
        return None
    return motor.tabla_completa()


def marca_archivos():
    return tuple(f.stat().st_mtime for f in (motor.F_FUND, motor.F_PREC) if f.exists())


# ------------------------------------------------------------------ barra lateral
st.sidebar.header("⚙️ Parámetros de valoración")
D = motor.PARAMS_DEFECTO
p = {
    "metodo_per": st.sidebar.radio("PER justo", ["Histórico", "Fijo"], horizontal=True,
                                   help="Histórico = PER mediano de la propia empresa, acotado. Fijo = mismo PER para todas."),
    "per_fijo": st.sidebar.number_input("PER fijo", 5.0, 40.0, D["per_fijo"], 0.5),
}
c1, c2 = st.sidebar.columns(2)
p["per_min"] = c1.number_input("PER suelo", 3.0, 20.0, D["per_min"], 0.5)
p["per_max"] = c2.number_input("PER techo", 10.0, 60.0, D["per_max"], 0.5)
p["mos_comprar"] = st.sidebar.slider("Margen mínimo para COMPRAR", 0, 70, int(D["mos_comprar"] * 100), 5, format="%d%%") / 100
p["mos_vigilar"] = st.sidebar.slider("Margen mínimo para VIGILAR", 0, 70, int(D["mos_vigilar"] * 100), 5, format="%d%%") / 100
st.sidebar.subheader("Filtros de calidad")
p["ratio_ttm_min"] = st.sidebar.slider("BPA 12m ≥ % del normalizado", 0, 120, int(D["ratio_ttm_min"] * 100), 5, format="%d%%",
                                       help="Evita trampas de valor: el beneficio actual no puede haberse hundido frente a la media.") / 100
p["de_max"] = st.sidebar.number_input("Deuda / Patrimonio máx. (x)", 0.0, 10.0, D["de_max"], 0.25)
p["anios_min"] = st.sidebar.select_slider("Años mínimos de BPA", [3, 4, 5], D["anios_min"])

# ------------------------------------------------------------------ cabecera + actualización
st.title("📉 Cribado por margen de seguridad")
st.caption("Valor intrínseco = BPA normalizado (media 5 ejercicios) × PER justo · Margen = (Valor − Precio) / Valor")

col_a, col_b = st.columns([1, 4])
if col_a.button("🔄 Actualizar datos ahora", type="primary"):
    with st.spinner("Descargando de Yahoo Finance… (la primera vez tarda varios minutos)"):
        try:
            motor.actualizar()
            st.cache_data.clear()
            st.success("Datos actualizados")
        except Exception as e:
            st.error(f"Fallo al actualizar: {e}")

df = cargar(marca_archivos())
if df is None or df.empty:
    st.info("Aún no hay datos. Pulsa **Actualizar datos ahora** (o ejecuta `python motor.py`).")
    st.stop()

res = motor.calcular(df, p)
fecha = res.get("fecha_precio", pd.Series(["—"])).dropna().max() if "fecha_precio" in res else "—"
col_b.markdown(f"Precios a **{fecha}** · Fundamentales del **{res['fecha_fund'].max() if 'fecha_fund' in res else '—'}**")

# filtros de universo
st.sidebar.subheader("Universo")
regiones = sorted(res["region"].dropna().unique()) if "region" in res else []
sel_reg = st.sidebar.multiselect("Región", regiones, regiones)
sectores = sorted(res["sector"].dropna().replace("", np.nan).dropna().unique())
sel_sec = st.sidebar.multiselect("Sector", sectores, [], placeholder="Todos")
cap_min = st.sidebar.number_input("Capitalización mínima (millones)", 0, 500_000, 2_000, 1_000)
excl_fin = st.sidebar.checkbox("Excluir bancos y aseguradoras", False)

f = res.copy()
if regiones:
    f = f[f["region"].isin(sel_reg)]
if sel_sec:
    f = f[f["sector"].isin(sel_sec)]
f = f[(f["cap_mm"].fillna(0) >= cap_min)]
if excl_fin:
    f = f[f["sector"] != "Financial Services"]

comprar = f[f["senal"] == "COMPRAR"].sort_values("margen_seguridad", ascending=False)
vigilar = f[f["senal"] == "VIGILAR"].sort_values("margen_seguridad", ascending=False)

k = st.columns(4)
k[0].metric("Empresas analizadas", f"{f['margen_seguridad'].notna().sum():,}".replace(",", "."))
k[1].metric("🟢 COMPRAR", len(comprar))
k[2].metric("🟡 VIGILAR", len(vigilar))
k[3].metric("Margen mediano del universo", f"{f['margen_seguridad'].median():.0%}" if f["margen_seguridad"].notna().any() else "—")

COLS = {"ticker": "Ticker", "nombre": "Empresa", "sector": "Sector", "region": "Región", "precio": "Precio",
        "bpa_norm": "BPA norm.", "per_actual": "PER actual", "per_norm": "PER s/norm.", "per_justo": "PER justo",
        "valor_intrinseco": "Valor intrínseco", "margen_seguridad": "Margen seg.", "potencial": "Potencial",
        "ratio_ttm": "BPA12m/norm", "deuda_patrimonio": "Deuda/Patr.", "anios": "Años", "senal": "Señal"}
CFG = {
    "Margen seg.": st.column_config.ProgressColumn("Margen seg.", format="%.0f%%", min_value=0, max_value=100),
    "Potencial": st.column_config.NumberColumn(format="%.0f%%"),
    "BPA12m/norm": st.column_config.NumberColumn(format="%.0f%%"),
    "Precio": st.column_config.NumberColumn(format="%.2f"), "BPA norm.": st.column_config.NumberColumn(format="%.2f"),
    "Valor intrínseco": st.column_config.NumberColumn(format="%.2f"),
    "PER actual": st.column_config.NumberColumn(format="%.1fx"), "PER s/norm.": st.column_config.NumberColumn(format="%.1fx"),
    "PER justo": st.column_config.NumberColumn(format="%.1fx"), "Deuda/Patr.": st.column_config.NumberColumn(format="%.2fx"),
}


def tabla(d, alto=420):
    v = d[[c for c in COLS if c in d]].rename(columns=COLS)
    for c in ("Margen seg.", "Potencial", "BPA12m/norm"):
        v[c] = v[c] * 100
    st.dataframe(v, column_config=CFG, hide_index=True, width="stretch", height=alto)


t1, t2, t3, t4 = st.tabs(["🟢 Vale la pena comprar", "🟡 Vigilar", "📋 Ranking completo", "🔍 Ficha de empresa"])
with t1:
    st.caption(f"Margen ≥ {p['mos_comprar']:.0%}, BPA positivo todos los años, BPA 12m ≥ {p['ratio_ttm_min']:.0%} del normalizado "
               f"y deuda/patrimonio ≤ {p['de_max']:.1f}x. Ordenado por margen de seguridad.")
    if comprar.empty:
        st.warning("Ninguna empresa cumple todos los criterios con estos parámetros.")
    else:
        tabla(comprar)
        top = comprar.head(20).iloc[::-1]
        fig = go.Figure(go.Bar(x=top["margen_seguridad"], y=top["ticker"] + " · " + top["nombre"].str[:22], orientation="h",
                               marker_color="#2E7D32", text=[f"{v:.0%}" for v in top["margen_seguridad"]], textposition="outside"))
        fig.update_layout(title="Top 20 por margen de seguridad", xaxis_tickformat=".0%", height=560,
                          margin=dict(l=10, r=40, t=50, b=10), plot_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig, width="stretch")
with t2:
    st.caption("Margen suficiente para vigilar, pero no llega al umbral de compra o falla algún filtro de calidad (mira las columnas).")
    tabla(vigilar)
with t3:
    tabla(f.sort_values("margen_seguridad", ascending=False), 650)
with t4:
    opciones = f.sort_values("margen_seguridad", ascending=False)
    eleg = st.selectbox("Empresa", opciones["ticker"] + " — " + opciones["nombre"])
    if eleg:
        e = opciones[opciones["ticker"] == eleg.split(" — ")[0]].iloc[0]
        m = st.columns(5)
        m[0].metric("Precio", f"{e['precio']:.2f} {e.get('divisa', '')}")
        m[1].metric("Valor intrínseco", f"{e['valor_intrinseco']:.2f}" if pd.notna(e["valor_intrinseco"]) else "—")
        m[2].metric("Margen de seguridad", f"{e['margen_seguridad']:.0%}" if pd.notna(e["margen_seguridad"]) else "—")
        m[3].metric("PER justo", f"{e['per_justo']:.1f}x")
        m[4].metric("Señal", e["senal"])
        a, b = st.columns(2)
        bpas = [e.get(f"bpa_{i}") for i in range(1, motor.N_ANIOS + 1)]
        etiquetas = [f"Año {i - motor.N_ANIOS}" if i < motor.N_ANIOS else "Últ. ejercicio" for i in range(1, motor.N_ANIOS + 1)]
        g = go.Figure(go.Bar(x=etiquetas + ["Últ. 12 m"], y=bpas + [e.get("bpa_ttm")],
                             marker_color=["#90A4AE"] * motor.N_ANIOS + ["#1F4E79"]))
        if pd.notna(e["bpa_norm"]):
            g.add_hline(y=e["bpa_norm"], line_dash="dash", line_color="#2E7D32", annotation_text=f"Normalizado {e['bpa_norm']:.2f}")
        g.update_layout(title="BPA por año", height=380, plot_bgcolor="rgba(0,0,0,0)", margin=dict(t=50, b=10))
        a.plotly_chart(g, width="stretch")
        if pd.notna(e["valor_intrinseco"]):
            vi = e["valor_intrinseco"]
            h = go.Figure(go.Bar(x=["Precio", "Valor intrínseco", f"Precio de compra ({p['mos_comprar']:.0%} margen)"],
                                 y=[e["precio"], vi, vi * (1 - p["mos_comprar"])],
                                 marker_color=["#1F4E79", "#2E7D32", "#A5D6A7"]))
            h.update_layout(title="Precio vs valor", height=380, plot_bgcolor="rgba(0,0,0,0)", margin=dict(t=50, b=10))
            b.plotly_chart(h, width="stretch")
        checks = {
            "BPA positivo los 5 años": e["todos_positivos"] == "Sí",
            f"BPA 12m ≥ {p['ratio_ttm_min']:.0%} del normalizado ({e['ratio_ttm']:.0%})" if pd.notna(e["ratio_ttm"]) else "BPA 12m disponible": bool(e["ratio_ttm"] >= p["ratio_ttm_min"]) if pd.notna(e["ratio_ttm"]) else False,
            f"Deuda/Patrimonio ≤ {p['de_max']:.1f}x": bool(pd.isna(e["deuda_patrimonio"]) or e["deuda_patrimonio"] <= p["de_max"]),
            f"Margen ≥ {p['mos_comprar']:.0%}": bool(pd.notna(e["margen_seguridad"]) and e["margen_seguridad"] >= p["mos_comprar"]),
        }
        st.markdown("  \n".join(("✅ " if v else "❌ ") + k for k, v in checks.items()))
        st.caption("Revisa siempre las cuentas: el BPA puede incluir extraordinarios y en cíclicas la media de 5 años puede estar en pico.")

st.divider()
if motor.F_EXCEL.exists():
    st.download_button("⬇️ Descargar Excel (valoracion.xlsx)", motor.F_EXCEL.read_bytes(), "valoracion.xlsx")
st.caption("Herramienta de cribado. No es asesoramiento financiero. Datos: Yahoo Finance.")
