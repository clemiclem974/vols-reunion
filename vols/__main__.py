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
OFFRES = ["jour", "source", "dest", "duree", "depart", "retour", "prix", "escales", "vendeur", "prix_site", "habituel_bas", "habituel_haut"]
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


def voyage_a_verifier(cfg, auj, dest, connues, essais, faits):
    """(durée, départ, retour) : le mois et la durée vérifiés il y a le plus longtemps.
    Une date qui a donné un prix est gardée, pour suivre le même voyage dans le temps."""
    choix = []
    for mois in mois_a_couvrir(auj, cfg["mois_a_avance"])[1:]:
        for duree in cfg["durees_jours"]:
            cle = f"{dest}|{mois[:7]}|{duree}"
            if cle not in faits:
                e = essais.get(cle, {"jour": "", "vides": 0})
                choix.append((e["jour"], len(choix), cle, mois, duree, e))
    if not choix:
        return None
    neufs = [c for c in choix if not c[0]]
    if neufs:
        # Alterner les durées, et commencer à un mois différent selon le jour.
        restants = {d: sum(c[4] == d for c in neufs) for d in cfg["durees_jours"]}
        cible = max(cfg["durees_jours"], key=lambda d: restants[d])
        neufs = [c for c in neufs if c[4] == cible]
        _, _, cle, mois, duree, e = neufs[auj.toordinal() * 5 % len(neufs)]
    else:
        _, _, cle, mois, duree, e = min(choix, key=lambda c: c[:2])
    candidates = [o for o in connues if o["dest"] == dest and int(o["duree"]) == duree and o["depart"][:7] == mois[:7]]
    if candidates:
        o = min(candidates, key=lambda x: x["prix"])
        return cle, duree, o["depart"], o["retour"]
    # Après un essai vide, on change de jour de la semaine.
    depart = date.fromisoformat(mois) + timedelta(days=(9 + 5 * e["vides"]) % 28)
    return cle, duree, depart.isoformat(), (depart + timedelta(days=duree)).isoformat()


def meilleur_connu(offres, dest, auj):
    """Le voyage le moins cher relevé récemment, à revérifier."""
    ok = [o for o in offres if o["source"] == "google" and o["dest"] == dest and o["depart"] > auj.isoformat()
          and auj - timedelta(days=20) <= date.fromisoformat(o["jour"]) < auj]
    if not ok:
        return None
    o = min(ok, key=lambda o: float(o["prix"]))
    return None, int(o["duree"]), o["depart"], o["retour"]


def releve_google(cfg, cle_api, auj, connues, passees, quota, essais, histos, supplement=0):
    mois, jour = auj.isoformat()[:7], auj.isoformat()

    def utiliser():
        if (quota.get(jour, 0) >= cfg["google_max_par_jour"] + supplement
                or quota.get(mois, 0) >= cfg["google_max_par_mois"]):
            raise QuotaAtteint
        quota[jour] = quota.get(jour, 0) + 1
        quota[mois] = quota.get(mois, 0) + 1

    g = Google(cle_api, cfg["devise"], utiliser)
    lignes, vendeurs, erreurs, vides, faits, note = [], [], [], 0, set(), ""
    dests = [d["code"] for d in cfg["destinations"]]

    def verifier(dest, v):
        """Relève un voyage ; renvoie (réponse, ligne) ou None."""
        nonlocal vides
        cle, duree, dep, ret = v
        faits.add(cle)
        try:
            t = g.chercher(cfg["origine"], dest, dep, ret)
        except ErreurSource as e:
            erreurs.append(str(e))
            return None
        if cle:
            essais[cle] = {"jour": jour, "vides": essais.get(cle, {}).get("vides", 0) + (not t)}
        if not t:
            vides += 1
            return None
        points = dict(histos.get(f"{dest}|{dep}|{ret}", []))
        for p in t["historique"]:
            points[datetime.fromtimestamp(p[0], ZoneInfo("Indian/Reunion")).date().isoformat()] = p[1]
        points[jour] = t["prix"]
        histos[f"{dest}|{dep}|{ret}"] = sorted(points.items())
        bas, haut = t["habituel"] if len(t["habituel"] or []) == 2 else ("", "")
        ligne = {"source": "google", "dest": dest, "duree": duree, "depart": dep, "retour": ret,
                 "prix": t["prix"], "escales": t["escales"], "vendeur": "", "prix_site": "",
                 "habituel_bas": bas, "habituel_haut": haut}
        lignes.append(ligne)
        return t, ligne

    try:
        for passage in range(1 + supplement // cfg["google_max_par_jour"]):
            tour = (auj.toordinal() + passage) % len(dests)
            ordre, trouves = dests[tour:] + dests[:tour], {}
            for dest in ordre:
                v = voyage_a_verifier(cfg, auj, dest, connues, essais, faits)
                if not v:
                    continue
                r = verifier(dest, v)
                if r:
                    trouves[dest] = r
            if erreurs and not lignes and not vides:
                raise ErreurSource(erreurs[0])
            # Les recherches restantes servent un jour à revérifier deux meilleurs prix,
            # le lendemain à comparer les sites pour une destination.
            anciens = [(d, meilleur_connu(passees, d, auj)) for d in ordre[:2]]
            if passage == 0 and auj.toordinal() % 2 and any(v for _, v in anciens):
                for dest, v in anciens:
                    if v and f"{dest}|{v[2]}|{v[3]}" not in {f'{o["dest"]}|{o["depart"]}|{o["retour"]}' for o in lignes}:
                        verifier(dest, v)
                continue
            cible = next((d for d in ordre if d in trouves), None)
            if cible:
                t, ligne = trouves[cible]
                try:
                    sites = g.vendeurs(t)
                except ErreurSource as e:
                    erreurs.append(str(e))
                    continue
                vendeurs += [{"jour": jour, "dest": cible, "depart": ligne["depart"], "retour": ligne["retour"], **s}
                             for s in sites]
                if sites:
                    # Le prix suivi reste celui de Google, seul comparable d'un relevé à l'autre.
                    ligne["prix_site"], ligne["vendeur"] = sites[0]["prix"], sites[0]["vendeur"]
    except QuotaAtteint:
        note = ", limite de recherches atteinte"
    if vides:
        note += f", {vides} sans vol à la date essayée"
    if erreurs:
        note += f", {len(erreurs)} recherches en échec"
    return lignes, vendeurs, f"{len(lignes)} prix relevés, {len(vendeurs)} prix de sites comparés{note}"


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
    f_essais, f_histos = dossier / "essais.json", dossier / "historiques.json"
    quota, essais, histos = (json.loads(f.read_text()) if f.exists() else {} for f in (f_quota, f_essais, f_histos))
    supplement = max(0, min(28, int(env.get("RECHERCHES_EN_PLUS") or 0)))
    etat, nouvelles, nouveaux, reussites = {}, [], [], 0

    jeton, cle = env.get("TRAVELPAYOUTS_TOKEN", "").strip(), env.get("SERPAPI_KEY", "").strip()
    if jeton:
        try:
            nouvelles, etat["Aviasales"] = releve_aviasales(cfg, jeton, auj)
            reussites += 1
        except ErreurSource as e:
            etat["Aviasales"] = f"en panne : {e}"
    else:
        etat["Aviasales"] = "non utilisé"
    if cle:
        try:
            l, nouveaux, etat["Google Flights"] = releve_google(
                cfg, cle, auj, nouvelles, offres, quota, essais, histos, supplement)
            nouvelles = nouvelles + l
            reussites += 1
        except ErreurSource as e:
            etat["Google Flights"] = f"en panne : {e}"
    else:
        etat["Google Flights"] = "clé absente"

    j = auj.isoformat()
    # Relancer le même jour remplace le relevé de chaque source qui a répondu.
    voyage = lambda o: (o["source"], *((o["dest"], o["depart"], o["retour"]) if o["source"] == "google" else ()))
    remplaces = {voyage(o) for o in nouvelles}
    offres = [o for o in offres if o["jour"] != j or voyage(o) not in remplaces]
    offres += [{c: {"jour": j, **o}.get(c, "") for c in OFFRES} for o in nouvelles]
    cles = {(v["dest"], v["depart"], v["retour"]) for v in nouveaux}
    vendeurs = [v for v in vendeurs if v["jour"] != j or (v["dest"], v["depart"], v["retour"]) not in cles] + nouveaux
    ecrire_csv(f_offres, OFFRES, offres)
    ecrire_csv(f_vendeurs, VENDEURS, vendeurs)
    f_quota.write_text(json.dumps({k: v for k, v in quota.items() if k[:7] == j[:7]}, indent=1) + "\n")
    f_essais.write_text(json.dumps({k: v for k, v in essais.items() if k.split("|")[1] >= j[:7]}, indent=0) + "\n")
    histos = {k: v for k, v in histos.items() if k.split("|")[1] >= j}
    f_histos.write_text("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in sorted(histos.items())) + "\n}\n")
    donnees = analyse.resume(cfg, offres, vendeurs, histos, auj, etat)
    (site / "data.json").write_text(json.dumps(donnees, ensure_ascii=False) + "\n", encoding="utf-8")
    autonome(site, donnees)
    for nom, e in etat.items():
        print(f"{nom} : {e}")
    return 0 if reussites else 1


if __name__ == "__main__":
    sys.exit(main())
