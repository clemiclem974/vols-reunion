"""Fausses réponses d'API, aux formats documentés par Travelpayouts et SerpApi."""
import io
import random
import zipfile
from datetime import date, datetime, timedelta

BASE = {"MRU": 260, "TNR": 420, "JNB": 640, "BKK": 720, "SXB": 850, "PAR": 700, "CDG,ORY": 700, "BSL": 760}
SANS_VOL = "BSL"


def api(auj, facteur=1.0, reste=250):
    def lire(url, p, entetes=None):
        if "account" in url:
            return {"total_searches_left": reste}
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
        if p["arrival_id"] == SANS_VOL and date.fromisoformat(p["outbound_date"]).weekday() == 2:
            return {}
        if "booking_token" in p:
            def o(n, x, a=False, b=("1 free carry-on", "1st checked bag: 60")):
                return {"together": {"book_with": n, "price": round(prix * x), "airline": a, "baggage_prices": list(b)}}
            return {"booking_options": [o("Compagnie X", 1.04, True, ("1 free checked bag",)), o("Agence A", 1.0), o("Agence C", 1.09, b=())]}
        vol = {"flights": [{"airline": "Compagnie X", "arrival_airport": {"id": p["arrival_id"][:3], "time": p["outbound_date"] + " 06:30"},
                            "departure_airport": {"id": p["arrival_id"][:3], "time": p["return_date"] + " 20:00"}}], "price": round(prix)}
        vol["booking_token" if "departure_token" in p else "departure_token"] = "j"
        return {"best_flights": [vol], "price_insights": {"typical_price_range": [round(prix), round(prix * 1.4)], "price_history": [[int(datetime(2026, 1, 1, 12).timestamp()) + 86400 * ((auj - date(2026, 1, 1)).days - k), prix / facteur] for k in range(60, 0, -1)]}}
    return lire


def telecharger(url):
    """Petits fichiers SNCF : un TGV par jour dans chaque sens, tout l'hiver 2027."""
    if "records" in url:
        if "87182139" in url:
            return b'{"results": []}'
        return b'{"results": [{"transporteur": "TGV INOUI", "prix_minimum": 25.5, "prix_maximum": 128.0}]}'
    t = io.BytesIO()
    with zipfile.ZipFile(t, "w") as z:
        p = "StopPoint:OCETGV INOUI-"
        z.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + "".join(
            f"{n},{a},{a},{p}{g},{i}\n" for n, v in {
                "tot": [("07:00:00", "87271494"), ("08:50:00", "87212027")], "bon": [("11:23:00", "87271494"), ("13:13:00", "87212027")],
                "nuit": [("23:30:00", "87113001"), ("25:20:00", "87212027")], "ret": [("12:00:00", "87212027"), ("13:50:00", "87271494")],
                "tard": [("16:00:00", "87212027"), ("17:50:00", "87271494")]}.items() for i, (a, g) in enumerate(v)))
        z.writestr("trips.txt", "trip_id,service_id,trip_headsign\n" + "".join(f"{n},s,{n}\n" for n in ("tot", "bon", "nuit", "ret", "tard")))
        z.writestr("calendar_dates.txt", "service_id,date,exception_type\n" + "".join(
            f"s,{(date(2026, 12, 1) + timedelta(days=i)):%Y%m%d},1\n" for i in range(180)))
    return t.getvalue()
