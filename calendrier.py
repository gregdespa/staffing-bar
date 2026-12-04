"""Calendrier français : jours fériés et vacances scolaires (approximation zone C).
Utilisé à la fois pour simuler les données et comme covariables de prévision."""
from datetime import date, timedelta


def paques(annee):
    """Date du dimanche de Pâques (algorithme grégorien classique)."""
    a, b, c = annee % 19, annee // 100, annee % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mois = (h + l - 7 * m + 114) // 31
    jour = (h + l - 7 * m + 114) % 31 + 1
    return date(annee, mois, jour)


def jours_feries(annee):
    """Les 11 jours fériés de métropole."""
    p = paques(annee)
    return {
        date(annee, 1, 1), date(annee, 5, 1), date(annee, 5, 8),
        date(annee, 7, 14), date(annee, 8, 15), date(annee, 11, 1),
        date(annee, 11, 11), date(annee, 12, 25),
        p + timedelta(days=1),    # lundi de Pâques
        p + timedelta(days=39),   # Ascension
        p + timedelta(days=50),   # lundi de Pentecôte
    }


def est_ferie(d):
    return d in jours_feries(d.year)


def est_vacances(d):
    """Vacances scolaires simplifiées (dates fixes approximatives)."""
    md = (d.month, d.day)
    return (
        (7, 6) <= md <= (8, 31)                        # été
        or md >= (12, 20) or md <= (1, 4)              # Noël
        or (2, 15) <= md <= (3, 2)                     # hiver
        or (4, 12) <= md <= (4, 28)                    # printemps
        or (10, 18) <= md <= (11, 3)                   # Toussaint
    )


def est_weekend(d):
    """Vendredi et samedi : les grosses soirées d'un bar."""
    return d.weekday() in (4, 5)
