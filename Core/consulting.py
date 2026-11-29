"""Camada consultiva: prioriza achados e converte alertas em plano de ação."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any
import pandas as pd

SEVERITY_WEIGHT = {"high": 100, "medium": 65, "low": 35, "info": 15}

@dataclass
class ConsultingResult:
    opportunities: pd.DataFrame
    action_plan: pd.DataFrame
    summary: dict[str, Any]
    limitations: list[str]


def build_consulting_plan(diagnostics: Any) -> ConsultingResult:
    """Cria priorização explicável; não estima economia sem base suficiente."""
    cols = ["priority_score", "priority", "item_code", "title", "financial_reference", "finding", "recommended_action", "validation_needed"]
    if diagnostics is None or diagnostics.findings is None or diagnostics.findings.empty:
        empty = pd.DataFrame(columns=cols)
        return ConsultingResult(empty, empty.copy(), {"opportunities": 0, "high_priority": 0, "financial_reference_total": 0.0},
                                ["Sem alertas disponíveis para montar plano de ação."])
    df = diagnostics.findings.copy(deep=True)
    values = pd.to_numeric(df.get("measured_value", pd.Series(index=df.index, dtype=float)), errors="coerce")
    units = df.get("unit", pd.Series("", index=df.index)).fillna("").astype(str)
    # Valor em reais é referência financeira; demais unidades não são somadas.
    financial = values.where(units.eq("R$"), 0.0).fillna(0.0)
    base = df["severity"].map(SEVERITY_WEIGHT).fillna(10).astype(float)
    # Impacto financeiro acrescenta pontos de forma limitada e transparente.
    score = (base + (financial.clip(lower=0).apply(lambda x: min(30.0, x ** 0.5 / 10)))).clip(upper=130)
    priority = pd.cut(score, bins=[-1, 49, 84, 130], labels=["Monitorar", "Planejar", "Prioridade imediata"]).astype(str)
    out = pd.DataFrame({
        "priority_score": score.round(1), "priority": priority,
        "item_code": df["item_code"].astype(str), "title": df["title"].astype(str),
        "financial_reference": financial.round(2), "finding": df["finding"].astype(str),
        "recommended_action": df["recommended_action"].astype(str),
        "validation_needed": "Validar cadastro, demanda, criticidade, sazonalidade e contexto operacional antes de agir.",
    }, index=df.index).sort_values(["priority_score", "financial_reference"], ascending=False).reset_index(drop=True)
    out.insert(0, "action_order", range(1, len(out) + 1))
    plan = out[["action_order", "priority", "item_code", "title", "recommended_action", "validation_needed"]].copy()
    summary = {"opportunities": int(len(out)), "high_priority": int(out["priority"].eq("Prioridade imediata").sum()),
               "financial_reference_total": float(out["financial_reference"].sum())}
    limits = ["Pontuação é regra heurística transparente, não previsão de economia ou recomendação automática.",
              "Referências financeiras somam apenas alertas cuja unidade medida é R$; não representam caixa recuperável.",
              "Ações devem ser aprovadas pelo responsável e confrontadas com contratos, demanda e criticidade."]
    return ConsultingResult(out, plan, summary, limits)
