from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Orden D8: NW, N, NE, W, E, SW, S, SE
NEIGHBORS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
DIST = np.array([np.sqrt(2), 1.0, np.sqrt(2), 1.0, 1.0, np.sqrt(2), 1.0, np.sqrt(2)], dtype="float64")


@dataclass
class D8Result:
    flow_to: np.ndarray  # índice plano aguas abajo o -1
    accumulation: np.ndarray
    valid_mask: np.ndarray
    stream_mask: np.ndarray
    threshold_cells: int

    @property
    def shape(self) -> tuple[int, int]:
        return self.accumulation.shape


def compute_d8_flow(dem: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """Calcula flujo D8 por pendiente descendente más fuerte.

    Es deliberadamente liviano para auditoría. No reemplaza un motor hidrológico
    completo con fill/breach, pero es suficiente para verificar estructura interna.
    """
    nrows, ncols = dem.shape
    flat_to = np.full(nrows * ncols, -1, dtype=np.int64)
    z = dem

    for r in range(nrows):
        for c in range(ncols):
            if not valid_mask[r, c] or not np.isfinite(z[r, c]):
                continue
            best_drop = 0.0
            best_idx = -1
            z0 = z[r, c]
            for k, (dr, dc) in enumerate(NEIGHBORS):
                rr, cc = r + dr, c + dc
                if rr < 0 or rr >= nrows or cc < 0 or cc >= ncols:
                    continue
                if not valid_mask[rr, cc] or not np.isfinite(z[rr, cc]):
                    continue
                drop = (z0 - z[rr, cc]) / DIST[k]
                if drop > best_drop:
                    best_drop = drop
                    best_idx = rr * ncols + cc
            flat_to[r * ncols + c] = best_idx
    return flat_to


def compute_accumulation(dem: np.ndarray, valid_mask: np.ndarray, flow_to: np.ndarray) -> np.ndarray:
    nrows, ncols = dem.shape
    acc = np.zeros(nrows * ncols, dtype="float64")
    valid_flat = valid_mask.ravel()
    acc[valid_flat] = 1.0
    z_flat = dem.ravel()
    # Orden descendente de cota: las celdas altas aportan a las bajas.
    valid_indices = np.where(valid_flat & np.isfinite(z_flat))[0]
    order = valid_indices[np.argsort(z_flat[valid_indices])[::-1]]
    for idx in order:
        dst = flow_to[idx]
        if dst >= 0:
            acc[dst] += acc[idx]
    return acc.reshape((nrows, ncols))


def upstream_lists(flow_to: np.ndarray, n_cells: int) -> list[list[int]]:
    ups: list[list[int]] = [[] for _ in range(n_cells)]
    for src, dst in enumerate(flow_to):
        if dst >= 0 and dst < n_cells:
            ups[int(dst)].append(int(src))
    return ups


def auto_threshold_cells(accumulation: np.ndarray, valid_mask: np.ndarray, target_stream_fraction: float = 0.01) -> int:
    vals = accumulation[valid_mask]
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return 100
    # Umbral aproximado: top 1 % de acumulación, mínimo 50 celdas.
    thr = int(max(50, np.nanpercentile(vals, 100 * (1.0 - target_stream_fraction))))
    return thr


def run_d8(dem: np.ndarray, valid_mask: np.ndarray, threshold_cells: int | None = None) -> D8Result:
    flow_to = compute_d8_flow(dem, valid_mask)
    acc = compute_accumulation(dem, valid_mask, flow_to)
    if threshold_cells is None or threshold_cells <= 0:
        threshold_cells = auto_threshold_cells(acc, valid_mask)
    stream = (acc >= threshold_cells) & valid_mask
    return D8Result(flow_to=flow_to, accumulation=acc, valid_mask=valid_mask, stream_mask=stream, threshold_cells=int(threshold_cells))


def trace_mainstem_from_outlet(d8: D8Result) -> list[int]:
    """Traza cauce principal desde salida probable hacia cabecera.

    Salida probable = celda de la red con máxima acumulación.
    En cada paso aguas arriba se toma el upstream con mayor acumulación.
    """
    nrows, ncols = d8.shape
    if not np.any(d8.stream_mask):
        return []
    stream_flat = d8.stream_mask.ravel()
    acc_flat = d8.accumulation.ravel()
    outlet = int(np.argmax(np.where(stream_flat, acc_flat, -1)))
    ups = upstream_lists(d8.flow_to, nrows * ncols)
    main = [outlet]
    current = outlet
    seen = {current}
    while True:
        cand = [u for u in ups[current] if stream_flat[u]]
        if not cand:
            break
        nxt = max(cand, key=lambda i: acc_flat[i])
        if nxt in seen:
            break
        main.append(int(nxt))
        seen.add(int(nxt))
        current = int(nxt)
    return main


def delineate_upstream_area(start_idx: int, ups: list[list[int]], max_cells: int | None = None) -> np.ndarray:
    """Devuelve índices planos que drenan al punto `start_idx`, incluyendo start_idx."""
    stack = [int(start_idx)]
    visited: set[int] = set()
    while stack:
        idx = stack.pop()
        if idx in visited:
            continue
        visited.add(idx)
        if max_cells is not None and len(visited) > max_cells:
            break
        stack.extend(ups[idx])
    return np.fromiter(visited, dtype=np.int64, count=len(visited))


def stream_heads(d8: D8Result) -> list[int]:
    nrows, ncols = d8.shape
    stream_flat = d8.stream_mask.ravel()
    ups = upstream_lists(d8.flow_to, nrows * ncols)
    heads = []
    for idx in np.where(stream_flat)[0]:
        if not any(stream_flat[u] for u in ups[int(idx)]):
            heads.append(int(idx))
    return heads
