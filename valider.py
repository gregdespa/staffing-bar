"""Validation humaine : le manager valide ou refuse chaque proposition de l'agent."""
import config
from langfuse import get_client, observe

ch = config.clickhouse()


def propositions_en_attente(bar=None):
    """Propositions non encore décidées (toutes, ou celles d'un bar)."""
    filtre = "AND bar = {bar:String}" if bar else ""
    return ch.query_df(f"""
        SELECT id, bar, date, nb_serveurs, justification, trace_id
        FROM propositions
        WHERE statut = 'en_attente_validation' {filtre}
        ORDER BY bar, date
    """, parameters={"bar": bar} if bar else None)


@observe(name="decision_manager", as_type="span")
def decider(proposition, decision, commentaire=""):
    """decision : 'validee' ou 'refusee'. Met à jour ClickHouse et trace dans Langfuse."""
    assert decision in ("validee", "refusee")
    # Mise à jour de la ligne. mutations_sync=1 : on attend que ce soit appliqué.
    ch.command(
        "ALTER TABLE propositions UPDATE statut = {s:String}, decide_le = now() "
        "WHERE id = {id:UUID}",
        parameters={"s": decision, "id": str(proposition["id"])},
        settings={"mutations_sync": 1},
    )
    lf = get_client()
    lf.update_current_span(
        input={k: str(v) for k, v in proposition.items()},
        output={"decision": decision, "commentaire": commentaire},
    )
    # Score attaché à la trace du run de l'agent : visible directement sur ce run
    if proposition.get("trace_id"):
        lf.create_score(name="decision_manager", value=decision, data_type="CATEGORICAL",
                        trace_id=proposition["trace_id"], comment=commentaire or None)
    return decision


def main():
    df = propositions_en_attente()
    if df.empty:
        print("Aucune proposition en attente.")
        return
    print(f"{len(df)} proposition(s) en attente. Réponds v (valider), r (refuser), s (passer), q (quitter).\n")
    for _, p in df.iterrows():
        print(f"{p['bar']} | {p['date']} | {p['nb_serveurs']} serveurs")
        print(f"  {p['justification']}")
        rep = input("  Décision [v/r/s/q] : ").strip().lower()
        if rep == "q":
            break
        if rep not in ("v", "r"):
            continue
        commentaire = input("  Commentaire (optionnel) : ").strip()
        decider(p.to_dict(), "validee" if rep == "v" else "refusee", commentaire)
        print("  enregistré\n")
    get_client().flush()
    print(ch.query_df("SELECT statut, count() AS n FROM propositions GROUP BY statut").to_string(index=False))


if __name__ == "__main__":
    main()
