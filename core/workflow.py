"""Orquestração integrada das análises do NEXO Stock Intelligence.

O fluxo é tolerante a dados parciais: cada módulo é executado apenas quando
seus campos mínimos existem. Falhas locais viram avisos e não interrompem os
outros módulos. A base de entrada nunca é modificada.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import pandas as pd

from .analytics import calculate_abc, calculate_stock_coverage, identify_dead_stock
from .diagnostics import DiagnosticResult, generate_management_diagnostics
from .reporting import build_executive_summary
from .consulting import ConsultingResult, build_consulting_plan


@dataclass
class IntegratedAnalysis:
    status: str
    row_count: int
    unique_items: int | None
    inventory_capital: float | None
    abc: Any = None
    coverage: pd.DataFrame | None = None
    dead_stock: pd.DataFrame | None = None
    diagnostics: DiagnosticResult | None = None
    consulting: ConsultingResult | None = None
    executive_summary: dict[str, Any] = field(default_factory=dict)
    modules: dict[str, dict[str, Any]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def run_integrated_analysis(
    df: pd.DataFrame,
    *,
    dead_stock_days: int = 90,
    high_coverage_days: float = 180.0,
    abc_a_limit: float = 80.0,
    abc_b_limit: float = 95.0,
    as_of: Any = None,
) -> IntegratedAnalysis:
    """Executa o pipeline gerencial sobre uma base normalizada.

    Campos opcionais não são presumidos. O resultado registra módulos
    disponíveis/indisponíveis e motivos, mantendo rastreabilidade.
    """
    if not isinstance(df, pd.DataFrame):
        raise ValueError("A entrada precisa ser uma base tabular (DataFrame).")
    if df.empty:
        raise ValueError("A base está vazia; importe registros antes de analisar.")
    if dead_stock_days < 1 or high_coverage_days <= 0:
        raise ValueError("Os parâmetros de dias devem ser positivos.")

    base = df.copy(deep=True)
    warnings: list[str] = []
    modules: dict[str, dict[str, Any]] = {}
    abc_result = coverage_result = dead_result = diagnostic_result = None
    consulting_result = None
    report_summary: dict[str, Any] = {"total_rows": len(base), "warnings": []}
    capital: float | None = None

    abc_fields = {"item_code", "quantity", "unit_cost"}
    if abc_fields.issubset(base.columns):
        try:
            abc_result = calculate_abc(base, class_a_limit=abc_a_limit, class_b_limit=abc_b_limit)
            capital = float(abc_result.summary["total_inventory_value"])
            modules["abc"] = {"enabled": True, "records": len(abc_result.items)}
            warnings.extend(abc_result.warnings)
        except Exception as exc:
            modules["abc"] = {"enabled": False, "reason": str(exc)}
            warnings.append(f"Curva ABC indisponível: {exc}")
    else:
        missing = sorted(abc_fields - set(base.columns))
        modules["abc"] = {"enabled": False, "missing_fields": missing}
        warnings.append("Curva ABC indisponível; campos ausentes: " + ", ".join(missing))

    coverage_fields = {"quantity"}
    has_demand = "average_daily_consumption" in base.columns or "annual_demand" in base.columns
    if coverage_fields.issubset(base.columns) and has_demand:
        try:
            coverage_result = calculate_stock_coverage(base)
            modules["coverage"] = {"enabled": True, "records": len(coverage_result)}
        except Exception as exc:
            modules["coverage"] = {"enabled": False, "reason": str(exc)}
            warnings.append(f"Cobertura indisponível: {exc}")
    else:
        missing = []
        if "quantity" not in base.columns:
            missing.append("quantity")
        if not has_demand:
            missing.append("average_daily_consumption ou annual_demand")
        modules["coverage"] = {"enabled": False, "missing_fields": missing}
        warnings.append("Cobertura indisponível; campos ausentes: " + ", ".join(missing))

    dead_fields = {"quantity", "unit_cost", "movement_date"}
    if dead_fields.issubset(base.columns):
        try:
            dead_result = identify_dead_stock(base, days=dead_stock_days, as_of=as_of)
            modules["dead_stock"] = {"enabled": True, "records": len(dead_result),
                                     "flagged_items": int(dead_result["dead_stock_flag"].sum()),
                                     "dead_stock_value": float(dead_result["dead_stock_value"].sum())}
        except Exception as exc:
            modules["dead_stock"] = {"enabled": False, "reason": str(exc)}
            warnings.append(f"Estoque sem movimentação indisponível: {exc}")
    else:
        missing = sorted(dead_fields - set(base.columns))
        modules["dead_stock"] = {"enabled": False, "missing_fields": missing}
        warnings.append("Estoque sem movimentação indisponível; campos ausentes: " + ", ".join(missing))

    try:
        diagnostic_result = generate_management_diagnostics(
            base, as_of=as_of, dead_stock_days=dead_stock_days,
            high_coverage_days=high_coverage_days,
            abc_a_limit=abc_a_limit, abc_b_limit=abc_b_limit,
        )
        modules["diagnostics"] = {"enabled": True, **diagnostic_result.summary}
        warnings.extend(diagnostic_result.warnings)
    except Exception as exc:
        modules["diagnostics"] = {"enabled": False, "reason": str(exc)}
        warnings.append(f"Diagnóstico gerencial indisponível: {exc}")

    try:
        report_summary = build_executive_summary(
            base, diagnostic_result, abc_a_limit=abc_a_limit, abc_b_limit=abc_b_limit
        )
        modules["reporting"] = {"enabled": True}
    except Exception as exc:
        modules["reporting"] = {"enabled": False, "reason": type(exc).__name__}
        report_summary = {"total_rows": len(base), "warnings": [
            f"Resumo executivo indisponível ({type(exc).__name__})."
        ]}
        warnings.append(f"Resumo executivo indisponível ({type(exc).__name__}).")

    try:
        consulting_result = build_consulting_plan(diagnostic_result)
        modules["consulting"] = {
            "enabled": diagnostic_result is not None,
            "opportunities": consulting_result.summary.get("opportunities", 0),
        }
    except Exception as exc:
        modules["consulting"] = {"enabled": False, "reason": type(exc).__name__}
        warnings.append(f"Plano consultivo indisponível ({type(exc).__name__}).")

    # Mantém o capital e os limites do pipeline como fonte única.
    if capital is not None:
        report_summary["inventory_capital"] = capital

    unique_items = int(base["item_code"].dropna().astype(str).nunique()) if "item_code" in base else None
    if not warnings:
        warnings.append("Análises executadas sem avisos de disponibilidade.")
    core_modules = ("abc", "coverage", "dead_stock")
    core_available = sum(bool(modules.get(name, {}).get("enabled")) for name in core_modules)
    status = "success" if core_available == len(core_modules) and modules.get("diagnostics", {}).get("enabled") else "partial"
    return IntegratedAnalysis(
        status=status, row_count=len(base), unique_items=unique_items,
        inventory_capital=capital, abc=abc_result, coverage=coverage_result,
        dead_stock=dead_result, diagnostics=diagnostic_result,
        consulting=consulting_result,
        executive_summary=report_summary, modules=modules, warnings=warnings,
    )
