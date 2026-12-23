"""Transforme l'historique en réponses : prix habituel, baisses, quand partir, quel site."""
from collections import defaultdict
from datetime import date, timedelta
from statistics import median

DELAIS = [(0, 30, "moins d'un mois"), (31, 60, "1 à 2 mois"), (61, 90, "2 à 3 mois"),
          (91, 150, "3 à 5 mois"), (151, 999, "plus de 5 mois")]


def _j(t):
    return date.fromisoformat(t)


def resume(cfg, offres, vendeurs, aujourdhui, etat):
    """Les prix de Google portent sur une seule date de voyage : ils ne servent pas à
    calculer le prix habituel, pour ne pas mélanger des voyages différents."""
    sorties = []
    for d in cfg["destinations"]:
        for duree in cfg["durees_jours"]:
            lignes = [o for o in offres if o["dest"] == d["code"] and int(o["duree"]) == duree]
            sorties.append({"code": d["code"], "nom": d["nom"], "duree": duree,
                            **_trajet(cfg, lignes, aujourdhui)})
    return {"maj": aujourdhui.isoformat(), "etat": etat, "seuil": cfg["baisse_nette_pct"],
            "min_jours": cfg["historique_min_jours"], "devise": cfg["devise"],
            "trajets": sorties, "sites": sites(vendeurs), "comparaisons": dernieres(cfg, vendeurs)}


def _trajet(cfg, lignes, auj):
    recentes = [o for o in lignes if _j(o["jour"]) >= auj - timedelta(days=1) and _j(o["depart"]) >= auj]
    # Un même voyage relevé hier et aujourd'hui : seul le dernier relevé compte.
    par_voyage = {}
    for o in sorted(recentes, key=lambda o: o["jour"]):
        par_voyage[(o["source"], o["depart"], o["retour"])] = o
    recentes = sorted(par_voyage.values(), key=lambda o: float(o["prix"]))
    minis = defaultdict(lambda: float("inf"))
    for o in lignes:
        if o["source"] == "aviasales":
            minis[o["jour"]] = min(minis[o["jour"]], float(o["prix"]))
    courbe = [[j, p] for j, p in sorted(minis.items())]
    passe = [p for j, p in courbe if auj - timedelta(days=60) <= _j(j) < auj]
    habituel = median(passe) if len(passe) >= cfg["historique_min_jours"] else None
    actuel = minis.get(auj.isoformat())
    ecart = round(100 * (actuel / habituel - 1)) if habituel and actuel else None
    alerte = ""
    if ecart is not None and ecart <= -cfg["baisse_nette_pct"]:
        alerte = f"{-ecart} % sous le prix habituel"
    for o in recentes:
        bas = o.get("habituel_bas")
        if not alerte and bas and float(o["prix"]) <= float(bas) * (1 - cfg["baisse_nette_pct"] / 100):
            alerte = "Nettement sous la fourchette habituelle de Google pour ces dates"
    mois = {}
    for o in recentes:
        mois.setdefault(o["depart"][:7], float(o["prix"]))
    return {"meilleure": recentes[0] if recentes else None, "habituel": habituel, "ecart": ecart,
            "alerte": alerte, "jours_suivis": len(courbe), "courbe": courbe[-180:],
            "mois": sorted(mois.items()), "delais": _delais(cfg, lignes, len(courbe))}


def _delais(cfg, lignes, jours):
    """Prix médian selon l'avance à la réservation, comparé au même mois de départ."""
    if jours < 90:
        return []
    par_mois = defaultdict(list)
    lignes = [o for o in lignes if o["source"] == "aviasales"]
    for o in lignes:
        par_mois[o["depart"][:7]].append(float(o["prix"]))
    indices = defaultdict(list)
    for o in lignes:
        avance = (_j(o["depart"]) - _j(o["jour"])).days
        nom = next((n for a, b, n in DELAIS if a <= avance <= b), None)
        if nom:
            indices[nom].append(float(o["prix"]) / median(par_mois[o["depart"][:7]]))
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
            "surcout": round(sum(s["ecarts"]) / len(s["ecarts"]), 1)} for n, s in stats.items()]
    return sorted(res, key=lambda r: (-r["gagne"], r["surcout"]))


def dernieres(cfg, vendeurs):
    noms = {d["code"]: d["nom"] for d in cfg["destinations"]}
    par_dest = {}
    for (jour, dest, dep, ret), lignes in sorted(_groupes(vendeurs).items()):
        par_dest[dest] = {"jour": jour, "nom": noms.get(dest, dest), "depart": dep, "retour": ret,
                          "offres": sorted(({k: v[k] for k in ("vendeur", "type", "prix", "bagage")}
                                            for v in lignes), key=lambda v: float(v["prix"]))}
    return list(par_dest.values())
