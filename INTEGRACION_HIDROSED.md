# Integración del módulo de subcuencas internas en HidroSed

## Ubicación dentro del flujo HidroSed

Este módulo debe ejecutarse después de que HidroSed haya generado un polígono candidato de cuenca.

Flujo recomendado:

```text
1. DEM base
2. Punto de control de salida
3. Delimitación hidrológica principal
4. Polígono candidato de cuenca
5. Auditoría radial de parteaguas, si está disponible
6. Auditoría por subcuencas internas
7. Selección/corrección del mejor polígono candidato
8. Entrega de KMZ final solo si la confiabilidad es suficiente
```

## Función principal

```python
from hidrosed_subcuencas import AuditConfig, audit_internal_subbasins

cfg = AuditConfig(
    max_internal_cells=2_500_000,
    stream_threshold_cells=None,
    min_subbasin_area_km2=0.5,
    max_subbasins=40,
    simplify_tolerance_m=30,
)

result = audit_internal_subbasins(
    dem_path="dem_cop30.tif",
    basin_polygon_wgs84=polygon_candidate,
    cfg=cfg,
)
```

## Criterio de aceptación

Recomendación para HidroSed:

```python
if result.score >= 85:
    aceptar_poligono = True
elif 70 <= result.score < 85:
    aceptar_poligono = False
    requiere_revision_visual = True
else:
    aceptar_poligono = False
    pedir_correccion = True
```

## Cómo ayuda a corregir

El módulo marca subcuencas tributarias que tocan el borde del polígono principal. Eso puede indicar:

- parteaguas cortada;
- polígono incompleto;
- DEM insuficiente;
- tributario real dejado fuera;
- punto de control mal ajustado.

## Capas KMZ recomendadas en HidroSed final

- Cuenca principal aceptada.
- Línea parteaguas.
- Cauce principal.
- Subcuencas internas.
- Cabeceras de red.
- Máximos topográficos por subcuenca.
- Tramos dudosos.
- Nivel de confiabilidad.

## Nota técnica

Este módulo usa un D8 liviano para auditoría. No reemplaza un motor hidrológico completo; se usa para verificación interna y apoyo a la decisión.
