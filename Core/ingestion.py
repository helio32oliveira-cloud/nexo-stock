from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, BinaryIO
import csv
import json
import re

import pandas as pd

from core.security import validate_upload_payload, validate_dataframe_dimensions


@dataclass
class IngestionResult:
    status: str
    file_name: str
    raw_df: pd.DataFrame | None = None
    normalized_df: pd.DataFrame | None = None
    detected_columns: list[str] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)
    confidence: dict[str, str] = field(default_factory=dict)
    issues: list[dict[str, Any]] = field(default_factory=list)
    audit_trail: list[dict[str, Any]] = field(default_factory=list)
    profile: dict[str, Any] | None = None
    schema_readiness: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    message: str | None = None
    source_header_row: int | None = None


# Canonical field -> accepted source-column labels.
SYNONYMS = {
    "item_code": ["codigo", "cod", "cod ref", "cod referencia", "sku", "referencia", "item code", "codigo produto"],
    "description": ["descricao", "desc", "desc do material", "material", "produto", "description"],
    "unit": ["unidade", "unid", "un", "u m", "um", "unit"],
    "quantity": ["quantidade", "qtd", "saldo", "saldo atual", "estoque", "stock", "quantity"],
    "unit_cost": ["custo", "custo medio", "custo unitario", "valor unitario", "preco custo", "unit cost"],
    "sale_price": ["preco venda", "valor venda", "preco unitario venda", "sale price"],
    "total_value": ["valor total", "valor estoque", "total estoque", "total value"],
    "movement_date": ["ultima saida", "ultima movimentacao", "data ultima saida", "data movimento", "movement date"],
    "lead_time": ["prazo entrega", "prazo reposicao", "lead time", "tempo reposicao"],
    "annual_demand": ["consumo anual", "demanda anual", "venda anual", "annual demand"],
    "supplier": ["fornecedor", "supplier"],
    "open_orders": ["pedidos abertos", "ordens abertas", "compras em aberto", "open orders"],
    "location": ["localizacao", "endereco", "posicao", "deposito", "location"],
}

REQUIRED_FOR_ABC = {"item_code", "quantity", "unit_cost"}


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _norm_label(value: Any) -> str:
    import unicodedata
    s = str(value).strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _audit(result: IngestionResult, stage: str, actor_reason: str,
           row_id: Any = None, item_code: Any = None, field_name: str = None,
           old_value: Any = None, new_value: Any = None) -> None:
    result.audit_trail.append({
        "timestamp": _now(),
        "stage": stage,
        "row_id": None if row_id is None else str(row_id),
        "item_code": None if item_code is None else str(item_code),
        "field": field_name,
        "old_value": _safe_value(old_value),
        "new_value": _safe_value(new_value),
        "actor_reason": actor_reason,
    })


def _safe_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    # pd.isna can return an array for non-scalar objects; only accept scalar truth values.
    try:
        missing = pd.isna(value)
        if isinstance(missing, (bool,)) and missing:
            return None
        if getattr(missing, "ndim", 1) == 0 and bool(missing):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return value if isinstance(value, (str, int, float, bool)) else str(value)


def _read_bytes(file_obj: Any) -> bytes:
    if isinstance(file_obj, bytes):
        return file_obj
    if hasattr(file_obj, "getvalue"):
        return file_obj.getvalue()
    if hasattr(file_obj, "read"):
        pos = None
        try:
            pos = file_obj.tell()
            file_obj.seek(0)
        except Exception:
            pass
        data = file_obj.read()
        if pos is not None:
            try:
                file_obj.seek(pos)
            except Exception:
                pass
        return data
    raise TypeError("O arquivo deve ser bytes ou um objeto com método read().")


def _decode_csv(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _detect_csv_header(text: str) -> tuple[pd.DataFrame, int, str]:
    lines = text.splitlines()
    candidates = []
    for idx, line in enumerate(lines[:40]):
        if not line.strip():
            continue
        delim = max([";", ",", "\t", "|"], key=lambda d: line.count(d))
        cells = [c.strip() for c in line.split(delim)]
        normalized = [_norm_label(c) for c in cells]
        hits = 0
        for c in normalized:
            if any(c == _norm_label(alias) or _norm_label(alias) in c for aliases in SYNONYMS.values() for alias in aliases):
                hits += 1
        # Prefer lines with multiple cells and recognizable column labels.
        score = hits * 10 + min(len(cells), 20)
        if len(cells) >= 3:
            candidates.append((score, idx, delim))
    if not candidates:
        raise ValueError("Não foi possível identificar a linha de cabeçalho do CSV.")
    _, header_idx, delimiter = max(candidates, key=lambda x: x[0])
    df = pd.read_csv(
        BytesIO(text.encode("utf-8")),
        sep=delimiter,
        skiprows=header_idx,
        header=0,
        dtype=object,
        engine="python",
        on_bad_lines="error",
    )
    return df, header_idx, delimiter


def _read_excel(data: bytes) -> tuple[pd.DataFrame, int]:
    xls = pd.ExcelFile(BytesIO(data))
    best = None
    for sheet in xls.sheet_names:
        preview = pd.read_excel(xls, sheet_name=sheet, header=None, nrows=40, dtype=object)
        for idx, row in preview.iterrows():
            vals = [_norm_label(v) for v in row.tolist() if pd.notna(v)]
            hits = sum(
                1 for c in vals
                if any(c == _norm_label(a) or _norm_label(a) in c
                       for aliases in SYNONYMS.values() for a in aliases)
            )
            score = hits * 10 + len(vals)
            if len(vals) >= 3 and (best is None or score > best[0]):
                best = (score, sheet, int(idx))
    if best is None:
        raise ValueError("Não foi possível identificar o cabeçalho do Excel.")
    _, sheet, header_idx = best
    return pd.read_excel(xls, sheet_name=sheet, header=header_idx, dtype=object), header_idx


def _suggest_mapping(columns: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    mapping: dict[str, str] = {}
    confidence: dict[str, str] = {}
    for canonical, aliases in SYNONYMS.items():
        alias_norms = {_norm_label(a) for a in aliases}
        best_col = None
        best_score = 0
        for col in columns:
            col_norm = _norm_label(col)
            score = 0
            if col_norm in alias_norms:
                score = 100
            else:
                for alias in alias_norms:
                    if alias and (alias in col_norm or col_norm in alias):
                        score = max(score, 88 if len(alias) > 4 else 78)
                    else:
                        # Lightweight token overlap; deliberately conservative.
                        at, ct = set(alias.split()), set(col_norm.split())
                        if at and ct:
                            overlap = len(at & ct) / len(at | ct)
                            score = max(score, int(overlap * 80))
            if score > best_score:
                best_score, best_col = score, col
        if best_col is not None and best_score >= 65:
            mapping[canonical] = best_col
            confidence[canonical] = "green" if best_score >= 90 else ("yellow" if best_score >= 75 else "red")
    return mapping, confidence


def analyze_upload(file_obj: Any, file_name: str) -> IngestionResult:
    try:
        data = _read_bytes(file_obj)
        valid, reason = validate_upload_payload(file_name, data)
        if not valid:
            code = "UNSUPPORTED_FILE" if str(file_name).lower().rsplit(".", 1)[-1] not in {"csv", "xlsx", "xls"} else "UPLOAD_REJECTED"
            return IngestionResult("error", file_name, error_code=code, message=reason)
        suffix = str(file_name).lower().rsplit(".", 1)[-1] if "." in str(file_name) else ""
        if suffix == "csv":
            text = _decode_csv(data)
            df, header_row, _ = _detect_csv_header(text)
        elif suffix in ("xlsx", "xls"):
            df, header_row = _read_excel(data)
        else:
            return IngestionResult("error", file_name, error_code="UNSUPPORTED_FILE",
                                   message="Formato não suportado. Utilize CSV ou Excel.")
        df.columns = [str(c).strip() for c in df.columns]
        dimensions_ok, dimensions_reason = validate_dataframe_dimensions(len(df), len(df.columns))
        if not dimensions_ok:
            return IngestionResult("error", file_name, error_code="DIMENSION_LIMIT", message=dimensions_reason)
        mapping, confidence = _suggest_mapping(list(df.columns))
        result = IngestionResult(
            status="success",
            file_name=file_name,
            raw_df=df.copy(deep=True),
            detected_columns=list(df.columns),
            mapping=mapping,
            confidence=confidence,
            source_header_row=header_row,
            message="Arquivo analisado. Confirme o mapeamento antes de prosseguir.",
        )
        _audit(result, "analyze_upload", "Leitura e reconhecimento inicial do arquivo.")
        return result
    except Exception:
        # Não expõe detalhes internos da biblioteca nem fragmentos do arquivo enviado.
        return IngestionResult("error", file_name, error_code="READ_ERROR",
                               message="Não foi possível ler o arquivo. Verifique o formato, a integridade e o cabeçalho.")


def match_profile(result: IngestionResult, profiles: list[dict] | None) -> IngestionResult:
    profiles = profiles or []
    source_cols = {_norm_label(c) for c in result.detected_columns}
    for profile in profiles:
        profile_map = profile.get("column_mapping", {}) if isinstance(profile, dict) else {}
        matched = {}
        for canonical, source in profile_map.items():
            if _norm_label(source) in source_cols:
                actual = next(c for c in result.detected_columns if _norm_label(c) == _norm_label(source))
                matched[canonical] = actual
        if matched:
            result.mapping.update(matched)
            result.profile = profile
            for canonical in matched:
                result.confidence[canonical] = "green"
            _audit(result, "match_profile", f"Perfil '{profile.get('profile_name', 'sem nome')}' aplicado.")
            break
    return result


def _to_number(value: Any) -> float | None:
    """Convert common Brazilian/US numeric formats without silently guessing badly."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value).strip()
    if not raw or raw.lower() in ("nan", "none", "null", "-"):
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    s = raw.strip("() ").replace("R$", "").replace("r$", "").replace(" ", "")
    s = re.sub(r"[^0-9,.-]", "", s)
    if not s or s in ("-", ".", ","):
        return None
    # If both separators occur, the rightmost is treated as decimal separator.
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        # A single comma with one/two trailing digits is decimal; otherwise thousands.
        tail = s.rsplit(",", 1)[-1]
        s = s.replace(",", ".") if len(tail) in (1, 2) else s.replace(",", "")
    elif s.count(".") > 1:
        parts = s.split(".")
        s = "".join(parts[:-1]) + "." + parts[-1]
    try:
        number = float(s)
        return -number if negative else number
    except ValueError:
        return None


def _make_issue(issue_id: str, kind: str, severity: str, message: str,
                row_id: Any = None, item_code: Any = None, field_name: str = None,
                value: Any = None) -> dict:
    return {
        "issue_id": issue_id,
        "type": kind,
        "severity": severity,
        "message": message,
        "row_id": None if row_id is None else int(row_id),
        "item_code": None if item_code is None else str(item_code),
        "field": field_name,
        "value": _safe_value(value),
        "status": "pending",
    }


def apply_mapping(result: IngestionResult, mapping_overrides: dict | None = None) -> IngestionResult:
    if result.status != "success" or result.raw_df is None:
        return result
    # When the UI submits a mapping, it is the complete mapping state. This allows
    # a user to explicitly unmap a field instead of retaining stale associations.
    mapping = dict(result.mapping) if mapping_overrides is None else dict(mapping_overrides)
    unknown_fields = sorted(set(mapping) - set(SYNONYMS))
    missing_sources = sorted({v for v in mapping.values() if v not in result.raw_df.columns})
    if unknown_fields or missing_sources:
        raise ValueError(f"Mapeamento inválido. Campos desconhecidos: {unknown_fields}; colunas ausentes: {missing_sources}")
    if len(set(mapping.values())) != len(mapping.values()):
        raise ValueError("Uma mesma coluna original não pode alimentar mais de um campo padronizado.")

    result.mapping = mapping
    normalized = pd.DataFrame(index=result.raw_df.index)
    for canonical, source in mapping.items():
        normalized[canonical] = result.raw_df[source].copy()
    normalized = normalized.reset_index(drop=True)
    result.normalized_df = normalized
    result.issues = []

    if "quantity" in normalized.columns:
        for idx, value in normalized["quantity"].items():
            number = _to_number(value)
            if number is not None and number < 0:
                code = normalized.loc[idx, "item_code"] if "item_code" in normalized.columns else None
                result.issues.append(_make_issue(
                    f"ISS_NEG_QTY_{idx + 1:05d}", "negative_quantity", "high",
                    "Saldo negativo identificado; requer conferência.", idx, code, "quantity", value
                ))

    if "item_code" in normalized.columns:
        codes = normalized["item_code"].fillna("").astype(str).str.strip()
        duplicated = codes.ne("") & codes.duplicated(keep=False)
        for sequence, code in enumerate(sorted(set(codes[duplicated])), start=1):
            first_idx = int(normalized.index[codes.eq(code)][0])
            result.issues.append(_make_issue(
                f"ISS_DUP_{sequence:03d}", "duplicate_item_code", "medium",
                "Código de produto duplicado; revisar as linhas envolvidas.",
                first_idx, code, "item_code", code
            ))

    if "unit_cost" in normalized.columns:
        for idx, value in normalized["unit_cost"].items():
            number = _to_number(value)
            if number == 0:
                code = normalized.loc[idx, "item_code"] if "item_code" in normalized.columns else None
                result.issues.append(_make_issue(
                    f"ISS_ZERO_COST_{idx + 1:05d}", "zero_cost", "medium",
                    "Custo unitário igual a zero; confirmar bonificação ou cadastro.",
                    idx, code, "unit_cost", value
                ))

    _audit(result, "apply_mapping", "Mapeamento aplicado e auditoria de valores executada.")
    result.schema_readiness = validate_schema_readiness(result)
    return result


def resolve_issues(result: IngestionResult, decisions: list[dict] | dict) -> IngestionResult:
    if isinstance(decisions, dict):
        decisions = [{"issue_id": k, **v} for k, v in decisions.items()]
    issue_by_id = {i["issue_id"]: i for i in result.issues}
    resolved_ids = set()
    for decision in decisions or []:
        issue_id = decision.get("issue_id")
        issue = issue_by_id.get(issue_id)
        if issue is None:
            continue
        action = decision.get("action")
        reason = decision.get("reason", "Decisão do usuário")
        row_id = issue.get("row_id")
        field_name = issue.get("field")
        old_value = issue.get("value")
        code = issue.get("item_code")

        if action == "edit" and result.normalized_df is not None and row_id is not None and field_name:
            new_value = decision.get("new_value")
            if field_name in result.normalized_df.columns and row_id in result.normalized_df.index:
                result.normalized_df.at[row_id, field_name] = new_value
            issue["status"] = "corrected"
            issue["resolution"] = "edit"
            _audit(result, "resolve_issues", reason, row_id, code, field_name, old_value, new_value)
        elif action in ("keep", "accept", "accepted"):
            issue["status"] = "accepted"
            issue["resolution"] = "keep"
            _audit(result, "resolve_issues", reason, row_id, code, field_name, old_value, old_value)
        elif action in ("reject", "ignore"):
            issue["status"] = "rejected"
            issue["resolution"] = action
            _audit(result, "resolve_issues", reason, row_id, code, field_name, old_value, old_value)
        else:
            continue
        resolved_ids.add(issue_id)

    result.issues = [i for i in result.issues if i["issue_id"] not in resolved_ids]
    result.schema_readiness = validate_schema_readiness(result)
    return result


def validate_schema_readiness(result: IngestionResult) -> dict:
    df = result.normalized_df
    available = set(df.columns) if df is not None else set()
    abc_missing = sorted(REQUIRED_FOR_ABC - available)
    return {
        "abc_curve": {
            "enabled": len(abc_missing) == 0,
            "missing_fields": abc_missing,
            "reason": "Campos mínimos disponíveis." if not abc_missing else "Faltam campos obrigatórios para a Curva ABC.",
        },
        "stock_coverage": {
            "enabled": {"quantity", "annual_demand"}.issubset(available),
            "missing_fields": sorted({"quantity", "annual_demand"} - available),
        },
        "reorder_point": {
            "enabled": {"quantity", "annual_demand", "lead_time"}.issubset(available),
            "missing_fields": sorted({"quantity", "annual_demand", "lead_time"} - available),
        },
        "data_quality": {"enabled": df is not None, "missing_fields": []},
    }


def build_profile(result: IngestionResult, profile_name: str, client_id: str | None = None) -> IngestionResult:
    result.profile = {
        "profile_name": profile_name,
        "client_id": client_id,
        "version": "1.1",
        "column_mapping": dict(result.mapping),
        "header_configuration": {"header_row": result.source_header_row},
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    _audit(result, "build_profile", f"Perfil '{profile_name}' criado.")
    return result


def profile_to_json(result_or_profile: IngestionResult | dict) -> str:
    profile = result_or_profile.profile if isinstance(result_or_profile, IngestionResult) else result_or_profile
    if profile is None:
        raise ValueError("Nenhum perfil foi criado para exportação.")
    return json.dumps(profile, ensure_ascii=False, indent=2, default=str)
