"""Backtest : on se replace à plusieurs dates du passé, on prévoit sans voir la suite,
puis on compare au réel. Timestral contre la baseline saisonnière naïve."""
from datetime import timedelta

import numpy as np
import pandas as pd

import config
from forecast import lire_historique, prevoir

H = config.HORIZON
NB_ORIGINES = 12          # une date d'origine toutes les 4 semaines sur la dernière année


def main():
    ch = config.clickhouse()
    hist = lire_historique(ch)
    dates = list(hist.columns)
    valeurs = hist.to_numpy(dtype=float)              # (B, T)

    # Dates d'origine : la dernière laisse 14 jours de réel après elle
    derniere = len(dates) - 1 - H
    origines = [derniere - 28 * k for k in range(NB_ORIGINES)][::-1]

    lignes = []
    for o in origines:
        # ANTI-FUITE : le modèle ne reçoit que les colonnes 0..o (jusqu'à la date d'origine)
        contexte = valeurs[:, : o + 1]
        _, p10, p50, p90 = prevoir(contexte, dates[: o + 1])
        reel = valeurs[:, o + 1 : o + 1 + H]

        for i, bar in enumerate(hist.index):
            serie = contexte[i]
            # Échelle du MASE : erreur moyenne de la naïve "semaine précédente" sur le passé seul
            echelle = np.nanmean(np.abs(serie[7:] - serie[:-7]))
            for h in range(H):
                # Naïve saisonnière : même jour de la dernière semaine connue à l'origine
                naive = serie[o - 6 + (h % 7)]
                lignes.append((dates[o], bar, dates[o + 1 + h], h + 1, reel[i, h],
                               p10[i, h], p50[i, h], p90[i, h], naive, echelle))
        print(f"origine {dates[o]} : ok")

    df = pd.DataFrame(lignes, columns=["origine", "bar", "date", "horizon", "reel",
                                       "p10", "p50", "p90", "naive", "echelle"])
    ch.command("DROP TABLE IF EXISTS backtest")
    ch.command("""
        CREATE TABLE backtest (
            origine Date, bar LowCardinality(String), date Date, horizon UInt8,
            reel Float32, p10 Float32, p50 Float32, p90 Float32,
            naive Float32, echelle Float32
        ) ENGINE = MergeTree ORDER BY (bar, origine, date)
    """)
    ch.insert_df("backtest", df)

    # Les métriques sont calculées directement en SQL dans ClickHouse
    resume = ch.query_df("""
        SELECT bar,
               round(avg(abs(reel - p50) / echelle), 3)            AS mase_timestral,
               round(avg(abs(reel - naive) / echelle), 3)          AS mase_naive,
               round(100 * avg(reel >= p10 AND reel <= p90), 1)    AS couverture_p10_p90
        FROM backtest GROUP BY bar
        UNION ALL
        SELECT 'TOTAL',
               round(avg(abs(reel - p50) / echelle), 3),
               round(avg(abs(reel - naive) / echelle), 3),
               round(100 * avg(reel >= p10 AND reel <= p90), 1)
        FROM backtest
    """)
    print(f"\n{len(origines)} origines x {len(hist.index)} bars x {H} jours = {len(df)} prévisions comparées au réel\n")
    print(resume.to_string(index=False))
    print("\nMASE < 1 : meilleur que la naïve. Plus c'est bas, mieux c'est.")
    print("Couverture : idéalement proche de 80 % (intervalle p10-p90).")


if __name__ == "__main__":
    main()
