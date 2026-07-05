from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from hidrosed_subcuencas import AuditConfig, audit_internal_subbasins, build_audit_json, build_audit_kmz, read_vector_file
from hidrosed_subcuencas.io_utils import save_uploaded_file

st.set_page_config(page_title="HidroSed · Auditoría por subcuencas internas", layout="wide")

st.title("HidroSed · Auditoría por subcuencas internas")
st.caption("Módulo complementario para verificar si el polígono de cuenca encierra correctamente su red de drenaje y tributarios internos.")

with st.expander("¿Para qué sirve este módulo?", expanded=True):
    st.markdown(
        """
Este módulo **no reemplaza** la delimitación hidrológica principal. Se usa después de tener un polígono candidato de cuenca.

La lógica es:

1. Leer el DEM y el polígono candidato.
2. Calcular una red de drenaje interna aproximada mediante D8 liviano.
3. Identificar cauce principal interno y tributarios.
4. Delimitar subcuencas internas asociadas a tributarios.
5. Localizar cabeceras y máximos topográficos de cada subcuenca.
6. Verificar si esas subcuencas quedan coherentemente encerradas por el polígono principal.
7. Entregar un índice de confiabilidad y un KMZ de auditoría.

Si una subcuenca tributaria toca o se corta contra el borde del polígono principal, es una señal de que la línea parteaguas puede estar mal trazada o incompleta.
        """
    )

with st.sidebar:
    st.header("Entradas")
    dem_file = st.file_uploader("DEM GeoTIFF", type=["tif", "tiff"])
    basin_file = st.file_uploader("Polígono candidato de cuenca", type=["kmz", "kml", "geojson", "json"])

    st.header("Parámetros")
    max_cells = st.number_input("Máximo de celdas internas para auditoría", min_value=100_000, max_value=8_000_000, value=2_500_000, step=100_000)
    threshold = st.number_input("Umbral de red de drenaje en celdas (0 = automático)", min_value=0, max_value=500_000, value=0, step=50)
    min_area = st.number_input("Área mínima de subcuenca interna (km²)", min_value=0.01, max_value=500.0, value=0.5, step=0.25)
    max_subbasins = st.slider("Máximo de subcuencas a reportar", min_value=5, max_value=100, value=40, step=5)
    simplify_m = st.number_input("Simplificación de polígonos (m)", min_value=0.0, max_value=500.0, value=30.0, step=10.0)

    st.header("Control opcional de área")
    use_expected = st.checkbox("Ingresar rango esperado de área")
    expected_min = expected_max = None
    if use_expected:
        expected_min = st.number_input("Área mínima esperada (km²)", min_value=0.0, value=0.0, step=1.0)
        expected_max = st.number_input("Área máxima esperada (km²)", min_value=0.0, value=2000.0, step=10.0)

run = st.button("Ejecutar auditoría por subcuencas", type="primary")

if run:
    if dem_file is None or basin_file is None:
        st.error("Debes cargar el DEM GeoTIFF y el polígono candidato de cuenca.")
        st.stop()

    dem_path = save_uploaded_file(dem_file, suffix=Path(dem_file.name).suffix or ".tif")
    basin_path = save_uploaded_file(basin_file, suffix=Path(basin_file.name).suffix or ".kmz")

    try:
        vec = read_vector_file(basin_path)
        basin_poly = vec.first_polygon
        if basin_poly is None:
            st.error("El archivo vectorial no contiene un polígono de cuenca válido.")
            st.stop()

        cfg = AuditConfig(
            max_internal_cells=int(max_cells),
            stream_threshold_cells=None if int(threshold) == 0 else int(threshold),
            min_subbasin_area_km2=float(min_area),
            max_subbasins=int(max_subbasins),
            simplify_tolerance_m=float(simplify_m),
            expected_min_area_km2=float(expected_min) if expected_min is not None else None,
            expected_max_area_km2=float(expected_max) if expected_max is not None and expected_max > 0 else None,
        )

        with st.spinner("Analizando DEM, red de drenaje interna y subcuencas... Esto puede demorar algunos minutos."):
            result = audit_internal_subbasins(dem_path, basin_poly, cfg)

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Confiabilidad", f"{result.score:.1f}%")
        c2.metric("Clasificación", result.classification)
        c3.metric("Área cuenca", f"{result.basin_area_km2:.2f} km²")
        c4.metric("Subcuencas", len(result.subbasins))

        if result.classification == "ALTA":
            st.success("Resultado con alta confiabilidad para la auditoría interna.")
        elif result.classification == "MEDIA":
            st.warning("Resultado con confiabilidad media. Revisar visualmente las advertencias y el KMZ.")
        else:
            st.error("Resultado con baja confiabilidad. No se recomienda aceptar el polígono como definitivo sin revisión.")

        st.subheader("Mensajes de auditoría")
        for msg in result.messages:
            st.write("- " + msg)

        st.subheader("Resumen técnico")
        st.json(result.to_dict())

        if result.subbasins:
            df = pd.DataFrame([s.to_dict() for s in result.subbasins])
            st.subheader("Subcuencas internas detectadas")
            st.dataframe(df, use_container_width=True)
        else:
            st.info("No se detectaron subcuencas tributarias internas con los parámetros actuales. Prueba disminuir el umbral de drenaje o el área mínima de subcuenca.")

        kmz_path = build_audit_kmz(result)
        json_path = build_audit_json(result)
        with open(kmz_path, "rb") as f:
            st.download_button("Descargar KMZ de auditoría", f.read(), file_name="hidrosed_auditoria_subcuencas.kmz", mime="application/vnd.google-earth.kmz")
        with open(json_path, "rb") as f:
            st.download_button("Descargar JSON de auditoría", f.read(), file_name="hidrosed_auditoria_subcuencas.json", mime="application/json")

    except Exception as exc:
        st.exception(exc)
        st.error("La auditoría no pudo completarse. Revisa que el DEM cubra completamente el polígono y que el archivo de cuenca contenga un polígono válido.")
    finally:
        for p in [locals().get("dem_path"), locals().get("basin_path")]:
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
else:
    st.info("Carga un DEM GeoTIFF y un polígono de cuenca para iniciar la auditoría.")
