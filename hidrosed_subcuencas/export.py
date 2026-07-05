from __future__ import annotations

import html
import json
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable

from shapely.geometry import LineString, Point, Polygon

from .subbasin_audit import AuditResult


def _coords_polygon(poly: Polygon) -> str:
    def ring_to_text(coords):
        return " ".join(f"{x:.8f},{y:.8f},0" for x, y in coords)
    outer = ring_to_text(poly.exterior.coords)
    inner_text = ""
    for interior in poly.interiors:
        inner_text += f"<innerBoundaryIs><LinearRing><coordinates>{ring_to_text(interior.coords)}</coordinates></LinearRing></innerBoundaryIs>"
    return f"<outerBoundaryIs><LinearRing><coordinates>{outer}</coordinates></LinearRing></outerBoundaryIs>{inner_text}"


def _placemark_polygon(name: str, poly: Polygon, style: str, desc: str = "") -> str:
    return f"""
<Placemark>
  <name>{html.escape(name)}</name>
  <description>{html.escape(desc)}</description>
  <styleUrl>#{style}</styleUrl>
  <Polygon>{_coords_polygon(poly)}</Polygon>
</Placemark>
"""


def _placemark_point(name: str, lon: float, lat: float, style: str, desc: str = "") -> str:
    return f"""
<Placemark>
  <name>{html.escape(name)}</name>
  <description>{html.escape(desc)}</description>
  <styleUrl>#{style}</styleUrl>
  <Point><coordinates>{lon:.8f},{lat:.8f},0</coordinates></Point>
</Placemark>
"""


def _placemark_line(name: str, coords: list[tuple[float, float]], style: str, desc: str = "") -> str:
    coord_text = " ".join(f"{x:.8f},{y:.8f},0" for x, y in coords)
    return f"""
<Placemark>
  <name>{html.escape(name)}</name>
  <description>{html.escape(desc)}</description>
  <styleUrl>#{style}</styleUrl>
  <LineString><tessellate>1</tessellate><coordinates>{coord_text}</coordinates></LineString>
</Placemark>
"""


def _kml_header(name: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
<Document>
<name>{html.escape(name)}</name>
<Style id="basin"><LineStyle><color>ff00aa00</color><width>3</width></LineStyle><PolyStyle><color>2200ff00</color></PolyStyle></Style>
<Style id="subbasin"><LineStyle><color>ff00ffff</color><width>2</width></LineStyle><PolyStyle><color>22ffff00</color></PolyStyle></Style>
<Style id="subbasin_warn"><LineStyle><color>ff0000ff</color><width>3</width></LineStyle><PolyStyle><color>330000ff</color></PolyStyle></Style>
<Style id="mainstem"><LineStyle><color>ffff0000</color><width>4</width></LineStyle></Style>
<Style id="outlet"><IconStyle><color>ff0000ff</color><scale>1.0</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/red-circle.png</href></Icon></IconStyle></Style>
<Style id="maxpoint"><IconStyle><color>ff00ffff</color><scale>0.9</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/ylw-circle.png</href></Icon></IconStyle></Style>
<Style id="headpoint"><IconStyle><color>ffffaa00</color><scale>0.8</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/blu-circle.png</href></Icon></IconStyle></Style>
"""


def _kml_footer() -> str:
    return "</Document>\n</kml>\n"


def build_audit_kml(result: AuditResult, document_name: str = "Auditoría subcuencas HidroSed") -> str:
    parts = [_kml_header(document_name)]
    parts.append("<Folder><name>Cuenca principal</name>")
    if result.basin_polygon_wgs84 is not None:
        desc = f"Área: {result.basin_area_km2:.3f} km²\nConfiabilidad: {result.score:.1f}% ({result.classification})"
        parts.append(_placemark_polygon("Cuenca candidata auditada", result.basin_polygon_wgs84, "basin", desc))
    parts.append("</Folder>")

    if result.mainstem_points_wgs84 and len(result.mainstem_points_wgs84) >= 2:
        parts.append("<Folder><name>Cauce principal interno estimado</name>")
        parts.append(_placemark_line("Cauce principal interno estimado", result.mainstem_points_wgs84, "mainstem"))
        parts.append("</Folder>")

    parts.append("<Folder><name>Subcuencas internas</name>")
    for s in result.subbasins:
        if s.polygon_wgs84 is not None:
            style = "subbasin_warn" if s.touches_main_boundary else "subbasin"
            desc = (
                f"Área: {s.area_km2:.3f} km²\n"
                f"Cota máxima: {s.max_elevation_m:.2f} m\n"
                f"Cota media: {s.mean_elevation_m:.2f} m\n"
                f"Observación: {s.confidence_note}"
            )
            parts.append(_placemark_polygon(f"Subcuenca interna {s.id}", s.polygon_wgs84, style, desc))
        parts.append(_placemark_point(f"Salida tributario {s.id}", s.outlet_lon, s.outlet_lat, "outlet", f"Subcuenca {s.id}"))
        parts.append(_placemark_point(f"Máximo topográfico subcuenca {s.id}", s.max_lon, s.max_lat, "maxpoint", f"Cota: {s.max_elevation_m:.2f} m"))
        if s.head_lon is not None and s.head_lat is not None:
            parts.append(_placemark_point(f"Cabecera red subcuenca {s.id}", s.head_lon, s.head_lat, "headpoint", f"Cota: {s.head_elevation_m}"))
    parts.append("</Folder>")

    parts.append("<Folder><name>Informe</name>")
    desc = "\n".join(result.messages)
    # Punto invisible de resumen, si se puede.
    if result.basin_polygon_wgs84 is not None:
        rp = result.basin_polygon_wgs84.representative_point()
        parts.append(_placemark_point("Resumen auditoría", rp.x, rp.y, "maxpoint", desc))
    parts.append("</Folder>")
    parts.append(_kml_footer())
    return "\n".join(parts)


def build_audit_kmz(result: AuditResult, output_path: str | None = None, document_name: str = "Auditoría subcuencas HidroSed") -> str:
    if output_path is None:
        fd, output_path = tempfile.mkstemp(suffix=".kmz")
        os.close(fd)
    kml = build_audit_kml(result, document_name=document_name)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml.encode("utf-8"))
    return output_path


def build_audit_json(result: AuditResult, output_path: str | None = None) -> str:
    if output_path is None:
        fd, output_path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
    Path(output_path).write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path
