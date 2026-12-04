"""Prévision des 14 prochains soirs avec Timestral, à partir de l'historique ClickHouse."""
from datetime import timedelta

import numpy as np
import pandas as pd

import config
from calendrier import est_ferie, est_vacances, est_weekend

_modele = None


def modele():
    """Charge Timestral une seule fois (le premier appel prend quelques secondes)."""
    global _modele
    if _modele is None:
        from timestral import TimestralForecaster
        _modele = TimestralForecaster.from_pretrained(config.TIMESTRAL_MODEL)
    return _modele


def covariables(dates):
    """Matrice (3, nb_dates) : week-end, férié, vacances. Connues à l'avance."""
    return np.array([
        [est_weekend(d) for d in dates],
        [est_ferie(d) for d in dates],
        [est_vacances(d) for d in dates],
    ], dtype=np.float32)


def prevoir(series, dates_contexte, horizon=config.HORIZON):
    """series : tableau (B, T) d'historiques alignés sur dates_contexte (T dates).
    Renvoie les dates futures et trois tableaux (B, horizon) : p10, p50, p90."""
    B, T = series.shape
    dernier = dates_contexte[-1]
    dates_futures = [dernier + timedelta(days=k) for k in range(1, horizon + 1)]
    cov = covariables(list(dates_contexte) + dates_futures)        # (3, T+H)
    cov = np.repeat(cov[None], B, axis=0)                          # (B, 3, T+H)

    fc = modele().forecast(series.astype(np.float32), prediction_length=horizon,
                           known_covariates=cov)
    en_numpy = lambda t: np.asarray(t.detach().cpu()).reshape(B, horizon)
    return dates_futures, en_numpy(fc.quantile(0.1)), en_numpy(fc.median), en_numpy(fc.quantile(0.9))


def lire_historique(ch, jusqu_au=None):
    """Lit l'historique en SQL et le met en forme (une ligne par bar, une colonne par date)."""
    filtre = f"WHERE date <= '{jusqu_au}'" if jusqu_au else ""
    df = ch.query_df(f"SELECT bar, date, clients FROM frequentation {filtre} ORDER BY bar, date")
    df["date"] = pd.to_datetime(df["date"]).dt.date
    tableau = df.pivot(index="bar", columns="date", values="clients")  # NaN si soir manquant
    return tableau


def main():
    ch = config.clickhouse()
    hist = lire_historique(ch)
    print(f"Historique : {hist.shape[0]} bars x {hist.shape[1]} soirs")

    dates, p10, p50, p90 = prevoir(hist.to_numpy(dtype=float), list(hist.columns))

    lignes = []
    for i, bar in enumerate(hist.index):
        for j, d in enumerate(dates):
            lignes.append((bar, d, float(p10[i, j]), float(p50[i, j]), float(p90[i, j])))
    df = pd.DataFrame(lignes, columns=["bar", "date", "p10", "p50", "p90"])
    df["cree_le"] = pd.Timestamp.now().floor("s")

    ch.command("""
        CREATE TABLE IF NOT EXISTS previsions (
            bar LowCardinality(String), date Date,
            p10 Float32, p50 Float32, p90 Float32,
            cree_le DateTime
        ) ENGINE = MergeTree ORDER BY (bar, date)
    """)
    ch.command("TRUNCATE TABLE previsions")     # on garde uniquement la dernière prévision
    ch.insert_df("previsions", df)

    affichage = df.assign(jour=pd.to_datetime(df["date"]).dt.strftime("%a %d/%m"))
    for bar, g in affichage.groupby("bar"):
        print(f"\n{bar}")
        print(g[["jour", "p10", "p50", "p90"]].round(0).to_string(index=False))


if __name__ == "__main__":
    main()
