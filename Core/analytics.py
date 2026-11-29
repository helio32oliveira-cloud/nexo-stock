"""Indicadores analíticos do NEXO Stock Intelligence.

Marco 1B.1: valorização financeira do estoque e Curva ABC.
As funções não alteram o DataFrame recebido; retornam novas estruturas.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import math

import pandas as pd

from .ingestion import _to_number


@dataclass
class ABCResult:
    items: pd.DataFrame
    summary: dict[str, Any]
    parameters: dict[str, float]
    warnings: list[str]


def _numeric_series(series: pd.Series) -> pd.Series:
    return series.map(_to_number).astype("float64")


def calculate_inventory_value(
    df: pd.DataFrame,
    quantity_col: str = "quantity",
    unit_cost_col: str = "unit_cost",
) -> pd.DataFrame:
    """Acrescenta quantity_numeric, unit_cost_numeric e inventory_value.

    Quantidades negativas e custos negativos são preservados como dados, mas
    não são tratados como capital positivo: inventory_value fica nulo para
    essas linhas, exigindo análise cadastral/operacional.
    """
    missing = [c for c in (quantity_col, unit_cost_col) if c not in df.columns]
    if missing:
        raise ValueError(f"Campos necessários ausentes: {', '.join(missing)}")
    out = df.copy(deep=True)
    out["quantity_numeric"] = _numeric_series(out[quantity_col])
    out["unit_cost_numeric"] = _numeric_series(out[unit_cost_col])
    valid = out["quantity_numeric"].notna() & out["unit_cost_numeric"].notna()
    valid &= out["quantity_numeric"].ge(0) & out["unit_cost_numeric"].ge(0)
    out["inventory_value"] = pd.NA
    out.loc[valid, "inventory_value"] = (
        out.loc[valid, "quantity_numeric"] * out.loc[valid, "unit_cost_numeric"]
    )
    out["inventory_value"] = pd.to_numeric(out["inventory_value"], errors="coerce")
    return out


def calculate_abc(
    df: pd.DataFrame,
    class_a_limit: float = 80.0,
    class_b_limit: float = 95.0,
    item_code_col: str = "item_code",
    description_col: str = "description",
    quantity_col: str = "quantity",
    unit_cost_col: str = "unit_cost",
) -> ABCResult:
    """Calcula ABC por valor financeiro (quantidade x custo unitário).

    Limites são percentuais acumulados. Cada SKU é agregado antes da
    classificação; a classe é atribuída pelo percentual acumulado ao final
    do item, prática conservadora que evita fragmentar um SKU entre classes.
    Linhas com saldo ou custo negativo/inválido são excluídas e contabilizadas.
    """
    if not (0 < class_a_limit < class_b_limit <= 100):
        raise ValueError("Os limites devem obedecer: 0 < classe A < classe B <= 100.")
    required = [item_code_col, quantity_col, unit_cost_col]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Campos necessários ausentes: {', '.join(missing)}")

    valued = calculate_inventory_value(df, quantity_col, unit_cost_col)
    valid_mask = valued["inventory_value"].notna()
    excluded_count = int((~valid_mask).sum())
    valid = valued.loc[valid_mask].copy()
    valid[item_code_col] = valid[item_code_col].fillna("").astype(str).str.strip()
    valid = valid[valid[item_code_col].ne("")].copy()
    blank_code_count = int(valid_mask.sum() - len(valid))

    group_cols = [item_code_col]
    aggregations: dict[str, Any] = {
        "quantity_numeric": "sum",
        "inventory_value": "sum",
        "unit_cost_numeric": "mean",
    }
    if description_col in valid.columns:
        aggregations[description_col] = lambda s: " | ".join(
            dict.fromkeys(str(v).strip() for v in s.dropna() if str(v).strip())
        )
    items = valid.groupby(group_cols, as_index=False).agg(aggregations)
    items = items.rename(columns={
        item_code_col: "item_code",
        "quantity_numeric": "quantity",
        "unit_cost_numeric": "average_unit_cost",
        "inventory_value": "inventory_value",
    })
    if description_col in items.columns and description_col != "description":
        items = items.rename(columns={description_col: "description"})

    items = items.sort_values(["inventory_value", "item_code"], ascending=[False, True]).reset_index(drop=True)
    total_value = float(items["inventory_value"].sum()) if not items.empty else 0.0
    if total_value > 0:
        items["share_percent"] = items["inventory_value"] / total_value * 100.0
        items["cumulative_percent"] = items["share_percent"].cumsum()
        previous_cumulative = items["cumulative_percent"].shift(fill_value=0)
        items["abc_class"] = previous_cumulative.apply(
            lambda p: "A" if p < class_a_limit else ("B" if p < class_b_limit else "C")
        )
    else:
        items["share_percent"] = 0.0
        items["cumulative_percent"] = 0.0
        items["abc_class"] = "C"

    class_summary = {}
    for label in ("A", "B", "C"):
        subset = items[items["abc_class"] == label]
        class_summary[label] = {
            "item_count": int(len(subset)),
            "inventory_value": float(subset["inventory_value"].sum()),
            "share_percent": float(subset["inventory_value"].sum() / total_value * 100.0) if total_value else 0.0,
        }

    warnings = []
    if excluded_count:
        warnings.append(f"{excluded_count} linha(s) excluída(s) da valorização por quantidade/custo ausente ou negativo.")
    if blank_code_count:
        warnings.append(f"{blank_code_count} linha(s) sem código de item não entraram na Curva ABC.")
    if total_value == 0:
        warnings.append("O valor total válido é zero; todos os itens foram classificados como C.")
    if df[item_code_col].astype(str).duplicated(keep=False).any():
        warnings.append("Há códigos repetidos; os valores foram consolidados por código antes da classificação.")

    summary = {
        "total_inventory_value": total_value,
        "item_count": int(len(items)),
        "source_row_count": int(len(df)),
        "included_row_count": int(valid_mask.sum() - blank_code_count),
        "excluded_row_count": excluded_count + blank_code_count,
        "classes": class_summary,
    }
    return ABCResult(
        items=items,
        summary=summary,
        parameters={"class_a_limit_percent": float(class_a_limit), "class_b_limit_percent": float(class_b_limit)},
        warnings=warnings,
    )

@dataclass
class XYZResult:
    items: pd.DataFrame
    summary: dict[str, Any]
    parameters: dict[str, float]
    warnings: list[str]


def calculate_xyz(history: pd.DataFrame, item_code_col: str = "item_code", consumption_col: str = "consumption", period_col: str = "period", x_cv_max: float = 0.50, y_cv_max: float = 1.00) -> XYZResult:
    """Classifica demanda por CV (desvio-padrão/média); requer histórico por período."""
    if not (0 < x_cv_max < y_cv_max):
        raise ValueError("Os limites devem obedecer: 0 < X < Y.")
    missing = [c for c in (item_code_col, consumption_col, period_col) if c not in history.columns]
    if missing:
        raise ValueError(f"Campos necessários ausentes: {', '.join(missing)}")
    data = history[[item_code_col, consumption_col, period_col]].copy()
    data[item_code_col] = data[item_code_col].fillna("").astype(str).str.strip()
    data[consumption_col] = _numeric_series(data[consumption_col])
    data[period_col] = pd.to_datetime(data[period_col], errors="coerce")
    invalid = data[item_code_col].eq("") | data[consumption_col].isna() | data[period_col].isna() | data[consumption_col].lt(0)
    excluded = int(invalid.sum())
    data = data.loc[~invalid]
    grouped = data.groupby(item_code_col)[consumption_col].agg(mean_consumption="mean", std_consumption="std", periods="count").reset_index()
    grouped["cv"] = grouped.apply(lambda r: r.std_consumption / r.mean_consumption if r.mean_consumption > 0 and pd.notna(r.std_consumption) else float("inf"), axis=1)
    def classify(row):
        if row.mean_consumption <= 0 or row.periods < 2: return "Z"
        if row.cv <= x_cv_max: return "X"
        if row.cv <= y_cv_max: return "Y"
        return "Z"
    grouped["xyz_class"] = grouped.apply(classify, axis=1)
    grouped = grouped.rename(columns={item_code_col: "item_code"}).sort_values(["xyz_class", "item_code"]).reset_index(drop=True)
    summary = {k: int((grouped.xyz_class == k).sum()) for k in ("X", "Y", "Z")}
    warnings = ([f"{excluded} registro(s) inválido(s) foram excluídos da análise XYZ."] if excluded else [])
    if not grouped.empty and (grouped.periods < 2).any(): warnings.append("Itens com menos de dois períodos foram classificados como Z por insuficiência de histórico.")
    if data.empty: warnings.append("Não há histórico válido para calcular a Curva XYZ.")
    return XYZResult(grouped, {"item_count": len(grouped), "classes": summary, "excluded_rows": excluded}, {"x_cv_max": x_cv_max, "y_cv_max": y_cv_max}, warnings)


def calculate_stock_coverage(df: pd.DataFrame, quantity_col: str = "quantity", annual_demand_col: str = "annual_demand", daily_consumption_col: str = "average_daily_consumption") -> pd.DataFrame:
    """Calcula cobertura em dias; prioriza consumo médio diário, senão demanda anual/365."""
    if quantity_col not in df.columns: raise ValueError(f"Campo necessário ausente: {quantity_col}")
    out = df.copy(deep=True)
    qty = _numeric_series(out[quantity_col])
    daily = pd.Series(float("nan"), index=out.index, dtype="float64")
    source = pd.Series("sem_demanda_valida", index=out.index, dtype="object")
    if daily_consumption_col in out.columns:
        informed_daily = _numeric_series(out[daily_consumption_col])
        valid_daily = informed_daily.notna() & informed_daily.ge(0)
        daily.loc[valid_daily] = informed_daily.loc[valid_daily]
        source.loc[valid_daily] = "consumo_dia_informado"
    if annual_demand_col in out.columns:
        annual_daily = _numeric_series(out[annual_demand_col]) / 365.0
        fallback = daily.isna() & annual_daily.notna() & annual_daily.ge(0)
        daily.loc[fallback] = annual_daily.loc[fallback]
        source.loc[fallback] = "demanda_anual_dividida_por_365"
    if daily.isna().all():
        raise ValueError("Informe consumo médio diário válido ou demanda anual válida para calcular cobertura.")
    valid = qty.notna() & daily.notna() & qty.ge(0) & daily.ge(0)
    positive = valid & daily.gt(0)
    coverage = pd.Series(pd.NA, index=out.index, dtype="Float64")
    coverage.loc[positive] = qty.loc[positive] / daily.loc[positive]
    out["average_daily_consumption_calculated"] = daily
    out["coverage_days"] = coverage
    out["coverage_status"] = "dados_insuficientes"
    out.loc[valid & daily.eq(0), "coverage_status"] = "sem_demanda_informada"
    out.loc[positive & qty.eq(0), "coverage_status"] = "ruptura_saldo_zero"
    out.loc[positive & qty.gt(0), "coverage_status"] = "cobertura_calculada"
    out["coverage_method"] = source
    return out


def identify_dead_stock(df: pd.DataFrame, days: int = 90, as_of: Any = None, item_code_col: str = "item_code", quantity_col: str = "quantity", unit_cost_col: str = "unit_cost", last_movement_col: str = "movement_date") -> pd.DataFrame:
    """Sinaliza saldo positivo sem movimentação há N dias, usando última data informada."""
    if days < 1: raise ValueError("O período deve ser de pelo menos 1 dia.")
    required = [item_code_col, quantity_col, unit_cost_col, last_movement_col]
    missing = [c for c in required if c not in df.columns]
    if missing: raise ValueError(f"Campos necessários ausentes: {', '.join(missing)}")
    ref = pd.Timestamp(as_of).normalize() if as_of is not None else pd.Timestamp.now().normalize()
    out = calculate_inventory_value(df, quantity_col, unit_cost_col)
    out["last_movement_date"] = pd.to_datetime(out[last_movement_col], errors="coerce", format="mixed", dayfirst=True).dt.normalize()
    out["days_without_movement"] = (ref - out["last_movement_date"]).dt.days
    out["dead_stock_flag"] = out["days_without_movement"].ge(days) & out["quantity_numeric"].gt(0) & out["inventory_value"].notna()
    out["dead_stock_value"] = out["inventory_value"].where(out["dead_stock_flag"], 0.0)
    out["dead_stock_period_days"] = int(days)
    return out


@dataclass
class EOQResult:
    items: pd.DataFrame
    summary: dict[str, Any]
    warnings: list[str]


def calculate_eoq(
    df: pd.DataFrame,
    annual_demand_col: str = "annual_demand",
    order_cost_col: str = "ordering_cost",
    holding_cost_col: str = "annual_holding_cost_per_unit",
    unit_cost_col: str = "unit_cost",
    holding_rate: float | None = None,
) -> EOQResult:
    """Calcula LEC/EOQ: raiz(2*demanda_anual*custo_pedido/custo_anual_posse_por_unidade).

    O custo de posse pode vir diretamente em annual_holding_cost_per_unit ou ser
    estimado como unit_cost * holding_rate. Não presume uma taxa padrão.
    """
    if annual_demand_col not in df or order_cost_col not in df:
        raise ValueError(f"Campos necessários ausentes: {annual_demand_col}, {order_cost_col}.")
    if holding_cost_col not in df and (unit_cost_col not in df or holding_rate is None):
        raise ValueError("Informe custo anual de manutenção por unidade ou custo unitário e taxa anual de manutenção.")
    if holding_rate is not None and not (0 < holding_rate <= 5):
        raise ValueError("A taxa anual de manutenção deve ser maior que 0 e até 5 (500%).")
    out = df.copy(deep=True)
    demand = _numeric_series(out[annual_demand_col])
    ordering = _numeric_series(out[order_cost_col])
    if holding_cost_col in out.columns:
        holding = _numeric_series(out[holding_cost_col])
        holding_source = "custo_anual_posse_informado"
    else:
        unit_cost = _numeric_series(out[unit_cost_col])
        holding = unit_cost * float(holding_rate)
        holding_source = "custo_unitario_x_taxa_anual"
    valid = demand.gt(0) & ordering.gt(0) & holding.gt(0)
    eoq = pd.Series(pd.NA, index=out.index, dtype="Float64")
    eoq.loc[valid] = ((2 * demand.loc[valid] * ordering.loc[valid]) / holding.loc[valid]).pow(0.5)
    out["eoq_quantity"] = eoq
    out["eoq_rounded_quantity"] = eoq.map(lambda x: math.ceil(x) if pd.notna(x) else pd.NA).astype("Int64")
    frequency = pd.Series(pd.NA, index=out.index, dtype="Float64")
    frequency.loc[valid] = demand.loc[valid] / eoq.loc[valid]
    out["eoq_order_frequency_per_year"] = frequency
    out["eoq_days_between_orders"] = 365 / frequency
    annual_cost = pd.Series(pd.NA, index=out.index, dtype="Float64")
    annual_cost.loc[valid] = ((demand.loc[valid] / eoq.loc[valid]) * ordering.loc[valid]) + ((eoq.loc[valid] / 2) * holding.loc[valid])
    out["eoq_relevant_annual_cost"] = annual_cost
    out["eoq_status"] = "dados_insuficientes_ou_custos_invalidos"
    out.loc[valid, "eoq_status"] = "calculado"
    warnings = []
    if (~valid).any(): warnings.append(f"{int((~valid).sum())} linha(s) sem demanda/custos positivos válidos não receberam LEC.")
    warnings.append("O LEC é uma estimativa teórica: pressupõe demanda e custos relativamente estáveis; não substitui MOQ, múltiplos de embalagem, capacidade, validade ou restrições do fornecedor.")
    return EOQResult(out, {"calculated_items": int(valid.sum()), "not_calculated_items": int((~valid).sum()), "holding_cost_source": holding_source}, warnings)


@dataclass
class ReplenishmentResult:
    items: pd.DataFrame
    summary: dict[str, Any]
    warnings: list[str]


def calculate_replenishment(
    df: pd.DataFrame,
    daily_consumption_col: str = "average_daily_consumption",
    lead_time_col: str = "lead_time",
    quantity_col: str = "quantity",
    safety_stock_col: str = "safety_stock",
    open_orders_col: str = "open_orders",
    service_level: float = 0.95,
    demand_history: pd.DataFrame | None = None,
    item_code_col: str = "item_code",
    annual_demand_col: str = "annual_demand",
    daily_std_col: str = "daily_consumption_std",
) -> ReplenishmentResult:
    """Calcula SS estatístico, ponto de pedido e posição de estoque.

    SS = Z * sigma_d * raiz(LT), assumindo lead time constante e períodos
    diários comparáveis. Sem desvio-padrão válido, não inventa SS nem PP.
    Pedidos em aberto entram na posição de estoque, não no saldo físico.
    """
    from statistics import NormalDist
    if not (0 < service_level < 1):
        raise ValueError("O nível de serviço deve ser maior que 0 e menor que 1 (ex.: 0,95).")
    required = [lead_time_col, quantity_col]
    missing = [c for c in required if c not in df.columns]
    if missing: raise ValueError("Campos necessários ausentes: " + ", ".join(missing))
    out = df.copy(deep=True)
    lead = _numeric_series(out[lead_time_col])
    qty = _numeric_series(out[quantity_col])
    if daily_consumption_col in out.columns:
        daily = _numeric_series(out[daily_consumption_col])
    elif annual_demand_col in out.columns:
        daily = _numeric_series(out[annual_demand_col]) / 365.0
    else:
        daily = pd.Series(float("nan"), index=out.index)
    if daily_std_col in out.columns:
        daily_std = _numeric_series(out[daily_std_col])
    else:
        daily_std = pd.Series(float("nan"), index=out.index)

    history_warning = None
    if demand_history is not None:
        h_required = [item_code_col, "consumption"]
        if any(c not in demand_history.columns for c in h_required):
            raise ValueError("Histórico de demanda precisa conter item_code e consumption.")
        hist = demand_history[[item_code_col, "consumption"]].copy()
        hist[item_code_col] = hist[item_code_col].fillna("").astype(str).str.strip()
        hist["consumption"] = _numeric_series(hist["consumption"])
        hist = hist[hist[item_code_col].ne("") & hist["consumption"].notna() & hist["consumption"].ge(0)]
        stats = hist.groupby(item_code_col)["consumption"].agg(hist_mean="mean", hist_std="std")
        codes = out[item_code_col].fillna("").astype(str).str.strip() if item_code_col in out.columns else pd.Series("", index=out.index)
        hist_mean = codes.map(stats["hist_mean"])
        hist_std = codes.map(stats["hist_std"])
        daily = hist_mean.where(hist_mean.notna(), daily)
        daily_std = hist_std.where(hist_std.notna(), daily_std)
        if hist.empty: history_warning = "O histórico enviado não contém observações válidas."

    z = NormalDist().inv_cdf(service_level)
    valid_base = lead.notna() & qty.notna() & daily.notna() & lead.ge(0) & qty.ge(0) & daily.ge(0)
    valid_variability = daily_std.notna() & daily_std.ge(0)
    ss = pd.Series(pd.NA, index=out.index, dtype="Float64")
    can_calc = valid_base & valid_variability
    ss.loc[can_calc] = z * daily_std.loc[can_calc] * lead.loc[can_calc].pow(0.5)
    if safety_stock_col in out.columns:
        supplied = _numeric_series(out[safety_stock_col])
        use_supplied = supplied.notna() & supplied.ge(0)
        ss.loc[use_supplied] = supplied.loc[use_supplied]
    pp = pd.Series(pd.NA, index=out.index, dtype="Float64")
    pp.loc[valid_base & ss.notna()] = (daily.loc[valid_base & ss.notna()] * lead.loc[valid_base & ss.notna()]) + ss.loc[valid_base & ss.notna()]
    orders = _numeric_series(out[open_orders_col]).fillna(0) if open_orders_col in out.columns else pd.Series(0.0, index=out.index)
    inventory_position = qty + orders
    status = pd.Series("dados_insuficientes", index=out.index, dtype="object")
    status.loc[valid_base & pp.isna()] = "dados_insuficientes"
    status.loc[valid_base & pp.notna() & inventory_position.le(pp)] = "repor_agora"
    status.loc[valid_base & pp.notna() & inventory_position.gt(pp)] = "nivel_adequado"
    out["daily_demand_used"] = daily
    out["daily_demand_std_used"] = daily_std
    out["safety_stock_calculated"] = ss
    out["reorder_point"] = pp
    out["inventory_position"] = inventory_position
    out["replenishment_status"] = status
    out["service_level"] = float(service_level)
    out["service_level_z"] = float(z)
    warnings = []
    insufficient = int((valid_base & pp.isna()).sum())
    if insufficient: warnings.append(f"{insufficient} item(ns) sem variabilidade de consumo suficiente; estoque de segurança e ponto de pedido não foram inventados.")
    if not valid_base.all(): warnings.append(f"{int((~valid_base).sum())} linha(s) com saldo, demanda ou lead time inválidos/ausentes.")
    if history_warning: warnings.append(history_warning)
    warnings.append("Fórmula estatística assume lead time constante e observações de consumo em períodos equivalentes; valide sazonalidade, dias sem registro e unidades antes de usar a recomendação.")
    return ReplenishmentResult(out, {"items": int(len(out)), "ready_items": int(pp.notna().sum()), "replenish_now": int((status == "repor_agora").sum()), "service_level": float(service_level)}, warnings)


def calculate_statistical_safety_stock(
    history: pd.DataFrame,
    service_level_z: float = 1.645,
    item_code_col: str = "item_code",
    consumption_col: str = "consumption",
    lead_time_days: float = 1.0,
) -> pd.DataFrame:
    """Estoque de segurança = Z * desvio-padrão do consumo diário * raiz(LT).

    Hipótese: lead time constante e observações em intervalos diários equivalentes.
    Exige ao menos dois registros válidos por SKU; não infere dias ausentes como zero.
    """
    if not (0 < service_level_z <= 4): raise ValueError("Fator Z deve estar entre 0 e 4.")
    if lead_time_days <= 0: raise ValueError("Prazo de reposição deve ser maior que zero.")
    missing = [c for c in (item_code_col, consumption_col) if c not in history.columns]
    if missing: raise ValueError("Campos necessários ausentes: " + ", ".join(missing))
    data = history[[item_code_col, consumption_col]].copy()
    data[item_code_col] = data[item_code_col].fillna("").astype(str).str.strip()
    data[consumption_col] = _numeric_series(data[consumption_col])
    data = data[data[item_code_col].ne("") & data[consumption_col].notna() & data[consumption_col].ge(0)]
    stats = data.groupby(item_code_col)[consumption_col].agg(mean_daily_consumption="mean", daily_consumption_std="std", observations="count").reset_index()
    stats["safety_stock"] = service_level_z * stats["daily_consumption_std"] * math.sqrt(lead_time_days)
    stats.loc[stats["observations"] < 2, "safety_stock"] = pd.NA
    stats["safety_stock"] = stats["safety_stock"].astype("Float64")
    stats["safety_stock_status"] = stats["safety_stock"].notna().map({True: "calculado", False: "historico_insuficiente"})
    stats["service_level_z"] = float(service_level_z)
    stats["lead_time_days_assumed"] = float(lead_time_days)
    return stats.rename(columns={item_code_col: "item_code"})

@dataclass
class OptimizationResult:
    items: pd.DataFrame
    summary: dict[str, Any]
    parameters: dict[str, float]
    warnings: list[str]


def simulate_inventory_optimization(
    df: pd.DataFrame,
    target_coverage_days: float = 45.0,
    item_code_col: str = "item_code",
    quantity_col: str = "quantity",
    unit_cost_col: str = "unit_cost",
    lead_time_col: str = "lead_time",
    daily_consumption_col: str = "average_daily_consumption",
    annual_demand_col: str = "annual_demand",
    safety_stock_col: str = "safety_stock",
    open_orders_col: str = "open_orders",
) -> OptimizationResult:
    """Simula redução prudente de estoque físico por alvo de cobertura.

    Estoque mínimo protegido = demanda diária * lead time + estoque de segurança.
    Estoque-alvo = máximo entre o mínimo protegido e demanda diária * cobertura-alvo.
    Pedidos em aberto compõem a posição projetada, mas não o capital físico atual.
    Não é uma ordem automática de corte: cada recomendação exige validação operacional.
    """
    if not math.isfinite(float(target_coverage_days)) or target_coverage_days < 0:
        raise ValueError("A cobertura-alvo deve ser um número maior ou igual a zero.")
    required = [quantity_col, unit_cost_col, lead_time_col]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError("Campos necessários ausentes: " + ", ".join(missing))
    if daily_consumption_col not in df.columns and annual_demand_col not in df.columns:
        raise ValueError("Informe consumo médio diário ou demanda anual.")

    out = df.copy(deep=True)
    qty = _numeric_series(out[quantity_col])
    cost = _numeric_series(out[unit_cost_col])
    lead = _numeric_series(out[lead_time_col])
    daily = (_numeric_series(out[daily_consumption_col]) if daily_consumption_col in out.columns
             else _numeric_series(out[annual_demand_col]) / 365.0)
    ss = (_numeric_series(out[safety_stock_col]) if safety_stock_col in out.columns
          else pd.Series(0.0, index=out.index))
    ss = ss.fillna(0.0)
    orders = (_numeric_series(out[open_orders_col]) if open_orders_col in out.columns
              else pd.Series(0.0, index=out.index)).fillna(0.0)

    valid = (qty.notna() & cost.notna() & lead.notna() & daily.notna()
             & qty.ge(0) & cost.ge(0) & lead.ge(0) & daily.ge(0)
             & ss.ge(0) & orders.ge(0))
    min_protected = daily * lead + ss
    target = pd.concat([min_protected, daily * float(target_coverage_days)], axis=1).max(axis=1)
    position = qty + orders
    # Se a posição já está no ponto de pedido ou abaixo, não propor corte.
    safe_to_reduce = valid & position.gt(min_protected) & qty.gt(target)
    reduction = pd.Series(0.0, index=out.index)
    reduction.loc[safe_to_reduce] = (qty.loc[safe_to_reduce] - target.loc[safe_to_reduce]).clip(lower=0)
    recommended = qty - reduction
    current_value = qty * cost
    release = reduction * cost
    projected_position = position - reduction

    status = pd.Series("not_evaluated", index=out.index, dtype="object")
    status.loc[valid & position.le(min_protected)] = "protected_no_reduction"
    status.loc[valid & position.gt(min_protected) & reduction.gt(0)] = "reduction_opportunity"
    status.loc[valid & position.gt(min_protected) & reduction.eq(0)] = "within_target"
    # Quantidade de pedidos que excederia o alvo após considerar o estoque físico recomendado.
    excess_orders = (projected_position - target).clip(lower=0)
    excess_orders = excess_orders.where(valid, pd.NA)

    out["optimization_daily_demand"] = daily
    out["minimum_protected_stock"] = min_protected.where(valid, pd.NA)
    out["target_stock_quantity"] = target.where(valid, pd.NA)
    out["recommended_on_hand_quantity"] = recommended.where(valid, pd.NA)
    out["reduction_quantity"] = reduction.where(valid, pd.NA)
    out["current_inventory_capital"] = current_value.where(valid, pd.NA)
    out["potential_capital_release"] = release.where(valid, pd.NA)
    out["projected_inventory_position"] = projected_position.where(valid, pd.NA)
    out["excess_projected_quantity"] = excess_orders
    out["optimization_status"] = status

    valid_release = release.where(valid, 0.0)
    valid_current = current_value.where(valid, 0.0)
    warnings = []
    invalid_count = int((~valid).sum())
    if invalid_count:
        warnings.append(f"{invalid_count} linha(s) não avaliadas por dados ausentes, negativos ou inválidos.")
    if (valid & position.le(min_protected)).any():
        warnings.append("Itens no ponto de pedido ou abaixo dele foram protegidos contra recomendações de redução.")
    if (valid & orders.gt(0)).any():
        warnings.append("Pedidos em aberto foram considerados na posição projetada, mas não no capital físico atual; avalie adiar/cancelar excedentes com fornecedores.")
    warnings.append("Simulação indicativa: valide demanda, sazonalidade, criticidade, MOQ, validade, restrições de fornecedor e nível de serviço antes de executar qualquer redução.")
    summary = {
        "items_evaluated": int(valid.sum()),
        "items_not_evaluated": invalid_count,
        "items_with_reduction_opportunity": int((status == "reduction_opportunity").sum()),
        "current_inventory_capital": float(valid_current.sum()),
        "potential_capital_release": float(valid_release.sum()),
        "recommended_inventory_capital": float((valid_current - valid_release).sum()),
        "target_coverage_days": float(target_coverage_days),
    }
    return OptimizationResult(out, summary, {"target_coverage_days": float(target_coverage_days)}, warnings)
