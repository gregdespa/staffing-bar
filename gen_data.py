"""Génère 3 ans de fréquentation simulée pour 3 bars et la charge dans ClickHouse."""
from datetime import date, timedelta

import numpy as np
import pandas as pd

import config
from calendrier import est_ferie, est_vacances

rng = np.random.default_rng(42)   # graine fixe : mêmes données à chaque lancement

# Taille "normale" de chaque bar (clients un jeudi ordinaire)
BASE = {"Le Comptoir": 180, "La Taverne": 120, "Le Zinc": 250}

# Effet jour de semaine : lundi=0 ... dimanche=6
EFFET_JOUR = [0.6, 0.7, 0.8, 1.0, 1.5, 1.7, 0.8]

FIN = date.today() - timedelta(days=1)      # dernier soir connu = hier
DEBUT = FIN - timedelta(days=3 * 365)


def jours_de_match():
    """Environ 2 soirs de match par mois, tirés au hasard (mardi, mercredi ou samedi)."""
    jours = pd.date_range(DEBUT, FIN).date
    candidats = [d for d in jours if d.weekday() in (1, 2, 5)]
    n = int(len(jours) / 365 * 24)
    return set(rng.choice(candidats, size=n, replace=False))


def simuler():
    matchs = jours_de_match()
    lignes = []
    for bar, base in BASE.items():
        for i, d in enumerate(pd.date_range(DEBUT, FIN).date):
            x = base * EFFET_JOUR[d.weekday()]
            # Saison : pic en été (terrasse), creux en hiver
            x *= 1 + 0.15 * np.cos(2 * np.pi * (d.timetuple().tm_yday - 200) / 365)
            # Légère croissance du bar : +5 % par an
            x *= 1 + 0.05 * i / 365
            evenement = ""
            if est_vacances(d):
                x *= 0.85            # les habitués partent
            if est_ferie(d):
                x *= 1.25
                evenement = "ferie"
            if d in matchs:
                x *= 1.6
                evenement = "match"
            x *= rng.lognormal(0, 0.10)   # bruit : ±10 % environ
            lignes.append((bar, d, int(round(x)), evenement))
    return pd.DataFrame(lignes, columns=["bar", "date", "clients", "evenement"])


def charger(df):
    ch = config.clickhouse()
    ch.command("DROP TABLE IF EXISTS frequentation")
    ch.command("""
        CREATE TABLE frequentation (
            bar       LowCardinality(String),  -- peu de valeurs distinctes : stockage compact
            date      Date,
            clients   UInt32,
            evenement LowCardinality(String)   -- '', 'ferie' ou 'match'
        )
        ENGINE = MergeTree
        ORDER BY (bar, date)
    """)
    ch.insert_df("frequentation", df)
    print(ch.query_df("""
        SELECT bar, count() AS nb_soirs, min(date) AS debut, max(date) AS fin,
               round(avg(clients)) AS moyenne, max(clients) AS record
        FROM frequentation GROUP BY bar ORDER BY bar
    """).to_string(index=False))


if __name__ == "__main__":
    df = simuler()
    print(f"{len(df)} lignes simulées, envoi vers ClickHouse...")
    charger(df)
