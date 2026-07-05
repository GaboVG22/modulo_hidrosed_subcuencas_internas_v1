"""HidroSed - Auditoría por subcuencas internas.

Módulo liviano para auditar un polígono candidato de cuenca usando red de drenaje
interna, tributarios, cabeceras y máximos topográficos por subcuenca.
"""

from .subbasin_audit import audit_internal_subbasins, AuditConfig, AuditResult
from .io_utils import read_vector_file
from .export import build_audit_kmz, build_audit_json

__all__ = [
    "audit_internal_subbasins",
    "AuditConfig",
    "AuditResult",
    "read_vector_file",
    "build_audit_kmz",
    "build_audit_json",
]
