from __future__ import annotations

import json
import os
import re
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from shapely.geometry import LineString, MultiPolygon, Point, Polygon, shape
from shapely.ops import unary_union


@dataclass
class VectorContent:
    """Contenido vectorial extraído desde KMZ/KML/GeoJSON."""

    points: list[Point]
    lines: list[LineString]
    polygons: list[Polygon]
    names: list[str]

    @property
    def first_polygon(self) -> Polygon | None:
        if not self.polygons:
            return None
        geom = unary_union(self.polygons)
        if isinstance(geom, Polygon):
            return geom
        if isinstance(geom, MultiPolygon):
            return max(list(geom.geoms), key=lambda g: g.area)
        return None

    @property
    def first_point(self) -> Point | None:
        return self.points[0] if self.points else None

    @property
    def first_line(self) -> LineString | None:
        return self.lines[0] if self.lines else None


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _iter_by_local_name(root: ET.Element, local_name: str) -> Iterable[ET.Element]:
    for el in root.iter():
        if _strip_ns(el.tag) == local_name:
            yield el


def _text_of_first(parent: ET.Element, local_name: str) -> str | None:
    for el in parent.iter():
        if _strip_ns(el.tag) == local_name and el.text:
            return el.text.strip()
    return None


def _parse_coord_text(text: str) -> list[tuple[float, float, float]]:
    coords: list[tuple[float, float, float]] = []
    cleaned = re.sub(r"\s+", " ", text.strip())
    for token in cleaned.split(" "):
        if not token:
            continue
        parts = token.split(",")
        if len(parts) < 2:
            continue
        try:
            lon = float(parts[0])
            lat = float(parts[1])
            z = float(parts[2]) if len(parts) >= 3 and parts[2] not in ("", None) else 0.0
            coords.append((lon, lat, z))
        except ValueError:
            continue
    return coords


def _read_kml_text(path: str | os.PathLike[str]) -> str:
    path = str(path)
    if path.lower().endswith(".kmz"):
        with zipfile.ZipFile(path, "r") as zf:
            kml_names = [n for n in zf.namelist() if n.lower().endswith(".kml")]
            if not kml_names:
                raise ValueError("El KMZ no contiene archivo .kml interno.")
            # Prioriza doc.kml, si existe.
            kml_name = "doc.kml" if "doc.kml" in kml_names else kml_names[0]
            return zf.read(kml_name).decode("utf-8", errors="replace")
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _read_kml(path: str | os.PathLike[str]) -> VectorContent:
    text = _read_kml_text(path)
    root = ET.fromstring(text)
    points: list[Point] = []
    lines: list[LineString] = []
    polygons: list[Polygon] = []
    names: list[str] = []

    for placemark in _iter_by_local_name(root, "Placemark"):
        name = _text_of_first(placemark, "name") or "sin_nombre"
        names.append(name)

        # Puntos
        for point_el in _iter_by_local_name(placemark, "Point"):
            coord_text = _text_of_first(point_el, "coordinates")
            if not coord_text:
                continue
            coords = _parse_coord_text(coord_text)
            if coords:
                lon, lat, _ = coords[0]
                points.append(Point(lon, lat))

        # Líneas
        for line_el in _iter_by_local_name(placemark, "LineString"):
            coord_text = _text_of_first(line_el, "coordinates")
            if not coord_text:
                continue
            coords = _parse_coord_text(coord_text)
            xy = [(lon, lat) for lon, lat, _ in coords]
            if len(xy) >= 2:
                lines.append(LineString(xy))

        # Polígonos: toma outerBoundaryIs.
        for poly_el in _iter_by_local_name(placemark, "Polygon"):
            outer_coords: list[tuple[float, float]] | None = None
            holes: list[list[tuple[float, float]]] = []
            for outer in _iter_by_local_name(poly_el, "outerBoundaryIs"):
                coord_text = _text_of_first(outer, "coordinates")
                if coord_text:
                    parsed = _parse_coord_text(coord_text)
                    outer_coords = [(lon, lat) for lon, lat, _ in parsed]
                    break
            for inner in _iter_by_local_name(poly_el, "innerBoundaryIs"):
                coord_text = _text_of_first(inner, "coordinates")
                if coord_text:
                    parsed = _parse_coord_text(coord_text)
                    hole = [(lon, lat) for lon, lat, _ in parsed]
                    if len(hole) >= 4:
                        holes.append(hole)
            if outer_coords and len(outer_coords) >= 4:
                poly = Polygon(outer_coords, holes=holes)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if isinstance(poly, Polygon) and not poly.is_empty:
                    polygons.append(poly)

    return VectorContent(points=points, lines=lines, polygons=polygons, names=names)


def _read_geojson(path: str | os.PathLike[str]) -> VectorContent:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    features: list[dict[str, Any]]
    if data.get("type") == "FeatureCollection":
        features = data.get("features", [])
    elif data.get("type") == "Feature":
        features = [data]
    else:
        features = [{"type": "Feature", "geometry": data, "properties": {}}]

    points: list[Point] = []
    lines: list[LineString] = []
    polygons: list[Polygon] = []
    names: list[str] = []
    for feat in features:
        geom_data = feat.get("geometry")
        if not geom_data:
            continue
        geom = shape(geom_data)
        names.append(str(feat.get("properties", {}).get("name", "sin_nombre")))
        if isinstance(geom, Point):
            points.append(geom)
        elif isinstance(geom, LineString):
            lines.append(geom)
        elif isinstance(geom, Polygon):
            polygons.append(geom if geom.is_valid else geom.buffer(0))
        elif isinstance(geom, MultiPolygon):
            for g in geom.geoms:
                polygons.append(g if g.is_valid else g.buffer(0))
    return VectorContent(points=points, lines=lines, polygons=polygons, names=names)


def read_vector_file(path: str | os.PathLike[str]) -> VectorContent:
    """Lee KMZ, KML o GeoJSON simple y devuelve puntos, líneas y polígonos en WGS84.

    La función evita `geopandas` para mantener compatibilidad en Streamlit Cloud.
    """
    suffix = str(path).lower()
    if suffix.endswith((".kml", ".kmz")):
        return _read_kml(path)
    if suffix.endswith((".geojson", ".json")):
        return _read_geojson(path)
    raise ValueError("Formato no soportado. Use KMZ, KML, GeoJSON o JSON.")


def save_uploaded_file(uploaded_file: Any, suffix: str | None = None) -> str:
    """Guarda un archivo de Streamlit en ruta temporal y devuelve el path."""
    name = getattr(uploaded_file, "name", "uploaded")
    if suffix is None:
        suffix = Path(name).suffix or ".dat"
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        f.write(uploaded_file.getbuffer())
    return path
