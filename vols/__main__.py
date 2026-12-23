"""Relevé quotidien : python -m vols"""
import csv
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import analyse
from .sources import ErreurSource, Google, aviasales

RACINE = Path(__file__).resolve().parent.parent
OFFRES = ["jour", "source", "dest", "duree", "depart", "retour", "prix", "escales", "vendeur", "habituel_bas"]
VENDEURS = ["jour", "dest", "depart", "retour", "vendeur", "type", "prix", "bagage"]


class QuotaAtteint(Exception):
    pass


def lire_csv(chemin):
    if not chemin.exists():
        return []
    with chemin.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def ecrire_csv(chemin, champs, lignes):
    tmp = chemin.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, champs, lineterminator="\n")
        w.writeheader()
        w.writerows(lignes)
    tmp.replace(chemin)


def mois_a_couvrir(auj, n):
    return [f"{auj.year + (auj.month - 1 + i) // 12}-{(auj.month - 1 + i) % 12 + 1:02d}-01" for i in range(n + 1)]


def fin(auj, n):
    return auj + timedelta(days=round(n * 30.5))


def releve_aviasales(cfg, jeton, auj):
    lignes, echecs, essais = [], 0, 0
    dernier = fin(auj, cfg["mois_a_avance"])
    for d in cfg["destinations"]:
        for mois in mois_a_couvrir(auj, cfg["mois_a_avance"]):
            essais += 1
            try:
                offres = aviasales(jeton, cfg["origine"], d["code"], mois, cfg["devise"])
            except ErreurSource as e:
                echecs += 1
                erreur = str(e)
                if echecs == essais == 3:
                    raise ErreurSource(erreur)
                continue
            for duree in cfg["durees_jours"]:
                ok = [o for o in offres
                      if auj <= date.fromisoformat(o["depart"]) <= dernier
                      and o["depart"][:7] == mois[:7]
                      and abs((date.fromisoformat(o["retour"]) - date.fromisoformat(o["depart"])).days - duree)
                      <= cfg["tolerance_jours"]]
                if ok:
                    o = min(ok, key=lambda x: x["prix"])
                    lignes.append({"source": "aviasales", "dest": d["code"], "duree": duree, **o})
    if echecs == essais:
        raise ErreurSource(erreur)
    return lignes, f"{len(lignes)} prix relevés" + (f", {echecs} recherches en échec" if echecs else "")


def dates_google(cfg, auj, dest, duree, connues, rang):
    """Le voyage le moins cher déjà repéré ; sinon une date qui balaie la période."""
    candidates = [o for o in connues if o["dest"] == dest and int(o["duree"]) == duree]
    if candidates:
        o = min(candidates, key=lambda x: x["prix"])
        return o["depart"], o["retour"]
    portee = (fin(auj, cfg["mois_a_avance"]) - auj).days - 14
    depart = auj + timedelta(days=14 + (rang * 37) % portee)
    return depart.isoformat(), (depart + timedelta(days=duree)).isoformat()


def releve_google(cfg, cle, auj, connues, quota):
    mois, jour = auj.isoformat()[:7], auj.isoformat()

    def utiliser():
        if quota.get(jour, 0) >= cfg["google_max_par_jour"] or quota.get(mois, 0) >= cfg["google_max_par_mois"]:
            raise QuotaAtteint
        quota[jour] = quota.get(jour, 0) + 1
        quota[mois] = quota.get(mois, 0) + 1

    g = Google(cle, cfg["devise"], utiliser)
    lignes, vendeurs, trouves, erreurs = [], [], {}, []
    n = auj.toordinal()
    duree = cfg["durees_jours"][n % len(cfg["durees_jours"])]
    dests = [d["code"] for d in cfg["destinations"]]
    tour = n % len(dests)
    ordre = dests[tour:] + dests[:tour]
    note = ""
    try:
        for i, dest in enumerate(ordre):
            dep, ret = dates_google(cfg, auj, dest, duree, connues, n + i)
            try:
                t = g.chercher(cfg["origine"], dest, dep, ret)
            except ErreurSource as e:
                erreurs.append(str(e))
                continue
            if t:
                trouves[dest] = t
                lignes.append({"source": "google", "dest": dest, "duree": duree, "depart": dep, "retour": ret,
                               "prix": t["prix"], "escales": t["escales"], "vendeur": "",
                               "habituel_bas": (t["habituel"] or [""])[0]})
        if erreurs and len(erreurs) == len(ordre):
            raise ErreurSource(erreurs[0])
        # Une destination par jour, à tour de rôle : comparaison entre sites.
        cible = next((d for d in ordre if d in trouves), None)
        if cible:
            base = trouves[cible]["base"]
            try:
                for v in g.vendeurs(trouves[cible]):
                    vendeurs.append({"jour": jour, "dest": cible, "depart": base["outbound_date"],
                                     "retour": base["return_date"], **v})
            except ErreurSource as e:
                erreurs.append(str(e))
            if vendeurs:
                ligne = next(x for x in lignes if x["dest"] == cible)
                ligne["prix"], ligne["vendeur"] = vendeurs[0]["prix"], vendeurs[0]["vendeur"]
    except QuotaAtteint:
        note = ", limite de recherches atteinte"
    if erreurs:
        note += f", {len(erreurs)} recherches en échec"
    return lignes, vendeurs, f"{len(lignes)} prix relevés, {len(vendeurs)} sites comparés{note}"


def autonome(site, donnees):
    """Tableau de bord en un seul fichier, lisible sans hébergement."""
    page = (RACINE / "site" / "index.html").read_text(encoding="utf-8")
    bloc = json.dumps(donnees, ensure_ascii=False).replace("<", "\\u003c")
    avant, apres = page.split("<script>", 1)
    (site / "tableau-de-bord.html").write_text(
        f'{avant}<script type="application/json" id="donnees">{bloc}</script>\n<script>{apres}', encoding="utf-8")


def main(dossier=RACINE / "data", site=RACINE / "site", auj=None, env=os.environ):
    cfg = json.loads((RACINE / "config.json").read_text(encoding="utf-8"))
    auj = auj or datetime.now(ZoneInfo("Indian/Reunion")).date()
    dossier.mkdir(exist_ok=True)
    f_offres, f_vendeurs, f_quota = dossier / "offres.csv", dossier / "vendeurs.csv", dossier / "quota.json"
    offres, vendeurs = lire_csv(f_offres), lire_csv(f_vendeurs)
    quota = json.loads(f_quota.read_text()) if f_quota.exists() else {}
    etat, nouvelles, nouveaux, reussites = {}, [], [], 0

    jeton, cle = env.get("TRAVELPAYOUTS_TOKEN", "").strip(), env.get("SERPAPI_KEY", "").strip()
    if jeton:
        try:
            nouvelles, etat["Aviasales"] = releve_aviasales(cfg, jeton, auj)
            reussites += 1
        except ErreurSource as e:
            etat["Aviasales"] = f"en panne : {e}"
    else:
        etat["Aviasales"] = "clé absente"
    if cle:
        try:
            l, nouveaux, etat["Google Flights"] = releve_google(cfg, cle, auj, nouvelles, quota)
            nouvelles = nouvelles + l
            reussites += 1
        except ErreurSource as e:
            etat["Google Flights"] = f"en panne : {e}"
    else:
        etat["Google Flights"] = "clé absente"

    j = auj.isoformat()
    # Relancer le même jour remplace le relevé de chaque source qui a répondu.
    sources = {o["source"] for o in nouvelles}
    offres = [o for o in offres if o["jour"] != j or o["source"] not in sources]
    offres += [{c: {"jour": j, **o}.get(c, "") for c in OFFRES} for o in nouvelles]
    cles = {(v["dest"], v["depart"], v["retour"]) for v in nouveaux}
    vendeurs = [v for v in vendeurs if v["jour"] != j or (v["dest"], v["depart"], v["retour"]) not in cles] + nouveaux
    ecrire_csv(f_offres, OFFRES, offres)
    ecrire_csv(f_vendeurs, VENDEURS, vendeurs)
    f_quota.write_text(json.dumps({k: v for k, v in quota.items() if k[:7] == j[:7]}, indent=1) + "\n")
    donnees = analyse.resume(cfg, offres, vendeurs, auj, etat)
    (site / "data.json").write_text(json.dumps(donnees, ensure_ascii=False) + "\n", encoding="utf-8")
    autonome(site, donnees)
    for nom, e in etat.items():
        print(f"{nom} : {e}")
    return 0 if reussites else 1


if __name__ == "__main__":
    sys.exit(main())
