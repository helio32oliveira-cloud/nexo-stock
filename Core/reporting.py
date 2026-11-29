"""Geração de relatórios executivos PDF e Excel para o NEXO Stock Intelligence."""
from __future__ import annotations

from datetime import datetime
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

import pandas as pd

from .analytics import calculate_abc
from .diagnostics import DiagnosticResult


def _money(value: float) -> str:
    return ("R$ " + f"{value:,.2f}").replace(",", "X").replace(".", ",").replace("X", ".")


def build_executive_summary(
    df: pd.DataFrame, diagnostic: DiagnosticResult | None = None, *,
    abc_a_limit: float = 80.0, abc_b_limit: float = 95.0,
) -> dict[str, Any]:
    """Monta indicadores executivos sem alterar a base original."""
    if not isinstance(df, pd.DataFrame):
        raise ValueError("A base para o relatório deve ser um DataFrame.")
    summary: dict[str, Any] = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "total_rows": int(len(df)),
        "unique_items": int(df["item_code"].dropna().astype(str).nunique()) if "item_code" in df else None,
        "inventory_capital": None,
        "abc_classes": {},
        "diagnostics": diagnostic.summary.copy() if diagnostic else {
            "total_findings": 0, "high": 0, "medium": 0, "low": 0, "info": 0, "items_affected": 0
        },
        "top_items": pd.DataFrame(),
        "warnings": [],
    }
    if all(c in df.columns for c in ("item_code", "quantity", "unit_cost")):
        try:
            abc = calculate_abc(df, class_a_limit=abc_a_limit, class_b_limit=abc_b_limit)
            summary["inventory_capital"] = float(abc.summary["total_inventory_value"])
            summary["abc_classes"] = abc.summary["classes"]
            summary["top_items"] = abc.items.head(10).copy()
            summary["warnings"].extend(abc.warnings)
        except (ValueError, KeyError) as exc:
            summary["warnings"].append(f"Valorização/ABC indisponível: {exc}")
    else:
        summary["warnings"].append("Capital e Curva ABC não calculados: exigem item_code, quantity e unit_cost.")
    if diagnostic:
        summary["warnings"].extend(diagnostic.warnings)
    else:
        summary["warnings"].append("Diagnóstico gerencial não foi anexado ao relatório.")
    return summary


def export_executive_pdf(summary: dict[str, Any], diagnostic: DiagnosticResult | None = None,
                         title: str = "Relatório Executivo de Inteligência de Estoque",
                         client_name: str | None = None, analysis_period: str | None = None,
                         consulting: Any = None) -> bytes:
    """Exporta relatório PDF compacto usando ReportLab Platypus."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER, TA_LEFT
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
    except ImportError as exc:  # pragma: no cover - dependência declarada
        raise RuntimeError("Instale reportlab para gerar PDF.") from exc

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=18*mm, leftMargin=18*mm,
                            topMargin=17*mm, bottomMargin=17*mm, title=title, author="NEXO — Dados • Inteligência • Gestão")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="NexoTitle", parent=styles["Title"], textColor=colors.HexColor("#102A43"), alignment=TA_LEFT, fontSize=19, leading=23, spaceAfter=5))
    styles.add(ParagraphStyle(name="NexoSub", parent=styles["Normal"], textColor=colors.HexColor("#486581"), fontSize=9, leading=12))
    styles.add(ParagraphStyle(name="NexoH", parent=styles["Heading2"], textColor=colors.HexColor("#176B87"), fontSize=12, leading=15, spaceBefore=12, spaceAfter=6))
    styles.add(ParagraphStyle(name="NexoSmall", parent=styles["BodyText"], fontSize=8, leading=10))
    story = [Spacer(1, 28*mm), Paragraph("NEXO", ParagraphStyle(name="NexoBrand", parent=styles["Title"],
             fontSize=30, leading=36, textColor=colors.HexColor("#102A43"), alignment=TA_CENTER)),
             Paragraph("DADOS • INTELIGÊNCIA • GESTÃO", ParagraphStyle(name="NexoBrandSub", parent=styles["NexoSub"], alignment=TA_CENTER)),
             Spacer(1, 22*mm), Paragraph(escape(title), ParagraphStyle(name="NexoCoverTitle", parent=styles["Title"],
             fontSize=22, leading=28, textColor=colors.HexColor("#176B87"), alignment=TA_CENTER)),
             Spacer(1, 12*mm)]
    meta_rows = [["Cliente", escape(client_name or "Não informado")],
                 ["Período analisado", escape(analysis_period or "Não informado")],
                 ["Data de geração", escape(str(summary.get("generated_at", "")))]]
    cover_table = Table(meta_rows, colWidths=[42*mm, 105*mm], hAlign="CENTER")
    cover_table.setStyle(TableStyle([("BACKGROUND", (0,0),(0,-1), colors.HexColor("#EAF1F6")),
        ("TEXTCOLOR", (0,0),(-1,-1), colors.HexColor("#102A43")), ("GRID", (0,0),(-1,-1), .4, colors.HexColor("#D9E2EC")),
        ("PADDING", (0,0),(-1,-1), 9), ("FONTSIZE", (0,0),(-1,-1), 9)]))
    story.extend([cover_table, Spacer(1, 25*mm), Paragraph("Transformando dados em decisões inteligentes.",
        ParagraphStyle(name="NexoSlogan", parent=styles["NexoSub"], alignment=TA_CENTER, fontSize=11)), PageBreak(),
        Paragraph("Relatório de inteligência de estoque", styles["NexoTitle"]),
        Paragraph("Documento de apoio à análise e à decisão gerencial.", styles["NexoSub"]), Spacer(1, 8)])
    generated = summary.get("generated_at", "")
    story.append(Paragraph(f"Linhas analisadas: {summary.get('total_rows', 0)} | Itens únicos: {summary.get('unique_items', 'Não identificado')}", styles["NexoSmall"]))
    story.append(Paragraph("Resumo executivo", styles["NexoH"]))
    capital = summary.get("inventory_capital")
    diag = summary.get("diagnostics", {})
    metric_data = [["Capital físico valorizado", _money(capital) if capital is not None else "Não calculado"],
                   ["Alertas identificados", str(diag.get("total_findings", 0))],
                   ["Alertas de alta prioridade", str(diag.get("high", 0))],
                   ["Itens afetados por alertas", str(diag.get("items_affected", 0))]]
    table = Table(metric_data, colWidths=[92*mm, 70*mm])
    table.setStyle(TableStyle([("BACKGROUND", (0,0),(-1,-1), colors.HexColor("#F0F4F8")),
                               ("TEXTCOLOR", (0,0),(-1,-1), colors.HexColor("#102A43")),
                               ("FONTNAME", (0,0),(-1,-1), "Helvetica"), ("FONTSIZE", (0,0),(-1,-1), 9),
                               ("GRID", (0,0),(-1,-1), .4, colors.HexColor("#D9E2EC")),
                               ("PADDING", (0,0),(-1,-1), 7)]))
    story.extend([table, Paragraph("Concentração financeira — Curva ABC", styles["NexoH"])])
    abc_rows = [["Classe", "Itens", "Participação no valor"]]
    for cls in ("A", "B", "C"):
        info = summary.get("abc_classes", {}).get(cls)
        if info:
            abc_rows.append([cls, str(info.get("item_count", 0)), f"{info.get('share_percent', 0):.1f}%"])
    if len(abc_rows) == 1:
        abc_rows.append(["—", "Não calculada", "—"])
    abc_table = Table(abc_rows, colWidths=[35*mm, 50*mm, 77*mm], repeatRows=1)
    abc_table.setStyle(TableStyle([("BACKGROUND", (0,0),(-1,0), colors.HexColor("#176B87")), ("TEXTCOLOR", (0,0),(-1,0), colors.white),
                                   ("FONTNAME", (0,0),(-1,0), "Helvetica-Bold"), ("FONTSIZE", (0,0),(-1,-1), 8),
                                   ("GRID", (0,0),(-1,-1), .4, colors.HexColor("#D9E2EC")), ("PADDING", (0,0),(-1,-1), 6)]))
    story.append(abc_table)
    top = summary.get("top_items")
    if isinstance(top, pd.DataFrame) and not top.empty:
        story.append(Paragraph("Dez itens de maior valor", styles["NexoH"]))
        cols = [c for c in ("item_code", "description", "quantity", "inventory_value", "share_percent", "abc_class") if c in top.columns]
        data = [[str(c) for c in cols]]
        for _, row in top[cols].head(10).iterrows():
            formatted = []
            for c in cols:
                value = row[c]
                if pd.isna(value):
                    formatted.append("")
                elif c == "inventory_value":
                    formatted.append(_money(float(value)))
                elif c == "share_percent":
                    formatted.append(f"{float(value):.1f}%")
                elif isinstance(value, (int, float)):
                    formatted.append(f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
                else:
                    formatted.append(str(value)[:55])
            data.append(formatted)
        widths = [25*mm, 62*mm] + [25*mm] * max(0, len(cols)-2)
        t = Table(data, colWidths=widths[:len(cols)], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0,0),(-1,0), colors.HexColor("#176B87")), ("TEXTCOLOR", (0,0),(-1,0), colors.white),
                               ("FONTSIZE", (0,0),(-1,-1), 6.5), ("GRID", (0,0),(-1,-1), .3, colors.HexColor("#D9E2EC")),
                               ("VALIGN", (0,0),(-1,-1), "TOP"), ("PADDING", (0,0),(-1,-1), 4)]))
        story.append(t)
    if diagnostic is not None:
        story.append(Paragraph("Diagnósticos e recomendações", styles["NexoH"]))
        if diagnostic.findings.empty:
            story.append(Paragraph("Nenhum alerta foi gerado pelas regras e pelos campos disponíveis. Isso não comprova ausência de riscos.", styles["NexoSmall"]))
        else:
            for _, row in diagnostic.findings.head(30).iterrows():
                text = (f"<b>[{escape(str(row['severity']).upper())}] {escape(str(row['title']))} — "
                        f"{escape(str(row['item_code']))}</b><br/>{escape(str(row['finding']))}<br/>"
                        f"<i>Ação sugerida: {escape(str(row['recommended_action']))}</i>")
                story.append(Paragraph(text, styles["NexoSmall"]))
                story.append(Spacer(1, 4))
            if len(diagnostic.findings) > 30:
                story.append(Paragraph(f"Foram omitidos {len(diagnostic.findings)-30} alertas adicionais neste PDF. Consulte a planilha Excel para a relação completa.", styles["NexoSmall"]))
    if consulting is not None:
        story.append(Paragraph("Plano de ação consultivo", styles["NexoH"]))
        cs = getattr(consulting, "summary", {}) or {}
        story.append(Paragraph(
            f"Oportunidades identificadas: {cs.get('opportunities', 0)} | "
            f"Prioridade imediata: {cs.get('high_priority', 0)} | "
            f"Referências financeiras: {_money(float(cs.get('financial_reference_total', 0) or 0))}", styles["NexoSmall"]))
        plan = getattr(consulting, "action_plan", pd.DataFrame())
        if isinstance(plan, pd.DataFrame) and not plan.empty:
            cols = [c for c in ("action_order", "priority", "item_code", "title", "recommended_action") if c in plan.columns]
            labels = {"action_order": "Ordem", "priority": "Prioridade", "item_code": "Código",
                      "title": "Item / achado", "recommended_action": "Ação recomendada"}
            rows = [[Paragraph(f"<b>{escape(labels.get(c, str(c)))}</b>", styles["NexoSmall"]) for c in cols]]
            for _, row in plan[cols].head(25).iterrows():
                rows.append([Paragraph(escape(str(row[c]))[:350], styles["NexoSmall"]) for c in cols])
            widths = [15*mm, 27*mm, 22*mm, 37*mm, 69*mm][:len(cols)]
            action_table = Table(rows, colWidths=widths, repeatRows=1)
            action_table.setStyle(TableStyle([("BACKGROUND", (0,0),(-1,0), colors.HexColor("#176B87")),
                ("TEXTCOLOR", (0,0),(-1,0), colors.white), ("FONTSIZE", (0,0),(-1,-1), 6.5),
                ("GRID", (0,0),(-1,-1), .3, colors.HexColor("#D9E2EC")), ("VALIGN", (0,0),(-1,-1), "TOP"),
                ("PADDING", (0,0),(-1,-1), 4)]))
            story.append(action_table)
            if len(plan) > 25:
                story.append(Paragraph(f"Mais {len(plan)-25} ações constam na planilha Excel.", styles["NexoSmall"]))
        for limitation in getattr(consulting, "limitations", []):
            story.append(Paragraph("Limitação: " + escape(str(limitation)), styles["NexoSmall"]))
    if summary.get("warnings"):
        story.append(Paragraph("Limitações e avisos de análise", styles["NexoH"]))
        for warning in dict.fromkeys(summary["warnings"]):
            story.append(Paragraph("- " + escape(str(warning)), styles["NexoSmall"]))
    story.extend([Spacer(1, 12), Paragraph("Importante: este relatório é uma ferramenta de apoio à decisão. Os alertas e oportunidades devem ser validados por profissional responsável, considerando sazonalidade, criticidade, contratos, qualidade dos dados e contexto operacional. Não constitui ordem automática de compra, corte ou ajuste de estoque.", styles["NexoSmall"])])
    doc.build(story)
    return buffer.getvalue()


def export_executive_excel(df: pd.DataFrame, summary: dict[str, Any], diagnostic: DiagnosticResult | None = None,
                           consulting: Any = None, client_name: str | None = None,
                           analysis_period: str | None = None) -> bytes:
    """Exporta base, resumo, ABC e diagnósticos em abas separadas."""
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame([{
            "gerado_em": summary.get("generated_at"), "linhas_analisadas": summary.get("total_rows"),
            "itens_unicos": summary.get("unique_items"), "capital_valorizado": summary.get("inventory_capital"),
            "alertas": summary.get("diagnostics", {}).get("total_findings", 0),
            "alertas_alta_prioridade": summary.get("diagnostics", {}).get("high", 0),
            "itens_afetados": summary.get("diagnostics", {}).get("items_affected", 0),
            "cliente": client_name or "Não informado", "periodo_analisado": analysis_period or "Não informado",
        }]).to_excel(writer, sheet_name="Resumo Executivo", index=False)
        df.to_excel(writer, sheet_name="Base Padronizada", index=False)
        top = summary.get("top_items")
        if isinstance(top, pd.DataFrame) and not top.empty:
            top.to_excel(writer, sheet_name="Maiores Valores", index=False)
        if diagnostic is not None:
            diagnostic.findings.to_excel(writer, sheet_name="Diagnosticos", index=False)
            pd.DataFrame({"Recomendacoes": diagnostic.recommendations}).to_excel(writer, sheet_name="Plano de Acao", index=False)
        if summary.get("warnings"):
            pd.DataFrame({"Avisos e Limitacoes": list(dict.fromkeys(summary["warnings"]))}).to_excel(writer, sheet_name="Avisos", index=False)
        if consulting is not None:
            opportunities = getattr(consulting, "opportunities", pd.DataFrame())
            action_plan = getattr(consulting, "action_plan", pd.DataFrame())
            if isinstance(opportunities, pd.DataFrame):
                opportunities.to_excel(writer, sheet_name="Oportunidades", index=False)
            if isinstance(action_plan, pd.DataFrame):
                action_plan.to_excel(writer, sheet_name="Plano Consultivo", index=False)
    return buffer.getvalue()
