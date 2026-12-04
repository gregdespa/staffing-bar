# Staffing bar : prévoir, puis recommander

Un bar veut savoir combien de serveurs prévoir chaque soir des 14 prochains jours.

1. **Prévoir** la fréquentation avec Timestral (p10 / p50 / p90), à partir de l'historique stocké dans ClickHouse.
2. **Vérifier** la qualité de la prévision par backtest, contre une baseline naïve.
3. **Recommander** : un agent Mistral lit les prévisions et propose un nombre de serveurs par soir.
4. **Valider** : le manager accepte ou refuse chaque proposition. Rien n'est appliqué automatiquement.

Chaque run de l'agent et chaque décision du manager sont tracés dans Langfuse.

## Architecture

```
gen_data.py ──► ClickHouse: frequentation
                     │
forecast.py ◄────────┘  ──► ClickHouse: previsions
backtest.py ◄── frequentation ──► ClickHouse: backtest
agent.py    ◄── previsions (+ SELECT libres) ──► ClickHouse: propositions (en_attente_validation)
valider.py / app.py ──► propositions.statut = validee | refusee
                          └─► Langfuse: span decision_manager + score sur la trace du run
```

| fichier | rôle |
|---|---|
| `config.py` | lecture du `.env`, constantes (horizon, modèle, règle 1 serveur / 40 clients, min 2), client ClickHouse |
| `calendrier.py` | jours fériés français (Pâques calculé), vacances scolaires approximatives, week-end |
| `gen_data.py` | 3 ans de données simulées pour 3 bars |
| `forecast.py` | prévision Timestral avec covariables calendrier |
| `backtest.py` | évaluation sans fuite, MASE et couverture |
| `agent.py` | agent Mistral avec tool calling |
| `valider.py` | validation en ligne de commande |
| `app.py` | interface Streamlit |

## Installation

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # puis remplir les clés
```

`MISTRAL_MODEL` vaut `mistral-small-latest` par défaut ; mettre `mistral-large-latest` si le compte y a accès.

## Lancer chaque étape

```bash
python config.py              # vérifie la connexion ClickHouse
python gen_data.py            # crée et remplit la table frequentation
python forecast.py            # écrit les 14 jours de prévision dans previsions
python backtest.py            # 12 origines sur la dernière année, résultats dans backtest
python agent.py "Le Zinc"     # l'agent écrit ses propositions (en attente)
python valider.py             # le manager valide / refuse en CLI
streamlit run app.py          # interface de démo
```

Depuis l'interface, la barre latérale permet aussi de lancer les étapes une par une (générer les données, prévoir, backtest), avec la sortie de chaque commande affichée dans la page. Le bouton « Lancer l'agent » et les boutons Valider / Refuser couvrent le reste du parcours.

## Données

Fréquentation simulée, un soir = une ligne. Effets : jour de semaine (samedi ≈ 1,7 × jeudi), saison (pic en été), croissance de 5 % par an, vacances (×0,85), jours fériés (×1,25), soirs de match (×1,6, environ 2 par mois), bruit lognormal d'environ 10 %.

```sql
CREATE TABLE frequentation (
    bar       LowCardinality(String),
    date      Date,
    clients   UInt32,
    evenement LowCardinality(String)
) ENGINE = MergeTree ORDER BY (bar, date)
```

`ORDER BY (bar, date)` est l'ordre de tri sur disque et sert d'index : les requêtes filtrées par bar puis par période ne lisent que les blocs utiles.

## Prévision

Timestral-28M tourne en local sur CPU. Contexte : tout l'historique (environ 1 100 soirs). Covariables connues à l'avance, passées et futures : week-end, férié, vacances. Les matchs ne sont pas fournis au modèle : c'est la principale piste d'amélioration (calendrier sportif en covariable).

## Backtest

- 12 dates d'origine, une toutes les 4 semaines sur la dernière année.
- À chaque origine, le modèle ne reçoit que l'historique jusqu'à cette date ; on prévoit 14 jours et on compare au réel.
- Baseline : même jour de la semaine précédente (saisonnière naïve).
- MASE : erreur absolue moyenne divisée par l'erreur de la naïve à 7 jours sur l'historique d'entraînement.

Résultats actuels :

| bar | MASE Timestral | MASE naïve | couverture p10–p90 |
|---|---|---|---|
| La Taverne | 0,611 | 0,955 | 85,1 % |
| Le Comptoir | 0,637 | 1,072 | 82,7 % |
| Le Zinc | 0,602 | 1,007 | 82,1 % |

Timestral réduit l'erreur d'environ 40 % par rapport à la baseline, et l'intervalle p10–p90 est bien calibré (cible 80 %).

## Agent

Outils exposés à Mistral :

- `lire_previsions(bar)` : les 14 jours de prévision.
- `requete_sql(sql)` : SELECT uniquement. Refus de tout autre mot-clé, une seule requête, `LIMIT 100` forcé, `readonly=1` côté serveur.
- `proposer_planning(bar, date, nb_serveurs, justification)` : insère une ligne `en_attente_validation`. Refuse moins de 2 serveurs.

Règle : 1 serveur pour environ 40 clients, minimum 2. Base p50 ; p90 les soirs à risque (vendredi, samedi, férié, intervalle large), avec justification chiffrée.

Traçage Langfuse : une trace par run (`run_agent_staffing`), une generation par appel Mistral avec les tokens, un span par appel d'outil. La décision du manager crée un span `decision_manager` et un score sur la trace du run d'origine.

## Script de démo (3 minutes)

1. **Le problème (20 s)** : « Un bar doit fixer le nombre de serveurs chaque soir. Trop peu, on perd des clients ; trop, on paie pour rien. »
2. **La prévision (40 s)** : dans l'app, choisir *Le Zinc*. Montrer l'historique et la bande p10–p90 sur 14 jours ; les samedis ressortent nettement. Ouvrir le tableau : serveurs nécessaires selon p50 et p90.
3. **La décision de l'agent (40 s)** : cliquer sur *Lancer l'agent*. Lire une justification : « samedi, p90 = 575, soir à risque, 15 serveurs ».
4. **La validation (30 s)** : valider deux propositions, en refuser une. Rien n'est appliqué sans le manager.
5. **Le backtest (30 s)** : MASE 0,6 contre 1,0 pour la baseline, couverture 82 % pour une cible de 80 %, sur 12 dates passées sans fuite.
6. **Les traces (20 s)** : dans Langfuse, ouvrir le run : appels Mistral avec tokens, appels d'outils, et le score de décision du manager attaché au run.
