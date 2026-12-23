"""Fausses réponses d'API, aux formats documentés par Travelpayouts et SerpApi."""
import random
from datetime import date, datetime, timedelta

BASE = {"MRU": 260, "TNR": 420, "JNB": 640, "BKK": 720, "SXB": 850}


def api(auj, facteur=1.0):
    def lire(url, p, entetes=None):
        if "travelpayouts" in url:
            d, m = p["destination"], date.fromisoformat(p["beginning_of_period"])
            r = random.Random(f"{d}{m}{auj}")
            s = 1 + (0.45 if m.month in (7, 8, 12) else 0.1 * (m.month % 4))
            data = []
            for jours in (14, 21, 5):
                dep = m + timedelta(days=r.randint(0, 27))
                data.append({"origin": "RUN", "destination": d, "depart_date": dep.isoformat(),
                             "return_date": (dep + timedelta(days=jours)).isoformat(), "number_of_changes": 0 if d == "MRU" else 1,
                             "value": round(BASE[d] * s * facteur * r.uniform(0.95, 1.15)), "gate": r.choice(["Agence A", "Agence B"])})
            return {"success": True, "data": data}
        prix = BASE[p["arrival_id"]] * 1.05 * facteur
        if p["arrival_id"] == "SXB" and date.fromisoformat(p["outbound_date"]).weekday() == 2:
            return {}
        if "booking_token" in p:
            def o(n, x, a=False, b=("1 free carry-on", "1st checked bag: 60")):
                return {"together": {"book_with": n, "price": round(prix * x), "airline": a, "baggage_prices": list(b)}}
            return {"booking_options": [o("Compagnie X", 1.04, True, ("1 free checked bag",)), o("Agence A", 1.0), o("Agence C", 1.09, b=())]}
        vol = {"flights": [{"airline": "Compagnie X"}], "price": round(prix)}
        vol["booking_token" if "departure_token" in p else "departure_token"] = "j"
        return {"best_flights": [vol], "price_insights": {"typical_price_range": [round(prix), round(prix * 1.4)], "price_history": [[int(datetime(2026, 1, 1, 12).timestamp()) + 86400 * ((auj - date(2026, 1, 1)).days - k), prix / facteur] for k in range(60, 0, -1)]}}
    return lire
