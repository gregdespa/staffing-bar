"""Interface de démo : prévisions, backtest, agent et validation des propositions."""
import subprocess
import sys

import altair as alt
import streamlit as st
from langfuse import get_client

import config
import valider

st.set_page_config(page_title="Staffing bar", layout="wide")
ch = config.clickhouse()

st.title("Planning des serveurs")
bar = st.sidebar.selectbox("Bar", config.BARS)
jours_hist = st.sidebar.slider("Historique affiché (jours)", 30, 365, 90)

# ------------------------------------------------ 0. lancer les étapes du pipeline
ETAPES = {
    "1. Générer les données": ["gen_data.py"],
    "2. Prévoir 14 jours": ["forecast.py"],
    "3. Backtest": ["backtest.py"],
}

st.sidebar.header("Pipeline")
for libelle, script in ETAPES.items():
    if st.sidebar.button(libelle, width="stretch"):
        with st.spinner(f"{libelle} en cours..."):
            # Même interpréteur Python que l'app (celui du venv), dans le dossier du projet
            res = subprocess.run([sys.executable, *script], capture_output=True, text=True,
                                 cwd=config.DOSSIER)
        st.session_state["sortie"] = (libelle, res.returncode, res.stdout + res.stderr)

if "sortie" in st.session_state:
    libelle, code, texte = st.session_state["sortie"]
    (st.success if code == 0 else st.error)(f"{libelle} : {'terminé' if code == 0 else 'échec'}")
    with st.expander("Sortie de la commande", expanded=code != 0):
        lignes = [l for l in texte.splitlines() if "Fetching" not in l]
        st.code("\n".join(lignes[-60:]) or "(aucune sortie)")

# ------------------------------------------------ 1. historique + prévision
st.header("Prévision des 14 prochains soirs")
hist = ch.query_df(
    "SELECT date, clients FROM frequentation WHERE bar = {b:String} "
    "AND date > (SELECT max(date) FROM frequentation) - {n:UInt32} ORDER BY date",
    parameters={"b": bar, "n": jours_hist})
prev = ch.query_df(
    "SELECT date, p10, p50, p90 FROM previsions WHERE bar = {b:String} ORDER BY date",
    parameters={"b": bar})

base_h = alt.Chart(hist).encode(x=alt.X("date:T", title=None))
courbe_hist = base_h.mark_line(color="#444").encode(y=alt.Y("clients:Q", title="clients"))
base_p = alt.Chart(prev).encode(x="date:T")
bande = base_p.mark_area(opacity=0.25, color="#e8743b").encode(y="p10:Q", y2="p90:Q")
mediane = base_p.mark_line(color="#e8743b", strokeDash=[4, 3]).encode(y="p50:Q")
st.altair_chart((bande + courbe_hist + mediane).properties(height=320), width="stretch")
st.caption("Gris : réel. Orange pointillé : prévision médiane (p50). Bande : intervalle p10 à p90.")

with st.expander("Tableau des prévisions"):
    t = prev.copy()
    t["serveurs (p50)"] = (t["p50"] / config.CLIENTS_PAR_SERVEUR).apply(lambda x: max(config.MIN_SERVEURS, -(-x // 1))).astype(int)
    t["serveurs (p90)"] = (t["p90"] / config.CLIENTS_PAR_SERVEUR).apply(lambda x: max(config.MIN_SERVEURS, -(-x // 1))).astype(int)
    st.dataframe(t.round(0), hide_index=True, width="stretch")

# ------------------------------------------------ 2. backtest
st.header("Backtest sur la dernière année")
bt = ch.query_df("""
    SELECT bar,
           round(avg(abs(reel - p50) / echelle), 3)         AS mase_timestral,
           round(avg(abs(reel - naive) / echelle), 3)       AS mase_naive,
           round(100 * avg(reel >= p10 AND reel <= p90), 1) AS couverture_pct,
           uniqExact(origine)                               AS origines
    FROM backtest GROUP BY bar ORDER BY bar""")
ligne = bt[bt["bar"] == bar]
if not ligne.empty:
    c1, c2, c3 = st.columns(3)
    c1.metric("MASE Timestral", ligne["mase_timestral"].iloc[0])
    c2.metric("MASE naïve (semaine précédente)", ligne["mase_naive"].iloc[0])
    c3.metric("Couverture p10–p90", f"{ligne['couverture_pct'].iloc[0]} %", help="Cible : environ 80 %")
st.dataframe(bt, hide_index=True, width="stretch")
st.caption("MASE < 1 : meilleur que la baseline naïve. Prévisions faites sans voir le futur, à 12 dates d'origine.")

# ------------------------------------------------ 3. agent
st.header("Agent")
if st.button(f"Lancer l'agent pour {bar}", type="primary"):
    import agent    # importé ici : se connecte à Mistral seulement au clic
    with st.spinner("L'agent analyse les prévisions..."):
        try:
            reponse = agent.lancer_agent(bar)
            st.markdown(reponse)
        except Exception as e:
            st.error(f"Erreur pendant le run : {e}")
        finally:
            get_client().flush()

# ------------------------------------------------ 4. validation humaine
st.header("Propositions à valider")
attente = valider.propositions_en_attente(bar)
if attente.empty:
    st.info("Aucune proposition en attente pour ce bar.")
for _, p in attente.iterrows():
    with st.container(border=True):
        c1, c2, c3 = st.columns([5, 1, 1])
        c1.markdown(f"**{p['date']}** : {p['nb_serveurs']} serveurs  \n{p['justification']}")
        if c2.button("Valider", key=f"v{p['id']}"):
            valider.decider(p.to_dict(), "validee")
            get_client().flush()
            st.rerun()
        if c3.button("Refuser", key=f"r{p['id']}"):
            valider.decider(p.to_dict(), "refusee")
            get_client().flush()
            st.rerun()

with st.expander("Historique des décisions"):
    st.dataframe(ch.query_df(
        "SELECT date, nb_serveurs, statut, decide_le, justification FROM propositions "
        "WHERE bar = {b:String} AND statut != 'en_attente_validation' ORDER BY date",
        parameters={"b": bar}), hide_index=True, width="stretch")
