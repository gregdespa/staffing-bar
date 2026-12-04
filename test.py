import os

# 1. Lire le fichier .env
for ligne in open(".env"):
    if "=" in ligne and not ligne.startswith("#"):
        k, v = ligne.strip().split("=", 1)
        os.environ[k] = v

def etape(nom, fn):
    try:
        print(f"✅ {nom} : {fn()}")
    except Exception as e:
        print(f"❌ {nom} : {type(e).__name__} - {e}")

# 2. Mistral : on pose une question au modèle
def test_mistral():
    from mistralai.client import Mistral
    client = Mistral(api_key=os.environ["MISTRAL_API_KEY"])
    rep = client.chat.complete(model="mistral-small-latest",
        messages=[{"role": "user", "content": "Dis bonjour en 3 mots."}])
    return rep.choices[0].message.content

# 3. Langfuse : on vérifie les clés et on envoie une trace de test
def test_langfuse():
    from langfuse import get_client, observe
    lf = get_client()
    if not lf.auth_check():
        raise Exception("clés refusées")
    @observe(name="test-setup")
    def bonjour():
        return "trace envoyée"
    r = bonjour()
    lf.flush()
    return r + " (regarde l'onglet Traces sur cloud.langfuse.com)"

# 4. ClickHouse : on se connecte et on fait une requête
def test_clickhouse():
    import clickhouse_connect
    c = clickhouse_connect.get_client(host=os.environ["CLICKHOUSE_HOST"],
        username="default", password=os.environ["CLICKHOUSE_PASSWORD"], secure=True)
    return "version " + c.query("SELECT version()").result_rows[0][0]

# 5. Timestral : télécharge le modèle (une seule fois) et fait une prévision
def test_timestral():
    import numpy as np
    from timestral import TimestralForecaster
    f = TimestralForecaster.from_pretrained("mistralai/Timestral-28M")
    jours = np.arange(200)
    serie = 100 + 10 * np.sin(jours * 2 * np.pi / 7)   # un motif qui se répète chaque semaine
    prev = f.forecast(serie, prediction_length=7)
    return "prévision des 7 prochains jours : " + str(np.round(prev.median.ravel(), 1))

etape("Mistral", test_mistral)
etape("Langfuse", test_langfuse)
etape("ClickHouse", test_clickhouse)
etape("Timestral", test_timestral)
