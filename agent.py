"""Agent de staffing : lit les prévisions, raisonne, et PROPOSE un planning.
Rien n'est appliqué sans validation du manager (voir valider.py)."""
import json
import os
import re
import sys
import uuid

import pandas as pd

import config                                   # charge le .env avant Langfuse
from langfuse import get_client, observe
from mistralai.client import Mistral

mistral = Mistral(api_key=os.environ["MISTRAL_API_KEY"])
ch = config.clickhouse()

# ---------------------------------------------------------------- tables

ch.command("""
    CREATE TABLE IF NOT EXISTS propositions (
        id            UUID,
        cree_le       DateTime,
        bar           LowCardinality(String),
        date          Date,
        nb_serveurs   UInt8,
        justification String,
        statut        LowCardinality(String),   -- en_attente_validation / validee / refusee
        decide_le     Nullable(DateTime),
        trace_id      String                    -- lien vers la trace Langfuse du run
    ) ENGINE = MergeTree ORDER BY (bar, date, id)
""")

# ---------------------------------------------------------------- outils

@observe(name="lire_previsions", as_type="tool")
def lire_previsions(bar):
    df = ch.query_df(
        "SELECT date, round(p10) AS p10, round(p50) AS p50, round(p90) AS p90 "
        "FROM previsions WHERE bar = {bar:String} ORDER BY date",
        parameters={"bar": bar},            # paramètre lié : pas d'injection SQL possible
    )
    if df.empty:
        return f"Aucune prévision pour '{bar}'. Bars connus : {config.BARS}"
    jours = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
    df["jour"] = [jours[d] for d in pd.to_datetime(df["date"]).dt.weekday]
    df["date"] = df["date"].astype(str)
    return df.to_json(orient="records", force_ascii=False)


MOTS_INTERDITS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|rename|attach|detach|"
    r"grant|revoke|kill|optimize|system|set|into)\b", re.IGNORECASE)


@observe(name="requete_sql", as_type="tool")
def requete_sql(sql, limite=100):
    sql = sql.strip().rstrip(";")
    if ";" in sql:
        return "Refusé : une seule requête à la fois."
    if not re.match(r"^(select|with)\b", sql, re.IGNORECASE):
        return "Refusé : seules les requêtes SELECT sont autorisées."
    if MOTS_INTERDITS.search(sql):
        return "Refusé : la requête contient un mot-clé d'écriture."
    # LIMIT forcé en enveloppant la requête, et readonly=1 côté serveur en filet de sécurité
    try:
        df = ch.query_df(f"SELECT * FROM ({sql}) LIMIT {limite}", settings={"readonly": 1})
    except Exception as e:
        return f"Erreur SQL : {e}"
    return df.astype(str).to_json(orient="records", force_ascii=False)


@observe(name="proposer_planning", as_type="tool")
def proposer_planning(bar, date, nb_serveurs, justification):
    nb_serveurs = int(nb_serveurs)
    if bar not in config.BARS:
        return f"Refusé : bar inconnu. Bars connus : {config.BARS}"
    if nb_serveurs < config.MIN_SERVEURS:
        return f"Refusé : minimum {config.MIN_SERVEURS} serveurs."
    ligne = pd.DataFrame([{
        "id": uuid.uuid4(), "cree_le": pd.Timestamp.now().floor("s"),
        "bar": bar, "date": pd.to_datetime(date).date(), "nb_serveurs": nb_serveurs,
        "justification": justification, "statut": "en_attente_validation",
        "decide_le": None, "trace_id": get_client().get_current_trace_id() or "",
    }])
    ch.insert_df("propositions", ligne)
    return f"Proposition enregistrée ({bar}, {date}, {nb_serveurs} serveurs), en attente de validation."


OUTILS = {"lire_previsions": lire_previsions, "requete_sql": requete_sql,
          "proposer_planning": proposer_planning}

# Description des outils pour Mistral (format JSON Schema)
SCHEMA_OUTILS = [
    {"type": "function", "function": {
        "name": "lire_previsions",
        "description": "Prévisions de clients (p10, p50, p90) pour les 14 prochains soirs d'un bar.",
        "parameters": {"type": "object", "properties": {
            "bar": {"type": "string", "enum": config.BARS}}, "required": ["bar"]}}},
    {"type": "function", "function": {
        "name": "requete_sql",
        "description": ("Requête SELECT en lecture seule sur ClickHouse. Tables : "
                        "frequentation(bar, date, clients, evenement), "
                        "previsions(bar, date, p10, p50, p90, cree_le), "
                        "backtest(origine, bar, date, horizon, reel, p10, p50, p90, naive, echelle)."),
        "parameters": {"type": "object", "properties": {
            "sql": {"type": "string"}}, "required": ["sql"]}}},
    {"type": "function", "function": {
        "name": "proposer_planning",
        "description": "Enregistre une proposition de nombre de serveurs pour un soir. Elle devra être validée par le manager.",
        "parameters": {"type": "object", "properties": {
            "bar": {"type": "string", "enum": config.BARS},
            "date": {"type": "string", "description": "AAAA-MM-JJ"},
            "nb_serveurs": {"type": "integer"},
            "justification": {"type": "string", "description": "Une ou deux phrases."}},
            "required": ["bar", "date", "nb_serveurs", "justification"]}}},
]

CONSIGNES = f"""Tu es l'assistant de planification d'un bar. Ton rôle : proposer le nombre de serveurs
pour chacun des {config.HORIZON} prochains soirs.

Règles :
- 1 serveur pour environ {config.CLIENTS_PAR_SERVEUR} clients, arrondi au supérieur, minimum {config.MIN_SERVEURS}.
- Par défaut, base-toi sur p50.
- Un soir est "à risque" quand l'écart entre p90 et p50 est important, ou que c'est un vendredi, un samedi,
  un jour férié ou une veille de férié. Ces soirs-là, base-toi sur p90 pour ne pas être en sous-effectif.
- Tu peux utiliser requete_sql pour vérifier un point dans l'historique (ex. les mêmes soirs l'an dernier).
- Appelle proposer_planning une fois par soir, avec une justification courte qui cite les chiffres utilisés.
- Tu ne décides rien : le manager valide chaque proposition.
Termine par un récapitulatif en français sous forme de tableau."""

# ---------------------------------------------------------------- boucle de l'agent

@observe(name="appel_mistral", as_type="generation")
def appeler_mistral(messages):
    rep = mistral.chat.complete(model=config.MISTRAL_MODEL, messages=messages,
                                tools=SCHEMA_OUTILS, tool_choice="auto")
    msg = rep.choices[0].message
    get_client().update_current_generation(
        model=config.MISTRAL_MODEL, input=messages,
        output={"content": msg.content,
                "tool_calls": [t.function.name for t in (msg.tool_calls or [])]},
        usage_details={"input": rep.usage.prompt_tokens, "output": rep.usage.completion_tokens},
    )
    return msg


@observe(name="run_agent_staffing", as_type="agent")
def lancer_agent(bar, max_tours=25):
    messages = [{"role": "system", "content": CONSIGNES},
                {"role": "user", "content": f"Prépare le planning des serveurs pour {bar}."}]
    for _ in range(max_tours):
        msg = appeler_mistral(messages)
        if not msg.tool_calls:                       # plus d'outil demandé : réponse finale
            return msg.content
        # On garde la demande d'outils dans l'historique de la conversation
        messages.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [{"id": t.id, "type": "function",
                                         "function": {"name": t.function.name,
                                                      "arguments": t.function.arguments}}
                                        for t in msg.tool_calls]})
        for t in msg.tool_calls:
            args = t.function.arguments
            args = json.loads(args) if isinstance(args, str) else args
            print(f"  -> {t.function.name}({', '.join(f'{k}={v}' for k, v in args.items() if k != 'justification')})")
            try:
                resultat = OUTILS[t.function.name](**args)
            except Exception as e:
                resultat = f"Erreur : {e}"
            messages.append({"role": "tool", "name": t.function.name,
                             "content": str(resultat), "tool_call_id": t.id})
    return "Arrêt : nombre maximal de tours atteint."


if __name__ == "__main__":
    bar = sys.argv[1] if len(sys.argv) > 1 else config.BARS[0]
    print(f"Agent lancé pour {bar} (modèle {config.MISTRAL_MODEL})\n")
    print("\n" + lancer_agent(bar))
    get_client().flush()
