"""Motor de diagnóstico gerencial baseado em regras explícitas e auditáveis."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import pandas as pd

from .analytics import calculate_abc, calculate_stock_coverage, identify_dead_stock, calculate_replenishment
from .ingestion import _to_number


@dataclass
class DiagnosticResult:
    findings: pd.DataFrame
    summary: dict[str, Any]
    recommendations: list[str]
    parameters: dict[str, Any]
    warnings: list[str]


def _num(series: pd.Series) -> pd.Series:
    return series.map(_to_number).astype("float64")


def generate_management_diagnostics(
    df: pd.DataFrame,
    *,
    as_of: Any = None,
    dead_stock_days: int = 90,
    high_coverage_days: float = 180.0,
    low_coverage_buffer_days: float = 0.0,
    abc_a_limit: float = 80.0,
    abc_b_limit: float = 95.0,
) -> DiagnosticResult:
    """Gera alertas acionáveis sem alterar a base recebida.

    Regras são condicionais à disponibilidade dos campos. A ausência de dados
    gera avisos de cobertura analítica, nunca conclusões presumidas.
    """
    if df is None or not isinstance(df, pd.DataFrame):
        raise ValueError("Informe uma base tabular válida.")
    if dead_stock_days < 1 or high_coverage_days <= 0 or low_coverage_buffer_days < 0:
        raise ValueError("Parâmetros de dias devem ser positivos (buffer pode ser zero).")

    base = df.copy(deep=True)
    code_col = "item_code" if "item_code" in base.columns else None
    if code_col:
        codes = base[code_col].fillna("").astype(str).str.strip()
    else:
        codes = pd.Series([f"LINHA-{i+1}" for i in range(len(base))], index=base.index)

    rows: list[dict[str, Any]] = []
    def add(rule: str, severity: str, title: str, message: str, action: str,
            index: Any = None, value: Any = None, unit: str = "", evidence: str = "", item_code: str | None = None) -> None:
        item = item_code if item_code is not None else (str(codes.loc[index]) if index is not None else "PORTFOLIO")
        rows.append({"diagnostic_id": f"{rule}:{item}:{len(rows)+1}", "item_code": item,
                     "severity": severity, "rule": rule, "title": title,
                     "finding": message, "recommended_action": action,
                     "measured_value": value, "unit": unit, "evidence": evidence})

    warnings: list[str] = []
    recs: list[str] = []
    # Base validation: duplicate codes, negative balances, and zero costs.
    if code_col:
        duplicate_mask = codes.ne("") & codes.duplicated(keep=False)
        duplicate_codes = sorted(codes[duplicate_mask].unique().tolist())
        for sku in duplicate_codes:
            add("CAD_DUPLICATE_CODE", "medium", "Código de item duplicado",
                f"O código {sku} aparece em mais de uma linha; os saldos podem estar fragmentados.",
                "Validar se são lotes/localizações legítimos ou duplicidade cadastral antes de consolidar.",
                value=int((codes == sku).sum()), unit="linhas", evidence="Contagem de linhas por código", item_code=sku)

    if "quantity" in base.columns:
        qty = _num(base["quantity"])
        for idx in base.index[qty.lt(0)]:
            add("STOCK_NEGATIVE", "high", "Saldo negativo",
                "O saldo negativo pode indicar divergência de movimentação, corte de inventário ou regra de sistema.",
                "Conferir movimentos, unidade de medida, inventário físico e integrações antes de qualquer ajuste.",
                index=idx, value=float(qty.loc[idx]), unit="unidades", evidence="quantity < 0")
        if "unit_cost" in base.columns:
            cost = _num(base["unit_cost"])
            for idx in base.index[qty.gt(0) & cost.eq(0)]:
                add("COST_ZERO", "medium", "Estoque com custo unitário zero",
                    "Há quantidade disponível sem valor financeiro atribuído.",
                    "Validar bonificação, consignação, cadastro de custo ou política de valorização.",
                    index=idx, value=float(qty.loc[idx]), unit="unidades", evidence="quantity > 0 e unit_cost = 0")

    # Dead stock diagnostic; use the date in the supplied file, not inferred movements.
    if all(c in base.columns for c in ("quantity", "unit_cost", "movement_date")):
        dead = identify_dead_stock(base, days=dead_stock_days, as_of=as_of)
        for idx in dead.index[dead["dead_stock_flag"] & dead["dead_stock_value"].fillna(0).gt(0)]:
            add("DEAD_STOCK_VALUE", "high" if float(dead.loc[idx, "dead_stock_value"]) >= 10000 else "medium",
                "Capital em item sem movimentação",
                f"Item sem movimentação há pelo menos {dead_stock_days} dias, com valor financeiro associado.",
                "Investigar demanda futura, sazonalidade, obsolescência, substituição e possibilidade de transferência/devolução.",
                index=idx, value=float(dead.loc[idx, "dead_stock_value"]), unit="R$",
                evidence=f"Última movimentação: {dead.loc[idx, 'movement_date']}; corte: {dead_stock_days} dias")
    else:
        warnings.append("Estoque sem movimentação não avaliado: exige quantity, unit_cost e movement_date.")

    # Coverage and lead-time risk.
    demand_col = "average_daily_consumption" if "average_daily_consumption" in base.columns else None
    if demand_col is None and "annual_demand" in base.columns:
        demand_col = "annual_demand"
    if "quantity" in base.columns and demand_col:
        try:
            coverage = calculate_stock_coverage(base)
            daily = coverage["average_daily_consumption_calculated"]
            days = coverage["coverage_days"]
            for idx in base.index[days.notna() & daily.gt(0)]:
                lead = _num(base["lead_time"]).loc[idx] if "lead_time" in base.columns else float("nan")
                if pd.notna(lead) and float(days.loc[idx]) < float(lead) + low_coverage_buffer_days:
                    add("LOW_COVERAGE_VS_LEAD", "high", "Cobertura inferior ao prazo de reposição",
                        "A cobertura atual é menor que o prazo de reposição acrescido do buffer configurado.",
                        "Priorizar validação de pedido, fornecedor, estoque em trânsito e alternativas de atendimento.",
                        index=idx, value=float(days.loc[idx]), unit="dias",
                        evidence=f"Cobertura {float(days.loc[idx]):.1f} d; lead time {float(lead):.1f} d")
                elif float(days.loc[idx]) > high_coverage_days:
                    add("HIGH_COVERAGE", "medium", "Cobertura elevada",
                        f"A cobertura supera o parâmetro de atenção de {high_coverage_days:.0f} dias.",
                        "Revisar política de compra, lote mínimo, frequência de pedidos e previsão de demanda; não reduzir sem avaliar criticidade.",
                        index=idx, value=float(days.loc[idx]), unit="dias", evidence=f"Limite parametrizado: {high_coverage_days} dias")
        except ValueError as exc:
            warnings.append(f"Cobertura não avaliada: {exc}")
    else:
        warnings.append("Cobertura e risco por lead time não avaliados: exigem quantity e consumo diário ou demanda anual.")

    # ABC: portfolio concentration and critical items.
    if all(c in base.columns for c in ("item_code", "quantity", "unit_cost")):
        try:
            abc = calculate_abc(base, class_a_limit=abc_a_limit, class_b_limit=abc_b_limit)
            a_share = abc.summary["classes"]["A"]["share_percent"]
            a_count = abc.summary["classes"]["A"]["item_count"]
            if a_count:
                add("ABC_CLASS_A", "info", "Itens de maior impacto financeiro (classe A)",
                    f"{a_count} item(ns) concentram {a_share:.1f}% do valor válido do estoque.",
                    "Aplicar acompanhamento mais frequente, revisão de parâmetros e governança de compras nos itens A.",
                    value=a_share, unit="% do capital", evidence=f"ABC: A até {abc_a_limit}%, B até {abc_b_limit}%")
        except ValueError as exc:
            warnings.append(f"Curva ABC não avaliada: {exc}")
    else:
        warnings.append("Curva ABC não avaliada: exige item_code, quantity e unit_cost.")

    # Summary and ranked recommendations.
    findings = pd.DataFrame(rows, columns=["diagnostic_id", "item_code", "severity", "rule", "title", "finding", "recommended_action", "measured_value", "unit", "evidence"])
    severity_order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    if not findings.empty:
        findings["_rank"] = findings["severity"].map(severity_order)
        findings = findings.sort_values(["_rank", "rule", "item_code"]).drop(columns="_rank").reset_index(drop=True)
        recs = list(dict.fromkeys(findings["recommended_action"].tolist()))
    summary = {
        "total_findings": int(len(findings)),
        "high": int((findings["severity"] == "high").sum()) if not findings.empty else 0,
        "medium": int((findings["severity"] == "medium").sum()) if not findings.empty else 0,
        "low": int((findings["severity"] == "low").sum()) if not findings.empty else 0,
        "info": int((findings["severity"] == "info").sum()) if not findings.empty else 0,
        "items_affected": int(findings.loc[findings["item_code"] != "PORTFOLIO", "item_code"].nunique()) if not findings.empty else 0,
    }
    return DiagnosticResult(findings, summary, recs, {
        "dead_stock_days": int(dead_stock_days), "high_coverage_days": float(high_coverage_days),
        "low_coverage_buffer_days": float(low_coverage_buffer_days),
        "abc_a_limit": float(abc_a_limit), "abc_b_limit": float(abc_b_limit)}, warnings)
