from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import rasterio.features
from shapely.geometry import Point, Polygon, shape
from shapely.ops import unary_union

from .d8 import delineate_upstream_area, run_d8, stream_heads, trace_mainstem_from_outlet, upstream_lists
from .geo_utils import area_km2_wgs84, distance_m_wgs84, project_geom, representative_crs_for_geom
from .raster_utils import DemData, geom_to_raster_crs, mask_from_polygon, read_dem_for_audit, rowcol_to_xy


@dataclass
class AuditConfig:
    """Parámetros del módulo de auditoría por subcuencas internas."""

    max_internal_cells: int = 2_500_000
    stream_threshold_cells: int | None = None
    min_subbasin_area_km2: float = 0.5
    max_subbasins: int = 40
    simplify_tolerance_m: float = 30.0
    border_buffer_cells: int = 2
    expected_min_area_km2: float | None = None
    expected_max_area_km2: float | None = None


@dataclass
class SubbasinInfo:
    id: int
    area_km2: float
    outlet_lon: float
    outlet_lat: float
    max_lon: float
    max_lat: float
    max_elevation_m: float
    head_lon: float | None
    head_lat: float | None
    head_elevation_m: float | None
    mean_elevation_m: float
    min_elevation_m: float
    cells: int
    touches_main_boundary: bool
    confidence_note: str
    polygon_wgs84: Polygon | None = field(repr=False, default=None)

    def to_dict(self, include_geometry: bool = False) -> dict[str, Any]:
        d = asdict(self)
        d.pop("polygon_wgs84", None)
        if include_geometry and self.polygon_wgs84 is not None:
            d["geometry_wkt"] = self.polygon_wgs84.wkt
        return d


@dataclass
class AuditResult:
    score: float
    classification: str
    messages: list[str]
    basin_area_km2: float
    dem_shape_used: tuple[int, int]
    dem_source_shape: tuple[int, int]
    dem_downsample_factor: int
    threshold_cells: int
    stream_cells: int
    mainstem_cells: int
    subbasins: list[SubbasinInfo]
    basin_polygon_wgs84: Polygon | None = field(repr=False, default=None)
    mainstem_points_wgs84: list[tuple[float, float]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": round(float(self.score), 2),
            "classification": self.classification,
            "messages": self.messages,
            "basin_area_km2": round(float(self.basin_area_km2), 4),
            "dem_shape_used": list(self.dem_shape_used),
            "dem_source_shape": list(self.dem_source_shape),
            "dem_downsample_factor": int(self.dem_downsample_factor),
            "threshold_cells": int(self.threshold_cells),
            "stream_cells": int(self.stream_cells),
            "mainstem_cells": int(self.mainstem_cells),
            "subbasins": [s.to_dict(include_geometry=False) for s in self.subbasins],
        }


def _polygonize_mask(mask: np.ndarray, dem: DemData, out_crs_wgs84=True) -> Polygon | None:
    if not np.any(mask):
        return None
    shapes = rasterio.features.shapes(mask.astype("uint8"), mask=mask, transform=dem.transform)
    polys = []
    for geom, val in shapes:
        if int(val) == 1:
            g = shape(geom)
            if not g.is_empty:
                polys.append(g)
    if not polys:
        return None
    unioned = unary_union(polys)
    if unioned.is_empty:
        return None
    if unioned.geom_type == "MultiPolygon":
        unioned = max(list(unioned.geoms), key=lambda p: p.area)
    if not unioned.is_valid:
        unioned = unioned.buffer(0)
    if out_crs_wgs84 and dem.crs.to_epsg() != 4326:
        unioned = project_geom(unioned, dem.crs, "EPSG:4326")
    return unioned if isinstance(unioned, Polygon) else None


def _simplify_wgs84(poly: Polygon, tolerance_m: float) -> Polygon:
    if tolerance_m <= 0 or poly.is_empty:
        return poly
    local = representative_crs_for_geom(poly)
    p_local = project_geom(poly, "EPSG:4326", local)
    p_s = p_local.simplify(tolerance_m, preserve_topology=True)
    p_wgs = project_geom(p_s, local, "EPSG:4326")
    if not p_wgs.is_valid:
        p_wgs = p_wgs.buffer(0)
    return p_wgs


def _cell_xy_wgs84(dem: DemData, idx: int) -> tuple[float, float]:
    nrows, ncols = dem.array.shape
    r, c = divmod(int(idx), ncols)
    x, y = rowcol_to_xy(dem.transform, r, c)
    if dem.crs.to_epsg() != 4326:
        from pyproj import Transformer
        tr = Transformer.from_crs(dem.crs, "EPSG:4326", always_xy=True)
        x, y = tr.transform(x, y)
    return float(x), float(y)


def _area_km2_for_poly(poly: Polygon, dem_crs) -> float:
    return area_km2_wgs84(poly)


def _border_mask(mask: np.ndarray, cells: int = 2) -> np.ndarray:
    from numpy.lib.stride_tricks import sliding_window_view
    # Implementación simple sin scipy: borde = celdas válidas con algún vecino fuera.
    nrows, ncols = mask.shape
    border = np.zeros_like(mask, dtype=bool)
    valid = np.argwhere(mask)
    for r, c in valid:
        r0 = max(0, r - cells); r1 = min(nrows, r + cells + 1)
        c0 = max(0, c - cells); c1 = min(ncols, c + cells + 1)
        if not np.all(mask[r0:r1, c0:c1]):
            border[r, c] = True
    return border


def _audit_score(
    *,
    basin_touches_dem_edge: bool,
    n_subbasins: int,
    subbasins_touch_boundary: int,
    stream_cells: int,
    mainstem_cells: int,
    area_km2: float,
    cfg: AuditConfig,
) -> tuple[float, str, list[str]]:
    score = 100.0
    messages: list[str] = []

    if basin_touches_dem_edge:
        score -= 35
        messages.append("La cuenca candidata toca el borde del DEM usado. No debe aceptarse como definitiva sin ampliar el DEM.")
    else:
        messages.append("La cuenca candidata no toca el borde del DEM usado.")

    if stream_cells <= 0:
        score -= 35
        messages.append("No se detectó red de drenaje interna con el umbral usado.")
    else:
        messages.append(f"Red de drenaje interna detectada: {stream_cells} celdas de cauce.")

    if mainstem_cells < 5:
        score -= 20
        messages.append("El cauce principal estimado es muy corto o discontinuo.")
    else:
        messages.append(f"Cauce principal interno estimado con {mainstem_cells} celdas.")

    if n_subbasins == 0:
        score -= 20
        messages.append("No se identificaron subcuencas tributarias internas significativas.")
    else:
        messages.append(f"Se identificaron {n_subbasins} subcuencas tributarias internas significativas.")

    if subbasins_touch_boundary > 0:
        penalty = min(25.0, 5.0 * subbasins_touch_boundary)
        score -= penalty
        messages.append(f"{subbasins_touch_boundary} subcuencas tributarias llegan al borde de la cuenca candidata; revisar parteaguas local.")
    else:
        messages.append("Las subcuencas tributarias principales no muestran cortes evidentes contra el borde del polígono.")

    if cfg.expected_min_area_km2 is not None and area_km2 < cfg.expected_min_area_km2:
        score -= 15
        messages.append("El área resultante es menor al rango esperado informado por el usuario.")
    if cfg.expected_max_area_km2 is not None and area_km2 > cfg.expected_max_area_km2:
        score -= 15
        messages.append("El área resultante es mayor al rango esperado informado por el usuario.")

    score = max(0.0, min(100.0, score))
    if score >= 85:
        cls = "ALTA"
    elif score >= 70:
        cls = "MEDIA"
    else:
        cls = "BAJA"
    return score, cls, messages


def audit_internal_subbasins(
    dem_path: str,
    basin_polygon_wgs84: Polygon,
    cfg: AuditConfig | None = None,
) -> AuditResult:
    """Audita un polígono candidato mediante subcuencas internas.

    El módulo no reemplaza la delimitación hidrológica principal. Su objetivo es
    verificar si la red de drenaje y sus tributarios quedan coherentemente encerrados
    por el polígono candidato de cuenca.
    """
    cfg = cfg or AuditConfig()
    if basin_polygon_wgs84.is_empty or not basin_polygon_wgs84.is_valid:
        raise ValueError("El polígono de cuenca está vacío o es inválido.")

    dem = read_dem_for_audit(dem_path, max_cells=cfg.max_internal_cells)
    basin_poly_dem = geom_to_raster_crs(basin_polygon_wgs84, "EPSG:4326", dem.crs)
    basin_mask = mask_from_polygon(basin_poly_dem, dem)
    if np.count_nonzero(basin_mask) < 50:
        raise ValueError("El polígono de cuenca no se superpone suficientemente con el DEM.")

    d8 = run_d8(dem.array, basin_mask, threshold_cells=cfg.stream_threshold_cells)
    nrows, ncols = dem.array.shape
    n_cells = nrows * ncols
    stream_flat = d8.stream_mask.ravel()
    acc_flat = d8.accumulation.ravel()
    z_flat = dem.array.ravel()
    mainstem = trace_mainstem_from_outlet(d8)
    mainstem_set = set(mainstem)
    ups = upstream_lists(d8.flow_to, n_cells)

    # Borde de cuenca rasterizado y borde del DEM.
    basin_border = _border_mask(basin_mask, cells=cfg.border_buffer_cells)
    dem_edge = np.zeros_like(basin_mask, dtype=bool)
    dem_edge[0, :] = dem_edge[-1, :] = dem_edge[:, 0] = dem_edge[:, -1] = True
    basin_touches_dem_edge = bool(np.any(basin_mask & dem_edge))

    cell_area_km2 = dem.cell_area_approx_m2 / 1_000_000.0
    min_cells = max(1, int(np.ceil(cfg.min_subbasin_area_km2 / max(cell_area_km2, 1e-9))))

    tributary_roots: list[int] = []
    # Raíces de tributarios laterales: vecinos de upstream que llegan al cauce principal pero no pertenecen al cauce principal.
    for m in mainstem:
        for u in ups[m]:
            if stream_flat[u] and u not in mainstem_set:
                tributary_roots.append(int(u))

    # Ordena tributarios por acumulación descendente y evita duplicados anidados por outlets muy cercanos.
    seen_roots: set[int] = set()
    ordered_roots = sorted(set(tributary_roots), key=lambda i: acc_flat[i], reverse=True)
    subbasins: list[SubbasinInfo] = []
    used_masks: list[np.ndarray] = []

    for root in ordered_roots:
        if len(subbasins) >= cfg.max_subbasins:
            break
        if root in seen_roots:
            continue
        upstream_idx = delineate_upstream_area(root, ups)
        upstream_idx = upstream_idx[basin_mask.ravel()[upstream_idx]]
        if upstream_idx.size < min_cells:
            continue
        submask_flat = np.zeros(n_cells, dtype=bool)
        submask_flat[upstream_idx] = True
        submask = submask_flat.reshape((nrows, ncols)) & basin_mask

        # Evita subcuencas casi repetidas: si más de 80% ya fue cubierta por otra, saltar.
        if used_masks:
            covered = np.zeros_like(submask, dtype=bool)
            for um in used_masks:
                covered |= um
            overlap = np.count_nonzero(submask & covered) / max(1, np.count_nonzero(submask))
            if overlap > 0.8:
                continue
        used_masks.append(submask)

        poly = _polygonize_mask(submask, dem, out_crs_wgs84=True)
        if poly is None or poly.is_empty:
            continue
        poly = poly.intersection(basin_polygon_wgs84)
        if poly.is_empty:
            continue
        if poly.geom_type == "MultiPolygon":
            poly = max(list(poly.geoms), key=lambda p: p.area)
        poly = _simplify_wgs84(poly, cfg.simplify_tolerance_m)
        area_km2 = area_km2_wgs84(poly)
        if area_km2 < cfg.min_subbasin_area_km2:
            continue

        sub_z = z_flat[submask.ravel()]
        finite_idx = upstream_idx[np.isfinite(z_flat[upstream_idx])]
        if finite_idx.size == 0:
            continue
        max_idx = int(finite_idx[np.argmax(z_flat[finite_idx])])
        max_lon, max_lat = _cell_xy_wgs84(dem, max_idx)
        outlet_lon, outlet_lat = _cell_xy_wgs84(dem, root)

        # Cabecera de red dentro de la subcuenca: stream head con mayor distancia aproximada al outlet o mayor cota.
        heads = [h for h in stream_heads(d8) if submask.ravel()[h]]
        head_lon = head_lat = head_elev = None
        if heads:
            # Prioriza cota alta; para auditoría de cabeceras es estable.
            h = max(heads, key=lambda idx: z_flat[idx] if np.isfinite(z_flat[idx]) else -np.inf)
            head_lon, head_lat = _cell_xy_wgs84(dem, h)
            head_elev = float(z_flat[h]) if np.isfinite(z_flat[h]) else None

        touches = bool(np.any(submask & basin_border))
        note = "Subcuenca tributaria interna coherente."
        if touches:
            note = "Subcuenca tributaria toca borde del polígono principal; revisar posible corte de parteaguas."

        subbasins.append(
            SubbasinInfo(
                id=len(subbasins) + 1,
                area_km2=float(area_km2),
                outlet_lon=float(outlet_lon),
                outlet_lat=float(outlet_lat),
                max_lon=float(max_lon),
                max_lat=float(max_lat),
                max_elevation_m=float(z_flat[max_idx]),
                head_lon=float(head_lon) if head_lon is not None else None,
                head_lat=float(head_lat) if head_lat is not None else None,
                head_elevation_m=float(head_elev) if head_elev is not None else None,
                mean_elevation_m=float(np.nanmean(sub_z)),
                min_elevation_m=float(np.nanmin(sub_z)),
                cells=int(np.count_nonzero(submask)),
                touches_main_boundary=touches,
                confidence_note=note,
                polygon_wgs84=poly,
            )
        )

    basin_area = area_km2_wgs84(basin_polygon_wgs84)
    score, cls, messages = _audit_score(
        basin_touches_dem_edge=basin_touches_dem_edge,
        n_subbasins=len(subbasins),
        subbasins_touch_boundary=sum(1 for s in subbasins if s.touches_main_boundary),
        stream_cells=int(np.count_nonzero(d8.stream_mask)),
        mainstem_cells=len(mainstem),
        area_km2=basin_area,
        cfg=cfg,
    )

    mainstem_points = [_cell_xy_wgs84(dem, idx) for idx in mainstem]
    return AuditResult(
        score=score,
        classification=cls,
        messages=messages,
        basin_area_km2=basin_area,
        dem_shape_used=dem.array.shape,
        dem_source_shape=dem.source_shape,
        dem_downsample_factor=dem.downsample_factor,
        threshold_cells=d8.threshold_cells,
        stream_cells=int(np.count_nonzero(d8.stream_mask)),
        mainstem_cells=len(mainstem),
        subbasins=subbasins,
        basin_polygon_wgs84=basin_polygon_wgs84,
        mainstem_points_wgs84=mainstem_points,
    )
