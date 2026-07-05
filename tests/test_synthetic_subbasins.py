from __future__ import annotations

import os
import tempfile
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Polygon

from hidrosed_subcuencas import AuditConfig, audit_internal_subbasins, build_audit_json, build_audit_kmz


class TestSyntheticSubbasins(unittest.TestCase):
    def test_synthetic_basin_audit(self):
        n = 120
        rows, cols = np.indices((n, n))
        # Superficie sintética: salida baja en el sur, cotas más altas hacia cabeceras.
        outlet_r, outlet_c = 112, 60
        dem = np.sqrt((rows - outlet_r) ** 2 + (cols - outlet_c) ** 2).astype("float32")
        # Agrega dos vaguadas suaves que confluyen hacia el centro para forzar tributarios.
        dem -= 8.0 * np.exp(-((cols - 35) ** 2) / 80.0) * (rows / n)
        dem -= 8.0 * np.exp(-((cols - 85) ** 2) / 80.0) * (rows / n)
        dem += 0.03 * rows

        transform = from_origin(-71.2, -30.7, 0.001, 0.001)
        fd, path = tempfile.mkstemp(suffix=".tif")
        os.close(fd)
        try:
            with rasterio.open(
                path,
                "w",
                driver="GTiff",
                height=n,
                width=n,
                count=1,
                dtype="float32",
                crs="EPSG:4326",
                transform=transform,
            ) as dst:
                dst.write(dem, 1)

            basin = Polygon([
                (-71.19, -30.71),
                (-71.09, -30.71),
                (-71.09, -30.81),
                (-71.19, -30.81),
                (-71.19, -30.71),
            ])
            cfg = AuditConfig(max_internal_cells=500_000, stream_threshold_cells=25, min_subbasin_area_km2=0.01, max_subbasins=20, simplify_tolerance_m=5)
            result = audit_internal_subbasins(path, basin, cfg)
            self.assertGreaterEqual(result.stream_cells, 1)
            self.assertGreaterEqual(result.mainstem_cells, 1)
            self.assertIn(result.classification, {"ALTA", "MEDIA", "BAJA"})
            kmz = build_audit_kmz(result)
            js = build_audit_json(result)
            self.assertTrue(os.path.exists(kmz))
            self.assertTrue(os.path.exists(js))
        finally:
            if os.path.exists(path):
                os.remove(path)


if __name__ == "__main__":
    unittest.main()
