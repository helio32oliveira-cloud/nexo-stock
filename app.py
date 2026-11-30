import json
from io import BytesIO
from pathlib import Path

import pandas as pd
import streamlit as st

from core.analytics import (calculate_abc, calculate_xyz, calculate_stock_coverage, identify_dead_stock,
                             calculate_eoq, calculate_replenishment, calculate_statistical_safety_stock,
                             simulate_inventory_optimization)
from core.diagnostics import generate_management_diagnostics
from core.reporting import build_executive_summary, export_executive_pdf, export_executive_excel
from core.workflow import run_integrated_analysis

from core.security import (MAX_UPLOAD_BYTES, validate_upload_payload,
                           validate_dataframe_dimensions, clear_session_data)
from core.ingestion import (
    analyze_upload,
    match_profile,
    apply_mapping,
    resolve_issues,
    validate_schema_readiness,
    build_profile,
    profile_to_json,
    IngestionResult,
)

st.set_page_config(page_title="NEXO Stock Intelligence", page_icon="image_e8670b9.jpg", layout="wide")

st.markdown("""
<style>
    :root { --nexo-navy: #102a43; --nexo-blue: #176b87; --nexo-teal: #2a9d8f; }
    .stApp { background: #f4f7fb; }
    [data-testid="stSidebar"] { background: #edf2f7; border-right: 1px solid #dce5ee; }
    .nexo-header {
        background: linear-gradient(115deg, #102a43 0%, #145374 58%, #176b87 100%);
        padding: 1.55rem 1.8rem; border-radius: 16px; color: white;
        margin: .2rem 0 1.1rem 0; box-shadow: 0 8px 24px rgba(16,42,67,.12);
    }
    .nexo-header h1 { color: white; margin: 0; font-size: 2.05rem; letter-spacing: -.4px; }
    .nexo-header p { color: #d9edf5; margin: .35rem 0 0 0; font-size: .98rem; }
    .nexo-kicker { color: #2a9d8f; text-transform: uppercase; letter-spacing: 1.4px; font-size: .72rem; font-weight: 800; }
    .nexo-note { background: #e8f1f7; border-left: 4px solid #176b87; padding: .75rem 1rem; border-radius: 7px; color: #24445c; margin: .5rem 0 1rem 0; }
    .nexo-nav a { display:block; padding: .42rem .65rem; margin: .15rem 0; border-radius: 7px; color:#173b56 !important; text-decoration:none; font-size:.91rem; }
    .nexo-nav a:hover { background:#dce8f0; }
    div[data-testid="stMetric"] { background: white; padding: 13px 15px; border-radius: 11px; border: 1px solid #e2eaf1; box-shadow: 0 2px 8px rgba(16,42,67,.035); }
    div[data-testid="stMetricLabel"] { color:#526779; }
    div[data-testid="stDataFrame"] { border:1px solid #e2eaf1; border-radius:10px; overflow:hidden; }
    .stButton button, .stDownloadButton button { border-radius:8px; font-weight:600; }
    hr { border-color:#dce5ee; }
    footer { visibility:hidden; }
</style>
""", unsafe_allow_html=True)

st.markdown("""
<div class="nexo-header">
  <div class="nexo-kicker">Dados • Inteligência • Gestão</div>
  <h1>NEXO Stock Intelligence</h1>
  <p>Transformando dados em decisões inteligentes.</p>
</div>
""", unsafe_allow_html=True)

if "ingestion_result" not in st.session_state:
    st.session_state.ingestion_result = None
if "last_upload_name" not in st.session_state:
    st.session_state.last_upload_name = None

def profiles_from_upload(uploaded_profile):
    if uploaded_profile is None:
        return []
    try:
        data = json.loads(uploaded_profile.getvalue().decode("utf-8"))
        return data if isinstance(data, list) else [data]
    except Exception:
        st.error("Não foi possível ler o perfil JSON. Verifique se o arquivo é um JSON válido.")
        return []

with st.sidebar:
    st.subheader("Importação")
    if st.button("Limpar sessão e dados", use_container_width=True):
        clear_session_data(st.session_state)
        for widget_key in ("main_upload", "profile_upload", "xyz_history"):
            st.session_state.pop(widget_key, None)
        st.rerun()
    uploaded_file = st.file_uploader("Selecione uma planilha", type=["csv", "xlsx", "xls"], key="main_upload")
    uploaded_profile = st.file_uploader("Perfil de layout (opcional)", type=["json"], key="profile_upload")
    if st.button("Analisar arquivo", type="primary", use_container_width=True, disabled=uploaded_file is None):
        payload = uploaded_file.getvalue()
        valid, reason = validate_upload_payload(uploaded_file.name, payload)
        if not valid:
            st.error(reason)
        elif uploaded_profile is not None and len(uploaded_profile.getvalue()) > 1 * 1024 * 1024:
            st.error("O perfil JSON excede o limite de 1 MB.")
        else:
            profiles = profiles_from_upload(uploaded_profile)
            result = analyze_upload(BytesIO(payload), uploaded_file.name)
            if result.status == "success" and profiles:
                result = match_profile(result, profiles)
            st.session_state.ingestion_result = result
            st.session_state.last_upload_name = uploaded_file.name
            st.session_state.pop("management_diagnostic", None)
            st.session_state.pop("executive_report", None)
            st.session_state.pop("integrated_analysis", None)

    st.caption("Os arquivos são processados em memória nesta versão. Limpar a sessão remove os resultados mantidos pelo aplicativo.")

    st.divider()
    st.markdown("**Navegação do aplicativo**")
    st.markdown("""
    <div class="nexo-nav">
      <a href="#sec-dashboard">▦ Visão geral</a>
      <a href="#sec-importacao">⇧ Importação e validação</a>
      <a href="#sec-integracao">◈ Análise consolidada</a>
      <a href="#sec-analises">▤ Análises de estoque</a>
      <a href="#sec-inteligencia">⌁ Reposição e otimização</a>
      <a href="#sec-diagnosticos">◎ Diagnósticos</a>
      <a href="#sec-relatorios">▧ Relatórios</a>
      <a href="#sec-controles">⚙ Perfis e auditoria</a>
    </div>
    """, unsafe_allow_html=True)
    st.divider()
    st.caption("NEXO • Ferramenta interna de consultoria")

result: IngestionResult | None = st.session_state.ingestion_result

if result is None:
    st.markdown('<div id="sec-dashboard"></div>', unsafe_allow_html=True)
    st.subheader("Bem-vindo ao ambiente de inteligência de estoque")
    st.markdown('<div class="nexo-note">Comece importando uma planilha de estoque. O sistema preserva o arquivo de origem, permite revisar o mapeamento e só executa análises compatíveis com os campos disponíveis.</div>', unsafe_allow_html=True)
    welcome = st.columns(3)
    welcome[0].metric("Etapa 1", "Importar", "CSV ou Excel")
    welcome[1].metric("Etapa 2", "Validar", "Mapeamento e qualidade")
    welcome[2].metric("Etapa 3", "Analisar", "Indicadores e relatórios")
    st.markdown("#### Fluxo de trabalho")
    st.write("**Importação → Reconhecimento → Revisão humana → Análise → Diagnóstico → Relatório**")
    st.info("Use a barra lateral para selecionar o arquivo. Esta versão é um protótipo local; não utilize dados confidenciais de clientes antes da homologação e da aplicação dos controles organizacionais adequados.")
    st.stop()

if result.status != "success":
    st.error(result.message or "Falha ao processar o arquivo.")
    if result.error_code:
        st.caption(f"Código: {result.error_code}")
    st.stop()

st.success(f"Arquivo analisado: {result.file_name}")
st.markdown('<div id="sec-dashboard"></div>', unsafe_allow_html=True)
st.subheader("Visão geral da análise")
summary_cols = st.columns(4)
summary_cols[0].metric("Linhas recebidas", len(result.raw_df) if result.raw_df is not None else 0)
summary_cols[1].metric("Campos mapeados", len(result.mapping))
summary_cols[2].metric("Pendências", len(result.issues))
summary_cols[3].metric("Base padronizada", "Pronta" if result.normalized_df is not None else "Aguardando")
st.caption("Revise os campos e as inconsistências antes de interpretar indicadores ou compartilhar relatórios.")
st.markdown('<div id="sec-importacao"></div>', unsafe_allow_html=True)
c1, c2, c3 = st.columns(3)
c1.metric("Linhas identificadas", len(result.raw_df) if result.raw_df is not None else 0)
c2.metric("Colunas reconhecidas", len(result.mapping))
c3.metric("Inconsistências pendentes", len(result.issues))

with st.expander("1. Prévia da planilha original", expanded=False):
    st.dataframe(result.raw_df, use_container_width=True, hide_index=True)

st.markdown("## 2. Mapeamento de colunas")
st.caption("Associe cada campo padronizado a uma coluna original. Deixe sem associação o que não existir na planilha.")
canonical_fields = [
    "item_code", "description", "unit", "quantity", "unit_cost", "sale_price",
    "total_value", "movement_date", "lead_time", "annual_demand",
    "supplier", "open_orders", "location"
]
columns = result.detected_columns
mapping_overrides = {}
with st.form("mapping_form"):
    for canonical in canonical_fields:
        current = result.mapping.get(canonical, "(não mapear)")
        options = ["(não mapear)"] + columns
        idx = options.index(current) if current in options else 0
        selected = st.selectbox(
            f"Campo padronizado: {canonical}", options, index=idx,
            key=f"map_{canonical}"
        )
        if selected != "(não mapear)":
            mapping_overrides[canonical] = selected
    apply_clicked = st.form_submit_button("Aplicar mapeamento", type="primary")

if apply_clicked:
    try:
        result = apply_mapping(result, mapping_overrides)
        st.session_state.ingestion_result = result
        st.session_state.pop("management_diagnostic", None)
        st.session_state.pop("executive_report", None)
        st.rerun()
    except ValueError as exc:
        st.error(str(exc))

if result.normalized_df is not None:
    st.markdown("### Confiança do reconhecimento")
    conf_cols = st.columns(3)
    counts = {"green": 0, "yellow": 0, "red": 0}
    for value in result.confidence.values():
        if value in counts:
            counts[value] += 1
    conf_cols[0].metric("🟢 Alta", counts["green"])
    conf_cols[1].metric("🟡 Média", counts["yellow"])
    conf_cols[2].metric("🔴 Baixa", counts["red"])

    with st.expander("Prévia da base padronizada", expanded=True):
        st.dataframe(result.normalized_df, use_container_width=True, hide_index=True)

st.markdown("## 3. Validação humana de inconsistências")
if result.normalized_df is None:
    st.warning("Aplique o mapeamento para executar a auditoria dos valores.")
elif not result.issues:
    st.success("Nenhuma inconsistência pendente identificada.")
else:
    for issue in result.issues:
        with st.container(border=True):
            left, right = st.columns([3, 2])
            left.markdown(f"**{issue['issue_id']} — {issue['message']}**")
            left.caption(f"Tipo: {issue['type']} | Severidade: {issue['severity']} | Item: {issue.get('item_code')}")
            action = right.selectbox(
                "Decisão",
                ["Manter", "Corrigir", "Rejeitar"],
                key=f"action_{issue['issue_id']}"
            )
            reason = right.text_input("Justificativa", key=f"reason_{issue['issue_id']}")
            new_value = None
            if action == "Corrigir":
                new_value = right.text_input("Novo valor", value=str(issue.get("value", "")),
                                             key=f"new_{issue['issue_id']}")
            if right.button("Registrar decisão", key=f"resolve_{issue['issue_id']}"):
                if not reason.strip():
                    st.warning("Informe uma justificativa para registrar a decisão.")
                else:
                    if action == "Corrigir":
                        try:
                            new_value = float(str(new_value).replace(",", "."))
                        except ValueError:
                            pass
                        decision_action = "edit"
                    elif action == "Manter":
                        decision_action = "keep"
                    else:
                        decision_action = "reject"
                    result = resolve_issues(result, [{
                        "issue_id": issue["issue_id"],
                        "action": decision_action,
                        "new_value": new_value,
                        "reason": reason,
                    }])
                    st.session_state.ingestion_result = result
                    st.session_state.pop("management_diagnostic", None)
                    st.session_state.pop("executive_report", None)
                    st.rerun()

st.markdown("## 4. Prontidão dos módulos analíticos")
readiness = validate_schema_readiness(result)
for module, details in readiness.items():
    label = "Disponível" if details.get("enabled") else "Indisponível"
    st.write(f"**{module.replace('_', ' ').title()}:** {'🟢' if details.get('enabled') else '🔴'} {label}")
    if not details.get("enabled") and details.get("missing_fields"):
        st.caption("Campos ausentes: " + ", ".join(details["missing_fields"]))

st.markdown('<div id="sec-integracao"></div>', unsafe_allow_html=True)
st.markdown("## 5. Painel de integração — análise consolidada")
st.caption("Executa em sequência os módulos disponíveis na base padronizada. Campos ausentes geram avisos e não são presumidos.")
if result.normalized_df is not None:
    wf1, wf2 = st.columns(2)
    wf_dead_days = wf1.selectbox("Período para estoque sem movimentação (dias)", [30, 60, 90, 180, 365], index=2, key="workflow_dead_days")
    wf_high_cov = wf2.number_input("Limite de cobertura elevada (dias)", min_value=1.0, max_value=2000.0, value=180.0, step=15.0, key="workflow_high_cov")
    if st.button("Executar análise integrada", type="primary", key="run_integrated_workflow"):
        try:
            integrated = run_integrated_analysis(
                result.normalized_df, dead_stock_days=wf_dead_days,
                high_coverage_days=wf_high_cov,
            )
            st.session_state.integrated_analysis = integrated
            st.session_state.pop("executive_report", None)
        except ValueError as exc:
            st.error(str(exc))
    integrated = st.session_state.get("integrated_analysis")
    if integrated is not None:
        st.markdown("### Resultado consolidado")
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Registros analisados", integrated.row_count)
        k2.metric("Itens únicos", integrated.unique_items if integrated.unique_items is not None else "Não identificado")
        if integrated.inventory_capital is not None:
            k3.metric("Capital valorizado", "R$ " + f"{integrated.inventory_capital:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        else:
            k3.metric("Capital valorizado", "Indisponível")
        k4.metric("Alertas gerenciais", integrated.diagnostics.summary["total_findings"] if integrated.diagnostics else "Indisponível")
        status_rows = [{"Módulo": name.replace("_", " ").title(),
                        "Situação": "Disponível" if detail.get("enabled") else "Indisponível",
                        "Detalhes": str({k: v for k, v in detail.items() if k != "enabled"})}
                       for name, detail in integrated.modules.items()]
        st.dataframe(pd.DataFrame(status_rows), use_container_width=True, hide_index=True)
        if integrated.diagnostics is not None and not integrated.diagnostics.findings.empty:
            st.markdown("### Alertas consolidados")
            st.dataframe(integrated.diagnostics.findings, use_container_width=True, hide_index=True)
        if integrated.diagnostics and integrated.diagnostics.recommendations:
            st.markdown("### Recomendações prioritárias")
            for i, rec in enumerate(integrated.diagnostics.recommendations, 1):
                st.write(f"{i}. {rec}")
        if integrated.consulting is not None:
            st.markdown("### Inteligência consultiva — oportunidades priorizadas")
            cs = integrated.consulting.summary
            c1, c2, c3 = st.columns(3)
            c1.metric("Oportunidades", cs["opportunities"])
            c2.metric("Prioridade imediata", cs["high_priority"])
            c3.metric("Referências financeiras", "R$ " + f"{cs['financial_reference_total']:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
            if not integrated.consulting.opportunities.empty:
                st.dataframe(integrated.consulting.opportunities, use_container_width=True, hide_index=True)
                st.download_button("Baixar plano de ação consultivo (CSV)", integrated.consulting.action_plan.to_csv(index=False).encode("utf-8-sig"),
                                   file_name="nexo_plano_acao_consultivo.csv", mime="text/csv")
            for limitation in integrated.consulting.limitations:
                st.caption("Limitação: " + limitation)
        with st.expander("Avisos e limitações da análise", expanded=True):
            for warning in integrated.warnings:
                st.warning(warning)
        if integrated.coverage is not None:
            st.download_button("Exportar cobertura consolidada (CSV)", integrated.coverage.to_csv(index=False).encode("utf-8-sig"),
                               file_name="nexo_cobertura_consolidada.csv", mime="text/csv")
        if integrated.dead_stock is not None:
            st.download_button("Exportar estoque sem movimentação (CSV)", integrated.dead_stock.to_csv(index=False).encode("utf-8-sig"),
                               file_name="nexo_estoque_sem_movimentacao.csv", mime="text/csv")
else:
    st.info("Aplique o mapeamento da planilha para executar o fluxo integrado.")

st.markdown('<div id="sec-analises"></div>', unsafe_allow_html=True)
st.markdown("## 6. Inteligência financeira — Curva ABC")
if readiness.get("abc_curve", {}).get("enabled"):
    col_a, col_b = st.columns(2)
    with col_a:
        limit_a = st.slider("Limite acumulado da classe A (%)", 50, 90, 80)
    with col_b:
        limit_b = st.slider("Limite acumulado da classe B (%)", limit_a + 1, 99, max(95, limit_a + 1))
    try:
        abc = calculate_abc(result.normalized_df, class_a_limit=limit_a, class_b_limit=limit_b)
        total = abc.summary["total_inventory_value"]
        st.metric("Capital em estoque válido", f"R$ {total:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        metric_cols = st.columns(3)
        for idx, label in enumerate(("A", "B", "C")):
            info = abc.summary["classes"][label]
            metric_cols[idx].metric(
                f"Classe {label}",
                f"{info['share_percent']:.1f}%".replace(".", ","),
                f"{info['item_count']} itens"
            )
        chart_data = abc.summary["classes"]
        st.bar_chart(pd.DataFrame({"Valor financeiro": {k: v["inventory_value"] for k, v in chart_data.items()}}))
        st.dataframe(abc.items, use_container_width=True, hide_index=True)
        for warning in abc.warnings:
            st.warning(warning)
        st.caption("Método: saldo atual × custo unitário, consolidado por código. A Curva ABC por consumo anual será um indicador separado quando definirmos a metodologia e a qualidade do histórico.")
    except ValueError as exc:
        st.error(f"Não foi possível calcular a Curva ABC: {exc}")
else:
    st.info("A Curva ABC será liberada após mapear código do item, quantidade e custo unitário.")

st.markdown("## 7. Inteligência operacional — cobertura e estoque sem movimentação")
if result.normalized_df is not None and "quantity" in result.normalized_df.columns:
    base = result.normalized_df.copy()
    if "annual_demand" in base.columns:
        try:
            coverage = calculate_stock_coverage(base)
            c1, c2 = st.columns(2)
            valid_cov = coverage["coverage_days"].dropna()
            c1.metric("Itens com cobertura calculada", int(valid_cov.count()))
            c2.metric("Cobertura mediana", f"{valid_cov.median():.1f} dias" if not valid_cov.empty else "Sem dados")
            st.dataframe(coverage, use_container_width=True, hide_index=True)
            st.caption("Cobertura = saldo disponível ÷ demanda diária. Quando há apenas demanda anual, utiliza-se demanda anual ÷ 365; não considera sazonalidade nem pedidos em aberto.")
        except ValueError as exc:
            st.warning(str(exc))
    else:
        st.info("Mapeie demanda anual para liberar cobertura. Se houver consumo médio diário, o campo também pode ser usado no módulo analítico.")
    if "movement_date" in base.columns and "unit_cost" in base.columns:
        period_days = st.selectbox("Considerar sem movimentação há", [30, 60, 90, 180, 365], index=2)
        try:
            dead = identify_dead_stock(base, days=period_days)
            flagged = dead[dead["dead_stock_flag"]].copy()
            dead_value = float(flagged["dead_stock_value"].sum())
            c1, c2 = st.columns(2)
            c1.metric("Itens sem movimentação", len(flagged))
            c2.metric("Capital associado", f"R$ {dead_value:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
            st.dataframe(flagged, use_container_width=True, hide_index=True)
            st.caption("A identificação usa a data da última movimentação disponível. É um sinalizador para investigação, não prova isolada de obsolescência ou excesso.")
        except ValueError as exc:
            st.warning(str(exc))
else:
    st.info("Mapeie quantidade, custo unitário e data da última movimentação para analisar estoque sem movimentação.")

st.markdown("## 8. Curva XYZ — regularidade do consumo")
st.caption("A Curva XYZ exige histórico de consumo por item e período. Uma planilha de saldo atual ou apenas a última movimentação não é suficiente.")
history_file = st.file_uploader("Histórico de consumo (CSV ou Excel)", type=["csv", "xlsx", "xls"], key="xyz_history")
if history_file is not None:
    try:
        history_payload = history_file.getvalue()
        valid_history, history_reason = validate_upload_payload(history_file.name, history_payload)
        if not valid_history:
            st.error(history_reason)
            hist = None
        elif history_file.name.lower().endswith(".csv"):
            hist = pd.read_csv(BytesIO(history_payload), sep=None, engine="python")
        else:
            hist = pd.read_excel(BytesIO(history_payload))
        if hist is not None:
            dims_ok, dims_reason = validate_dataframe_dimensions(len(hist), len(hist.columns))
            if not dims_ok:
                st.error(dims_reason)
                hist = None
        if hist is not None:
            st.write("Prévia do histórico recebido")
            st.dataframe(hist.head(10), use_container_width=True, hide_index=True)
            hcols = list(hist.columns)
            if len(hcols) >= 3:
                hc1, hc2, hc3 = st.columns(3)
                code_h = hc1.selectbox("Coluna do código", hcols, key="xyz_code")
                cons_h = hc2.selectbox("Coluna do consumo", hcols, index=min(1, len(hcols)-1), key="xyz_cons")
                period_h = hc3.selectbox("Coluna do período", hcols, index=min(2, len(hcols)-1), key="xyz_period")
                xlim, ylim = st.columns(2)
                x_cv = xlim.number_input("CV máximo da classe X", min_value=0.01, max_value=5.0, value=0.50, step=0.05)
                y_cv = ylim.number_input("CV máximo da classe Y", min_value=0.02, max_value=10.0, value=1.00, step=0.05)
                if st.button("Calcular Curva XYZ"):
                    try:
                        xyz = calculate_xyz(hist, code_h, cons_h, period_h, x_cv, y_cv)
                        for label in ("X", "Y", "Z"):
                            st.metric(f"Classe {label}", xyz.summary["classes"][label])
                        st.dataframe(xyz.items, use_container_width=True, hide_index=True)
                        for warning in xyz.warnings: st.warning(warning)
                        st.caption("CV = desvio-padrão do consumo ÷ consumo médio. Recomenda-se que o arquivo contenha todos os períodos da janela, inclusive meses sem consumo registrados como zero.")
                    except ValueError as exc:
                        st.error(str(exc))
            else:
                st.warning("O histórico precisa ter ao menos três colunas: código, consumo e período.")
    except Exception:
        st.error("Não foi possível ler o histórico. Verifique o formato, a integridade e os cabeçalhos.")

st.markdown('<div id="sec-inteligencia"></div>', unsafe_allow_html=True)
st.markdown("## 9. Reposição inteligente — ponto de pedido e risco de ruptura")
if result.normalized_df is not None:
    available = list(result.normalized_df.columns)
    required_candidates = ["quantity", "lead_time"]
    if all(c in available for c in required_candidates):
        daily_options = [c for c in available if c in ("average_daily_consumption", "daily_consumption", "consumption_per_day", "annual_demand")]
        if "annual_demand" in daily_options and "average_daily_consumption" not in daily_options:
            st.caption("A demanda anual deve ser convertida em consumo diário (÷365) antes de usar este módulo. Para esta versão, selecione uma coluna de consumo diário.")
        daily_options = [c for c in daily_options if c != "annual_demand"]
        if daily_options:
            daily_col = st.selectbox("Coluna de consumo médio diário", daily_options, key="replenishment_daily")
            safety_options = ["(sem estoque de segurança informado)"] + [c for c in available if c == "safety_stock"]
            safety_col = st.selectbox("Coluna de estoque de segurança (opcional)", safety_options, key="replenishment_safety")
            order_options = ["(sem pedidos em aberto)"] + [c for c in available if c == "open_orders"]
            order_col = st.selectbox("Coluna de pedidos em aberto (opcional)", order_options, key="replenishment_orders")
            if st.button("Calcular reposição e risco"):
                try:
                    replenishment = calculate_replenishment(
                        result.normalized_df, daily_consumption_col=daily_col,
                        safety_stock_col="safety_stock" if safety_col != "(sem estoque de segurança informado)" else "__none__",
                        open_orders_col="open_orders" if order_col != "(sem pedidos em aberto)" else "__none__")
                    st.dataframe(replenishment.items, use_container_width=True, hide_index=True)
                    st.caption("Ponto de pedido = consumo diário × lead time + estoque de segurança. Pedidos em aberto só são somados quando há coluna mapeada. Sem estoque de segurança informado, o cálculo usa zero e sinaliza que essa premissa deve ser validada.")
                except ValueError as exc:
                    st.warning(str(exc))
        else:
            st.info("Mapeie uma coluna de consumo médio diário para liberar o cálculo de reposição.")
    else:
        st.info("Mapeie quantidade e prazo de reposição (lead_time) para liberar o módulo.")

st.markdown("## 10. Lote Econômico de Compra (LEC)")
if result.normalized_df is not None and "annual_demand" in result.normalized_df.columns:
    base_cols = list(result.normalized_df.columns)
    if "ordering_cost" in base_cols:
        cost_col = st.selectbox("Coluna de custo por pedido", base_cols, index=base_cols.index("ordering_cost"), key="eoq_order_cost")
        if "annual_holding_cost_per_unit" in base_cols:
            holding_col = st.selectbox("Custo anual de manutenção por unidade", ["annual_holding_cost_per_unit"], key="eoq_holding")
            rate = None
        elif "unit_cost" in base_cols:
            holding_col = "(calcular pelo custo unitário)"
            rate = st.number_input("Taxa anual de manutenção do estoque (%)", min_value=1.0, max_value=500.0, value=25.0, step=1.0) / 100
        else:
            holding_col = None
            rate = None
        if holding_col is not None and st.button("Calcular LEC"):
            try:
                kwargs = {"order_cost_col": cost_col, "holding_rate": rate}
                if holding_col == "(calcular pelo custo unitário)":
                    kwargs["holding_cost_col"] = "__not_provided__"
                else:
                    kwargs["holding_cost_col"] = holding_col
                eoq = calculate_eoq(result.normalized_df, **kwargs)
                st.dataframe(eoq.items, use_container_width=True, hide_index=True)
                for warning in eoq.warnings:
                    st.warning(warning)
                st.caption("LEC = √(2 × demanda anual × custo por pedido ÷ custo anual de manutenção por unidade). Não inclui MOQ, embalagem, descontos por quantidade, capacidade ou validade.")
            except ValueError as exc:
                st.error(str(exc))
        elif holding_col is None:
            st.info("Mapeie custo por pedido e custo anual de manutenção por unidade, ou custo unitário com uma taxa anual validada.")
    else:
        st.info("Mapeie o campo ordering_cost (custo administrativo/operacional por pedido) para calcular o LEC.")
else:
    st.info("Mapeie demanda anual para liberar o LEC.")

st.markdown("## 11. Simulador de otimização — liberação potencial de capital")
st.caption("Simula oportunidades por alvo de cobertura sem reduzir abaixo do mínimo protegido (demanda durante o lead time + estoque de segurança). Não executa alterações no estoque nem em pedidos.")
if result.normalized_df is not None:
    opt_base = result.normalized_df
    demand_candidates = [c for c in ("average_daily_consumption", "annual_demand") if c in opt_base.columns]
    if all(c in opt_base.columns for c in ("quantity", "unit_cost", "lead_time")) and demand_candidates:
        opt_daily = st.selectbox("Demanda para otimização", demand_candidates, key="opt_demand")
        opt_ss_options = ["(sem estoque de segurança — assumir zero)"] + [c for c in opt_base.columns if c == "safety_stock"]
        opt_ss = st.selectbox("Estoque de segurança", opt_ss_options, key="opt_ss")
        opt_order_options = ["(sem pedidos em aberto)"] + [c for c in opt_base.columns if c == "open_orders"]
        opt_orders = st.selectbox("Pedidos em aberto", opt_order_options, key="opt_orders")
        target_days = st.slider("Cobertura-alvo desejada (dias)", 1, 180, 45, key="opt_target_days")
        if st.button("Executar simulação de otimização", type="primary"):
            try:
                optimized = simulate_inventory_optimization(
                    opt_base, target_coverage_days=target_days,
                    daily_consumption_col=opt_daily if opt_daily != "annual_demand" else "__no_daily__",
                    annual_demand_col=opt_daily if opt_daily == "annual_demand" else "__no_annual__",
                    safety_stock_col="safety_stock" if opt_ss != "(sem estoque de segurança — assumir zero)" else "__no_safety_stock__",
                    open_orders_col="open_orders" if opt_orders != "(sem pedidos em aberto)" else "__no_open_orders__")
                sm = optimized.summary
                m1, m2, m3 = st.columns(3)
                money = lambda v: "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                m1.metric("Capital físico avaliado", money(sm["current_inventory_capital"]))
                m2.metric("Liberação potencial", money(sm["potential_capital_release"]))
                m3.metric("Itens com oportunidade", sm["items_with_reduction_opportunity"])
                st.dataframe(optimized.items, use_container_width=True, hide_index=True)
                for warning in optimized.warnings:
                    st.warning(warning)
                st.download_button("Exportar simulação (CSV)", optimized.items.to_csv(index=False).encode("utf-8-sig"), file_name="nexo_simulacao_otimizacao.csv", mime="text/csv")
            except ValueError as exc:
                st.error(str(exc))
    else:
        st.info("Mapeie quantidade, custo unitário, lead time e consumo médio diário ou demanda anual para habilitar a simulação.")

st.markdown('<div id="sec-diagnosticos"></div>', unsafe_allow_html=True)
st.markdown("## 12. Motor de diagnóstico gerencial")
st.caption("Converte indicadores em alertas e ações sugeridas. As regras são transparentes e dependem dos campos disponíveis; recomendações exigem validação do responsável pelo estoque.")
if result.normalized_df is not None:
    d1, d2, d3 = st.columns(3)
    dead_days = d1.selectbox("Sem movimentação (dias)", [30, 60, 90, 180, 365], index=2, key="diag_dead_days")
    high_cov = d2.number_input("Cobertura elevada a partir de (dias)", min_value=1.0, max_value=2000.0, value=180.0, step=15.0, key="diag_high_cov")
    lead_buffer = d3.number_input("Margem adicional sobre lead time (dias)", min_value=0.0, max_value=365.0, value=0.0, step=1.0, key="diag_lead_buffer")
    if st.button("Gerar diagnóstico gerencial", type="primary", key="run_management_diagnostics"):
        try:
            diagnostic = generate_management_diagnostics(
                result.normalized_df, dead_stock_days=dead_days,
                high_coverage_days=high_cov, low_coverage_buffer_days=lead_buffer)
            st.session_state.management_diagnostic = diagnostic
        except ValueError as exc:
            st.error(str(exc))
    diagnostic = st.session_state.get("management_diagnostic")
    if diagnostic is not None:
        sm = diagnostic.summary
        dm = st.columns(4)
        dm[0].metric("Alertas totais", sm["total_findings"])
        dm[1].metric("Alta prioridade", sm["high"])
        dm[2].metric("Média prioridade", sm["medium"])
        dm[3].metric("Itens afetados", sm["items_affected"])
        if diagnostic.findings.empty:
            st.success("Nenhum alerta foi gerado pelas regras disponíveis. Isso não significa ausência de risco; confira os avisos de cobertura analítica.")
        else:
            st.dataframe(diagnostic.findings, use_container_width=True, hide_index=True)
            st.download_button("Exportar diagnóstico (CSV)", diagnostic.findings.to_csv(index=False).encode("utf-8-sig"), file_name="nexo_diagnostico_gerencial.csv", mime="text/csv")
        if diagnostic.recommendations:
            st.markdown("### Recomendações priorizadas")
            for idx, recommendation in enumerate(diagnostic.recommendations, 1):
                st.write(f"{idx}. {recommendation}")
        for warning in diagnostic.warnings:
            st.warning(warning)
        st.caption("O motor utiliza regras determinísticas, não inteligência artificial generativa. Cada alerta apresenta regra, evidência e ação sugerida para facilitar auditoria e revisão.")
else:
    st.info("Aplique o mapeamento da planilha para gerar o diagnóstico gerencial.")

st.markdown('<div id="sec-relatorios"></div>', unsafe_allow_html=True)
st.markdown("## 13. Relatório executivo NEXO")
st.caption("Relatório consultivo com capa NEXO, identificação do cliente, período analisado, indicadores, diagnósticos e plano de ação quando disponível.")
if result.normalized_df is not None:
    report_diagnostic = st.session_state.get("management_diagnostic")
    integrated_for_report = st.session_state.get("integrated_analysis")
    report_consulting = integrated_for_report.consulting if integrated_for_report is not None else None
    client_report_name = st.text_input("Cliente / empresa (opcional)", key="report_client_name")
    report_period = st.text_input("Período analisado (opcional)", placeholder="Ex.: janeiro a outubro de 2026", key="report_analysis_period")
    st.caption("Identificação informada manualmente. Evite incluir dados pessoais desnecessários no relatório.")
    if st.button("Preparar relatório consultivo NEXO", type="primary", key="build_exec_report"):
        try:
            report_summary = build_executive_summary(result.normalized_df, report_diagnostic)
            if integrated_for_report is not None and integrated_for_report.diagnostics is not None:
                report_diagnostic = integrated_for_report.diagnostics
                report_summary = build_executive_summary(result.normalized_df, report_diagnostic)
                if integrated_for_report.inventory_capital is not None:
                    report_summary["inventory_capital"] = integrated_for_report.inventory_capital
            pdf_bytes = export_executive_pdf(report_summary, report_diagnostic,
                client_name=client_report_name or None, analysis_period=report_period or None,
                consulting=report_consulting)
            xlsx_bytes = export_executive_excel(result.normalized_df, report_summary, report_diagnostic,
                consulting=report_consulting, client_name=client_report_name or None,
                analysis_period=report_period or None)
            st.session_state.executive_report = {"summary": report_summary, "pdf": pdf_bytes, "xlsx": xlsx_bytes}
        except Exception:
            st.error("Não foi possível gerar o relatório. Revise os dados e tente novamente.")
    report_data = st.session_state.get("executive_report")
    if report_data:
        r1, r2 = st.columns(2)
        r1.download_button("Baixar relatório executivo (PDF)", report_data["pdf"],
                           file_name="NEXO_Relatorio_Executivo.pdf", mime="application/pdf", use_container_width=True)
        r2.download_button("Baixar relatório analítico (Excel)", report_data["xlsx"],
                           file_name="NEXO_Relatorio_Analitico.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        st.success("Relatórios preparados. Confira a identificação, os avisos, as referências financeiras e o plano de ação antes de compartilhar com o cliente.")

st.markdown('<div id="sec-controles"></div>', unsafe_allow_html=True)
st.markdown("## 14. Perfil de layout")
profile_name = st.text_input("Nome do perfil", value="Layout padrão")
client_id = st.text_input("Identificação do cliente (opcional)")
if st.button("Criar perfil JSON", disabled=result.normalized_df is None):
    result = build_profile(result, profile_name, client_id or None)
    st.session_state.ingestion_result = result
    st.success("Perfil criado. Faça o download abaixo.")
if result.profile:
    st.download_button(
        "Baixar perfil JSON",
        data=profile_to_json(result),
        file_name="nexo_perfil_layout.json",
        mime="application/json",
    )

st.markdown("## 15. Trilha de auditoria")
if result.audit_trail:
    st.dataframe(pd.DataFrame(result.audit_trail), use_container_width=True, hide_index=True)
else:
    st.caption("Ainda não há eventos registrados.")

if result.normalized_df is not None:
    csv_data = result.normalized_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button("Exportar base padronizada (CSV)", csv_data,
                       file_name="nexo_base_padronizada.csv", mime="text/csv")


st.divider()
st.caption("NEXO Stock Intelligence • Protótipo local de uso interno. Os arquivos não são gravados pelo aplicativo por padrão; dados e resultados permanecem na memória da sessão até serem limpos ou a sessão terminar. Recomendações exigem validação profissional.")
