"""Lecture des deux sources de prix. Aucune clé n'apparaît dans les messages d'erreur."""
import gzip
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date


class ErreurSource(Exception):
    pass


def _lire(url, params, entetes=None):
    req = urllib.request.Request(
        url + "?" + urllib.parse.urlencode(params),
        headers={"Accept-Encoding": "gzip", "User-Agent": "suivi-vols/1.0", **(entetes or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            brut = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                brut = gzip.decompress(brut)
        return json.loads(brut)
    except urllib.error.HTTPError as e:
        raise ErreurSource(f"réponse HTTP {e.code}") from None
    except (OSError, ValueError) as e:
        raise ErreurSource(f"lecture impossible ({type(e).__name__})") from None


def _jour(texte):
    return date.fromisoformat(str(texte)[:10])


def aviasales(jeton, origine, dest, mois, devise):
    """Allers-retours trouvés ces 48 dernières heures, pour un mois de départ (AAAA-MM-01)."""
    rep = _lire(
        "https://api.travelpayouts.com/v2/prices/latest",
        {"origin": origine, "destination": dest, "currency": devise.lower(),
         "period_type": "month", "beginning_of_period": mois, "one_way": "false",
         "limit": 1000, "page": 1, "sorting": "price", "trip_class": 0,
         "show_to_affiliates": "true"},
        {"X-Access-Token": jeton},
    )
    if not isinstance(rep, dict) or not rep.get("success", True):
        raise ErreurSource("requête refusée")
    offres = []
    for o in rep.get("data") or []:
        try:
            offres.append({
                "depart": _jour(o["depart_date"]).isoformat(),
                "retour": _jour(o["return_date"]).isoformat(),
                "prix": float(o["value"]),
                "escales": o.get("number_of_changes"),
                "vendeur": o.get("gate") or "",
            })
        except (KeyError, TypeError, ValueError):
            continue
    return offres


class Google:
    """Google Flights à travers SerpApi. `utiliser` est appelé avant chaque recherche."""

    def __init__(self, cle, devise, utiliser):
        self.cle, self.devise, self.utiliser = cle, devise, utiliser

    def _appel(self, **params):
        self.utiliser()
        rep = _lire("https://serpapi.com/search.json", {
            "engine": "google_flights", "type": 1, "hl": "en", "gl": "fr",
            "currency": self.devise, "adults": 1, "sort_by": 2, "api_key": self.cle, **params})
        if rep.get("error"):
            if "returned any results" in rep["error"]:
                return {}
            raise ErreurSource("SerpApi signale une erreur")
        return rep

    def restantes(self):
        """Recherches encore disponibles d'après SerpApi (appel gratuit), ou None."""
        try:
            n = _lire("https://serpapi.com/account.json", {"api_key": self.cle}).get("total_searches_left")
            return int(n) if n is not None else None
        except (ErreurSource, TypeError, ValueError, AttributeError):
            return None

    @staticmethod
    def _vols(rep):
        vols = (rep.get("best_flights") or []) + (rep.get("other_flights") or [])
        return sorted((v for v in vols if v.get("price")), key=lambda v: v["price"])

    def chercher(self, origine, dest, depart, retour):
        """Meilleur aller-retour pour ces dates, ou None."""
        base = {"departure_id": origine, "arrival_id": dest,
                "outbound_date": depart, "return_date": retour}
        rep = self._appel(**base)
        vols = self._vols(rep)
        if not vols:
            return None
        v = vols[0]
        reperes = rep.get("price_insights") or {}
        return {
            "base": base, "jeton": v.get("departure_token"),
            "prix": float(v["price"]),
            "escales": max(0, len(v.get("flights") or [1]) - 1),
            "compagnies": sorted({f["airline"] for f in v.get("flights") or [] if f.get("airline")}),
            "arrivee": ((v.get("flights") or [{}])[-1].get("arrival_airport") or {}),
            "habituel": reperes.get("typical_price_range"),
            "historique": reperes.get("price_history") or [],
        }

    def vendeurs(self, trouve):
        """Prix de chaque site pour le même aller-retour (2 recherches)."""
        if not trouve.get("jeton"):
            return []
        retours = self._vols(self._appel(**trouve["base"], departure_token=trouve["jeton"]))
        choisi = next((v for v in retours if v.get("booking_token")), None)
        if not choisi:
            return []
        jeton = choisi["booking_token"]
        trouve["retour"] = (choisi.get("flights") or [{}])[0].get("departure_airport") or {}
        rep = self._appel(**trouve["base"], booking_token=jeton)
        communs = (rep.get("baggage_prices") or {}).get("together")
        sortie = {}
        for option in rep.get("booking_options") or []:
            o = option.get("together") or {}
            if option.get("separate_tickets") or not o.get("price") or not o.get("book_with"):
                continue
            ligne = {"vendeur": o["book_with"], "type": "compagnie" if o.get("airline") else "agence",
                     "prix": float(o["price"]), "bagage": bagage(o.get("baggage_prices") or communs)}
            ancien = sortie.get(ligne["vendeur"])
            if not ancien or ligne["prix"] < ancien["prix"]:
                sortie[ligne["vendeur"]] = ligne
        return sorted(sortie.values(), key=lambda x: x["prix"])


def bagage(lignes):
    """inclus / en supplément / inconnu, d'après les textes de Google."""
    for texte in lignes or []:
        t = str(texte).lower()
        if "checked bag" not in t:
            continue
        if re.search(r"\bnot? |unavailable", t):
            return "inconnu"
        if "free" in t or "included" in t:
            return "inclus"
        if re.search(r"\d", t.split("checked bag", 1)[1]):
            return "en supplément"
    return "inconnu"
