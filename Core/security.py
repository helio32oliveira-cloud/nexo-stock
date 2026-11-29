"""Controles básicos de segurança para execução local do NEXO Stock Intelligence.

Não substitui autenticação, criptografia de disco, isolamento multiusuário ou revisão jurídica.
"""
from __future__ import annotations

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MiB
MAX_DATA_ROWS = 250_000
MAX_DATA_COLUMNS = 200
ALLOWED_DATA_EXTENSIONS = {"csv", "xlsx", "xls"}

SESSION_DATA_KEYS = {
    "ingestion_result", "last_upload_name", "management_diagnostic",
    "executive_report", "integrated_analysis",
}


def validate_upload_payload(file_name: str, payload: bytes,
                            max_bytes: int = MAX_UPLOAD_BYTES) -> tuple[bool, str | None]:
    suffix = str(file_name).lower().rsplit(".", 1)[-1] if "." in str(file_name) else ""
    if suffix not in ALLOWED_DATA_EXTENSIONS:
        return False, "Formato não permitido. Utilize CSV ou Excel (XLS/XLSX)."
    if not isinstance(payload, (bytes, bytearray)):
        return False, "Conteúdo do arquivo inválido."
    if len(payload) == 0:
        return False, "O arquivo está vazio."
    if len(payload) > max_bytes:
        return False, f"Arquivo acima do limite de {max_bytes // (1024 * 1024)} MB."
    return True, None


def validate_dataframe_dimensions(row_count: int, column_count: int) -> tuple[bool, str | None]:
    if column_count > MAX_DATA_COLUMNS:
        return False, f"A planilha excede o limite de {MAX_DATA_COLUMNS} colunas."
    if row_count > MAX_DATA_ROWS:
        return False, f"A planilha excede o limite de {MAX_DATA_ROWS:,} linhas."
    return True, None


def clear_session_data(state) -> None:
    """Remove resultados e controles de sessão relacionados a dados do cliente."""
    for key in list(state.keys()):
        if key in SESSION_DATA_KEYS or key.startswith((
            "map_", "action_", "reason_", "new_", "resolve_", "workflow_",
            "xyz_", "replenishment_", "eoq_", "opt_", "diag_", "run_", "build_",
        )):
            state.pop(key, None)
