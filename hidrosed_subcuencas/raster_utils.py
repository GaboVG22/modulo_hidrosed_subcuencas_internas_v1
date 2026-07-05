from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import numpy as np
import rasterio
from affine import Affine
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom
from shapely.geometry import mapping
from shapely.ops import transform as shp_transform
from pyproj import CRS, Transformer


@dataclass
class DemData:
    array: np.ndarray
    transform: Affine
    crs: CRS
    nodata: float | None
    source_shape: tuple[int, int]
    downsample_factor: int

    @property
    def shape(self) -> tuple[int, int]:
        return self.array.shape

    @property
    def cell_area_approx_m2(self) -> float:
        # Aproximación suficiente para controles internos. Para WGS84 se estima al centro.
        if self.crs.is_projected:
            return abs(self.transform.a * self.transform.e)
        rows, cols = self.array.shape
        cx, cy = rasterio.transform.xy(self.transform, rows // 2, cols // 2)
        # Conversión aproximada grados → metros.
        import math
        lat_rad = math.radians(float(cy))
        m_per_deg_lat = 111_320.0
        m_per_deg_lon = 111_320.0 * math.cos(lat_rad)
        return abs(self.transform.a * m_per_deg_lon * self.transform.e * m_per_deg_lat)


def read_dem_for_audit(dem_path: str, max_cells: int = 2_500_000) -> DemData:
    """Lee un DEM y lo decima si supera `max_cells`.

    La decimación mantiene estabilidad en Streamlit Cloud. El módulo es de auditoría,
    por lo que puede trabajar a resolución interna menor que el DEM original.
    """
    with rasterio.open(dem_path) as src:
        height, width = src.height, src.width
        total = height * width
        factor = max(1, int(np.ceil(np.sqrt(total / max_cells)))) if total > max_cells else 1
        out_height = max(2, int(np.ceil(height / factor)))
        out_width = max(2, int(np.ceil(width / factor)))
        data = src.read(1, out_shape=(out_height, out_width), resampling=rasterio.enums.Resampling.bilinear)
        scale_x = width / out_width
        scale_y = height / out_height
        transform = src.transform * Affine.scale(scale_x, scale_y)
        nodata = src.nodata
        crs = CRS.from_user_input(src.crs) if src.crs else CRS.from_epsg(4326)

    arr = data.astype("float64", copy=False)
    if nodata is not None:
        arr = np.where(arr == nodata, np.nan, arr)
    # Quita valores absurdos típicos de NoData no declarado.
    arr = np.where(arr < -10_000, np.nan, arr)
    return DemData(array=arr, transform=transform, crs=crs, nodata=nodata, source_shape=(height, width), downsample_factor=factor)


def geom_to_raster_crs(geom, src_crs: CRS | str, dst_crs: CRS | str):
    src = CRS.from_user_input(src_crs)
    dst = CRS.from_user_input(dst_crs)
    if src == dst:
        return geom
    transformer = Transformer.from_crs(src, dst, always_xy=True)
    return shp_transform(transformer.transform, geom)


def mask_from_polygon(poly, dem: DemData) -> np.ndarray:
    geoms = [mapping(poly)]
    mask = geometry_mask(geoms, out_shape=dem.array.shape, transform=dem.transform, invert=True, all_touched=True)
    mask &= np.isfinite(dem.array)
    return mask


def rowcol_to_xy(transform: Affine, rows: np.ndarray | int, cols: np.ndarray | int):
    return rasterio.transform.xy(transform, rows, cols, offset="center")


def xy_to_rowcol(transform: Affine, x: float, y: float) -> tuple[int, int]:
    col, row = ~transform * (x, y)
    return int(round(row)), int(round(col))
