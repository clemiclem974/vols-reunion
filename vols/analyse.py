"""Transforme l'historique en réponses : prix habituel, baisses, quand partir, quel site."""
from collections import defaultdict
from datetime import date, timedelta
from statistics import median

DELAIS = [(0, 30, "moins d'un mois"), (31, 60, "1 à 2 mois"), (61, 90, "2 à 3 mois"),
          (91, 150, "3 à 5 mois"), (151, 999, "plus de 5 mois")]


def _j(t):
    return date.fromisoformat(t)


def resume(cfg, offres, vendeurs, histos, aujourdhui, etat):
    sorties = []
    for d in cfg["destinations"]:
        for duree in cfg["durees_jours"]:
            lignes = [o for o in offres if o["dest"] == d["code"] and int(o["duree"]) == duree]
            sorties.append({"code": d["code"], "nom": d["nom"], "duree": duree,
                            **_trajet(cfg, lignes, vendeurs, histos, aujourdhui)})
    return {"maj": aujourdhui.isoformat(), "etat": etat, "seuil": cfg["baisse_nette_pct"],
            "min_jours": cfg["historique_min_jours"], "devise": cfg["devise"], "validite": VALIDITE["google"],
            "trajets": sorties, "sites": sites(vendeurs), "comparaisons": dernieres(cfg, vendeurs)}


# Âge maximal d'un prix affiché. Google vérifie chaque mois et durée tous les 22 jours environ.
VALIDITE = {"google": 24, "aviasales": 1}


def _habituel(cfg, points, jour):
    """Médiane des 60 jours qui précèdent, si l'historique suffit."""
    passe = [p for j, p in points if jour - timedelta(days=60) <= _j(j) < jour]
    return median(passe) if len(passe) >= cfg["historique_min_jours"] else None


def _trajet(cfg, lignes, vendeurs, histos, auj):
    # Pour un même voyage, seul le dernier relevé compte.
    par_voyage = {}
    for o in sorted(lignes, key=lambda o: o["jour"]):
        if _j(o["jour"]) >= auj - timedelta(days=VALIDITE[o["source"]]) and _j(o["depart"]) >= auj:
            par_voyage[(o["source"], o["depart"], o["retour"])] = dict(o)
    recentes = sorted(par_voyage.values(), key=lambda o: float(o["prix"]))

    minis = defaultdict(lambda: float("inf"))
    for o in lignes:
        if o["source"] == "aviasales":
            minis[o["jour"]] = min(minis[o["jour"]], float(o["prix"]))
    tous = sorted(minis.items())

    # Chaque voyage est comparé à son propre passé, jamais à d'autres dates.
    alertes = []
    for o in recentes:
        jour = _j(o["jour"])
        points = tous if o["source"] == "aviasales" else histos.get(f'{o["dest"]}|{o["depart"]}|{o["retour"]}', [])
        o["courbe"], o["habituel"] = points[-180:], _habituel(cfg, points, jour)
        o["ecart"] = round(100 * (float(o["prix"]) / o["habituel"] - 1)) if o["habituel"] else None
        o["bagage"] = next((v["bagage"] for v in reversed(vendeurs) if o["vendeur"] and
                            all(v[c] == o[c] for c in ("jour", "dest", "depart", "retour", "vendeur"))), "")
        o["repere"] = "passe"
        if o["ecart"] is None and o.get("habituel_bas"):
            # En attendant assez de relevés : la fourchette habituelle donnée par Google.
            bas, prix = float(o["habituel_bas"]), float(o["prix"])
            haut = float(o["habituel_haut"]) if o.get("habituel_haut") else None
            o["repere"], o["fourchette"] = "google", [bas, haut]
            o["ecart"] = round(100 * (prix / bas - 1)) if prix < bas else round(100 * (prix / haut - 1)) if haut and prix > haut else 0 if haut else None
        if o["ecart"] is not None and o["ecart"] <= -cfg["baisse_nette_pct"] and jour >= auj - timedelta(days=2):
            alertes.append({k: o[k] for k in ("depart", "retour", "prix", "ecart", "repere")})
    mois = {}
    for o in recentes:
        mois.setdefault(o["depart"][:7], float(o["prix"]))
    series = [(o["depart"][:7], _j(o["depart"]), _j(o["jour"]), float(o["prix"]))
              for o in lignes if o["source"] == "aviasales"] if len(tous) >= 90 else []
    for o in lignes:
        cle = f'{o["dest"]}|{o["depart"]}|{o["retour"]}'
        if o["source"] == "google" and len(histos.get(cle, [])) >= 90:
            series += [(cle, _j(o["depart"]), _j(j), float(p)) for j, p in histos[cle]]
    for o in recentes[1:]:
        o.pop("courbe")
    return {"meilleure": recentes[0] if recentes else None,
            "alerte": min(alertes, key=lambda a: a["ecart"]) if alertes else None,
            "mois": sorted(mois.items()), "delais": _delais(set(series))}


def _delais(series):
    """Prix selon l'avance à la réservation, comparé à la médiane du même voyage."""
    groupes, indices = defaultdict(list), defaultdict(list)
    for cle, _, _, prix in series:
        groupes[cle].append(prix)
    for cle, depart, jour, prix in series:
        nom = next((n for a, b, n in DELAIS if a <= (depart - jour).days <= b), None)
        if nom:
            indices[nom].append(prix / median(groupes[cle]))
    return [[n, round(100 * (median(indices[n]) - 1))] for *_, n in DELAIS if len(indices[n]) >= 14]


def _groupes(vendeurs):
    g = defaultdict(list)
    for v in vendeurs:
        g[(v["jour"], v["dest"], v["depart"], v["retour"])].append(v)
    return g


def sites(vendeurs):
    """Classement équitable : seulement entre sites vendant le même vol, le même jour."""
    stats = defaultdict(lambda: {"vu": 0, "gagne": 0, "ecarts": [], "type": ""})
    for lignes in _groupes(vendeurs).values():
        if len(lignes) < 2:
            continue
        bas = min(float(v["prix"]) for v in lignes)
        for v in lignes:
            s = stats[v["vendeur"]]
            s["vu"] += 1
            s["type"] = v["type"]
            s["gagne"] += float(v["prix"]) == bas
            s["ecarts"].append(100 * (float(v["prix"]) / bas - 1))
    res = [{"nom": n, "type": s["type"], "vu": s["vu"], "gagne": s["gagne"],
            "surcout": round(median(s["ecarts"]), 1)} for n, s in stats.items()]
    return sorted(res, key=lambda r: (-r["gagne"], r["surcout"]))


def dernieres(cfg, vendeurs):
    noms = {d["code"]: d["nom"] for d in cfg["destinations"]}
    par_dest = {}
    for (jour, dest, dep, ret), lignes in sorted(_groupes(vendeurs).items()):
        par_dest[dest] = {"jour": jour, "nom": noms.get(dest, dest), "depart": dep, "retour": ret,
                          "offres": sorted(({k: v[k] for k in ("vendeur", "type", "prix", "bagage")}
                                            for v in lignes), key=lambda v: float(v["prix"]))}
    return list(par_dest.values())
