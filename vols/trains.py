"""Correspondances en train jusqu'à Strasbourg, d'après les données ouvertes de la SNCF.

Les horaires sont réels. Les prix sont la fourchette officielle du trajet, pas le prix du jour :
la SNCF ne publie pas ce dernier.
"""
import csv
import io
import json
import re
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta

from .sources import ErreurSource

HORAIRES = "https://eu.ftp.opendatasoft.com/sncf/plandata/Export_OpenData_SNCF_GTFS_NewTripId.zip"
TARIFS = "https://ressources.data.sncf.com/api/explore/v2.1/catalog/datasets/tarifs-tgv-inoui-ouigo/records"


def _telecharger(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "suivi-vols/1.0"}), timeout=90) as r:
            return r.read()
    except OSError as e:
        raise ErreurSource(f"lecture impossible ({type(e).__name__})") from None


def tarifs(gare, arrivee):
    """{transporteur: [min, max]} en 2de classe, plein tarif, dans un sens ou l'autre."""
    sens = lambda a, b: f'(gare_origine_code_uic="{a}" and gare_destination_code_uic="{b}")'
    brut = _telecharger(TARIFS + "?" + urllib.parse.urlencode({
        "limit": 20, "where": f'({sens(gare, arrivee)} or {sens(arrivee, gare)}) '
                              'and profil_tarifaire="Tarif Normal" and classe="2"'}))
    try:
        res = {}
        for r in json.loads(brut)["results"]:
            bas, haut = float(r["prix_minimum"]), float(r["prix_maximum"])
            a = res.get(r["transporteur"], [bas, haut])
            res[r["transporteur"]] = [min(a[0], bas), max(a[1], haut)]
        return res
    except (KeyError, TypeError, ValueError):
        raise ErreurSource("format des tarifs inattendu") from None


def _minutes(h):
    a, b = h.split(":")[:2]
    return int(a) * 60 + int(b)


class Horaires:
    """Trains directs entre les gares demandées et la gare d'arrivée, dans les deux sens."""

    def __init__(self, gares, arrivee, brut=None):
        self.trains = {}
        utiles = set(gares) | {arrivee}
        try:
            z = zipfile.ZipFile(io.BytesIO(brut or _telecharger(HORAIRES)))
            lire = lambda n: csv.DictReader(io.TextIOWrapper(z.open(n), "utf-8-sig"))
            passages = {}
            for r in lire("stop_times.txt"):
                code = r["stop_id"].rsplit("-", 1)[-1]
                if code in utiles:
                    passages.setdefault(r["trip_id"], []).append((int(r["stop_sequence"]), code, r))
            passages = {t: sorted(v, key=lambda x: x[0]) for t, v in passages.items() if len({x[1] for x in v}) > 1}
            infos = {r["trip_id"]: r for r in lire("trips.txt") if r["trip_id"] in passages}
            jours = {}
            services = {r["service_id"] for r in infos.values()}
            self.fin = ""
            for r in lire("calendar_dates.txt"):
                self.fin = max(self.fin, r["date"])
                if r["exception_type"] == "1" and r["service_id"] in services:
                    jours.setdefault(r["service_id"], []).append(r["date"])
        except (KeyError, ValueError, zipfile.BadZipFile) as e:
            raise ErreurSource(f"format des horaires inattendu ({type(e).__name__})") from None
        for t, v in passages.items():
            for i, (_, a, ra) in enumerate(v):
                for _, b, rb in v[i + 1:]:
                    if arrivee not in (a, b) or a == b:
                        continue
                    m = re.match(r"StopPoint:OCE(.+)-\d+$", ra["stop_id"])
                    genre = (m.group(1) if m else "Train").replace("Train TER", "TER")
                    for j in jours.get(infos[t]["service_id"], []):
                        jour = datetime.strptime(j, "%Y%m%d")
                        self.trains.setdefault((a, b), set()).add((
                            jour + timedelta(minutes=_minutes(ra["departure_time"])),
                            jour + timedelta(minutes=_minutes(rb["arrival_time"])),
                            genre, infos[t]["trip_headsign"]))

    def couvre(self, moment):
        return moment.strftime("%Y%m%d") <= self.fin

    def _format(self, t):
        return {"depart": t[0].strftime("%Y-%m-%d %H:%M"), "arrivee": t[1].strftime("%Y-%m-%d %H:%M"),
                "genre": t[2], "numero": t[3]}

    def apres(self, gare, arrivee, moment, n=3):
        """Les premiers arrivés à destination, parmi les trains partant dans les 24 heures."""
        ok = [t for t in self.trains.get((gare, arrivee), ()) if moment <= t[0] <= moment + timedelta(hours=24)]
        return [self._format(t) for t in sorted(ok, key=lambda t: (t[1], t[0]))[:n]]

    def avant(self, gare, depart, moment, n=3):
        """Les derniers trains arrivant à la gare avant ce moment."""
        ok = [t for t in self.trains.get((depart, gare), ()) if moment - timedelta(hours=24) <= t[1] <= moment]
        return [self._format(t) for t in sorted(ok, key=lambda t: (t[0], t[1]), reverse=True)[:n]]


def _instant(texte):
    try:
        return datetime.strptime(str(texte)[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def correspondances(cfg_train, horaires, prix, vol):
    """Options de train pour un vol, une par gare possible."""
    options = []
    arrivee, retour = _instant(vol.get("arrivee_heure")), _instant(vol.get("retour_heure"))
    ville = cfg_train["arrivee"]["gare"]
    for g in cfg_train["gares"].get(vol["dest"], []):
        marge = g["marge_min"].get(vol.get("arrivee_code") or "", g["marge_min"].get("*"))
        o = {"gare": g["nom"], "note": g.get("note", ""), "prix": prix.get(g["gare"], {}), "aller": [], "retour": [],
             "marge": marge, "publie": bool(horaires and arrivee and horaires.couvre(arrivee))}
        if horaires and arrivee and marge is not None and o["publie"]:
            o["aller"] = horaires.apres(g["gare"], ville, arrivee + timedelta(minutes=marge))
        if horaires and retour and horaires.couvre(retour):
            avance = g["marge_min"].get(vol.get("retour_code") or "", g["marge_min"].get("*"))
            if avance is not None:
                o["retour"] = horaires.avant(g["gare"], ville, retour - timedelta(minutes=avance + 60))
        options.append(o)
    return {"arrivee": vol.get("arrivee_heure") or "", "aeroport": vol.get("arrivee_code") or "",
            "ville": cfg_train["arrivee"]["nom"], "options": options}
