# HidroSed · Módulo de auditoría por subcuencas internas

Este módulo verifica un polígono candidato de cuenca mediante análisis de red de drenaje interna y subcuencas tributarias.

## Objetivo

La delimitación principal de una cuenca debe seguir siendo hidrológica. Este módulo se ejecuta después para responder:

- ¿El polígono encierra correctamente la red de drenaje interna?
- ¿Los tributarios principales quedan dentro del polígono?
- ¿Las subcuencas internas se cortan contra el borde de la cuenca?
- ¿Las cabeceras y máximos topográficos de las subcuencas son coherentes?
- ¿El polígono candidato puede aceptarse con alta confiabilidad?

## Entradas

1. DEM GeoTIFF.
2. Polígono candidato de cuenca en KMZ, KML, GeoJSON o JSON.

## Salidas

1. Índice de confiabilidad de 0 a 100.
2. Clasificación: ALTA, MEDIA o BAJA.
3. KMZ de auditoría con:
   - cuenca candidata;
   - cauce principal interno estimado;
   - subcuencas internas;
   - puntos de salida tributarios;
   - máximos topográficos por subcuenca;
   - cabeceras de red.
4. JSON técnico de auditoría.

## Criterio de interpretación

- **ALTA ≥ 85 %**: polígono aceptable desde esta auditoría.
- **MEDIA 70–84 %**: requiere revisión visual.
- **BAJA < 70 %**: no aceptar como definitivo sin corregir.

## Streamlit Cloud

Main file path:

```text
app.py
```

Python recomendado:

```text
Python 3.11
```

## Dependencias

El módulo evita `pysheds`, `geopandas`, `scipy`, `scikit-image` y Earth Engine para reducir fallas de instalación en Streamlit Cloud.

## Uso desde Python

```python
from hidrosed_subcuencas import AuditConfig, audit_internal_subbasins
from shapely.geometry import Polygon

cfg = AuditConfig(max_internal_cells=2_500_000, min_subbasin_area_km2=0.5)
result = audit_internal_subbasins("dem.tif", basin_polygon_wgs84, cfg)
print(result.score, result.classification)
```
