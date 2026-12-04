"""Configuration commune : lecture du .env et constantes du projet."""
import os
from pathlib import Path

# Lecture du .env sans dépendance externe : une ligne = CLE=valeur
DOSSIER = Path(__file__).parent
_env = DOSSIER / ".env"
for ligne in _env.read_text().splitlines():
    ligne = ligne.strip()
    if ligne and not ligne.startswith("#") and "=" in ligne:
        cle, valeur = ligne.split("=", 1)
        os.environ.setdefault(cle.strip(), valeur.strip().strip('"').strip("'"))

# Constantes du projet
HORIZON = 14                      # nombre de jours à prévoir
MISTRAL_MODEL = os.environ.get("MISTRAL_MODEL", "mistral-small-latest")
TIMESTRAL_MODEL = "mistralai/Timestral-28M"
BARS = ["Le Comptoir", "La Taverne", "Le Zinc"]
CLIENTS_PAR_SERVEUR = 40          # règle métier : 1 serveur pour ~40 clients
MIN_SERVEURS = 2


def clickhouse():
    """Renvoie un client ClickHouse prêt à l'emploi."""
    import clickhouse_connect
    return clickhouse_connect.get_client(
        host=os.environ["CLICKHOUSE_HOST"],
        username="default",
        password=os.environ["CLICKHOUSE_PASSWORD"],
        secure=True,
    )


if __name__ == "__main__":
    print("Modèle Mistral :", MISTRAL_MODEL)
    print("Horizon :", HORIZON, "jours")
    print("ClickHouse :", clickhouse().query("SELECT version()").result_rows[0][0])
