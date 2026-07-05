from __future__ import annotations

from dataclasses import dataclass
from math import floor
from typing import Iterable

from pyproj import CRS, Geod, Transformer
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import transform

WGS84 = CRS.from_epsg(4326)
GEOD = Geod(ellps="WGS84")


def utm_crs_for_lonlat(lon: float, lat: float) -> CRS:
    zone = int(floor((lon + 180.0) / 6.0) + 1)
    epsg = 32700 + zone if lat < 0 else 32600 + zone
    return CRS.from_epsg(epsg)


def project_geom(geom, src_crs: CRS | str, dst_crs: CRS | str):
    src = CRS.from_user_input(src_crs)
    dst = CRS.from_user_input(dst_crs)
    if src == dst:
        return geom
    transformer = Transformer.from_crs(src, dst, always_xy=True)
    return transform(transformer.transform, geom)


def area_km2_wgs84(poly: Polygon) -> float:
    if poly.is_empty:
        return 0.0
    area, _ = GEOD.geometry_area_perimeter(poly)
    return abs(area) / 1_000_000.0


def length_km_wgs84(line: LineString) -> float:
    if line.is_empty or len(line.coords) < 2:
        return 0.0
    total = 0.0
    coords = list(line.coords)
    for (x1, y1), (x2, y2) in zip(coords[:-1], coords[1:]):
        _, _, d = GEOD.inv(x1, y1, x2, y2)
        total += d
    return total / 1000.0


def representative_crs_for_geom(geom) -> CRS:
    c = geom.representative_point()
    return utm_crs_for_lonlat(c.x, c.y)


def distance_m_wgs84(a: Point, b: Point) -> float:
    _, _, d = GEOD.inv(a.x, a.y, b.x, b.y)
    return float(d)
