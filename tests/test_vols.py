import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
from faux import api, telecharger  # noqa: E402
from vols import analyse, trains  # noqa: E402
from vols.__main__ import lire_csv, main, mois_a_couvrir  # noqa: E402
from vols.sources import ErreurSource, bagage  # noqa: E402

CLES = {"TRAVELPAYOUTS_TOKEN": "x", "SERPAPI_KEY": "secret"}
J = date(2027, 1, 31)


class Releve(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.addCleanup(patch.stopall)
        patch("builtins.print").start()
        patch("vols.trains._telecharger", telecharger).start()

    def lancer(self, lire, jour=J, env=CLES):
        with patch("vols.sources._lire", lire):
            code = main(self.d, self.d, jour, env)
        return code, json.loads((self.d / "data.json").read_text())

    def test_jour_normal(self):
        code, r = self.lancer(api(J))
        self.assertEqual(code, 0)
        self.assertEqual(len(r["trajets"]), 12)
        self.assertTrue(all(t["meilleure"] for t in r["trajets"]))
        self.assertEqual(r["sites"][0]["nom"], "Agence A")
        self.assertIn('id="donnees"', (self.d / "tableau-de-bord.html").read_text())
        q = json.loads((self.d / "quota.json").read_text())
        self.assertEqual(q["2027-01-31"], 7)
        durees = {(date.fromisoformat(o["retour"]) - date.fromisoformat(o["depart"])).days for o in lire_csv(self.d / "offres.csv")}
        self.assertLessEqual(durees, {14, 21})

    def test_relance_sans_doublon_ni_depassement(self):
        self.lancer(api(J))
        a = lire_csv(self.d / "offres.csv")
        self.lancer(api(J))
        self.assertEqual(sorted(map(str, a)), sorted(map(str, lire_csv(self.d / "offres.csv"))))
        self.assertEqual(json.loads((self.d / "quota.json").read_text())["2027-01-31"], 7)

    def test_quota_mensuel(self):
        (self.d / "quota.json").write_text('{"2027-01": 240}')
        self.lancer(api(J))
        self.assertEqual(json.loads((self.d / "quota.json").read_text())["2027-01"], 240)

    def test_panne_garde_historique(self):
        self.lancer(api(J))
        n = len(lire_csv(self.d / "offres.csv"))

        def panne(*a, **k):
            raise ErreurSource("réponse HTTP 500")
        code, r = self.lancer(panne, J + timedelta(days=1))
        self.assertEqual(code, 1)
        self.assertEqual(len(lire_csv(self.d / "offres.csv")), n)
        self.assertIn("en panne", r["etat"]["Aviasales"])
        self.assertNotIn("secret", json.dumps(r))

    def test_sans_cle(self):
        self.assertEqual(self.lancer(api(J), env={})[0], 1)

    def test_baisse_signalee(self):
        for i in range(15, 0, -1):
            self.lancer(api(J - timedelta(days=i)), J - timedelta(days=i))
        _, stable = self.lancer(api(J))
        _, baisse = self.lancer(api(J, 0.6))
        self.assertTrue(all(t["alerte"]["ecart"] <= -15 for t in baisse["trajets"]))
        self.assertFalse(any(t["alerte"] for t in stable["trajets"]))


    def test_google_seul(self):
        env = {"SERPAPI_KEY": "x"}
        for i in range(24):
            j = J + timedelta(days=i)
            _, r = self.lancer(api(j), j, env)
        self.assertTrue(all(t["meilleure"]["ecart"] is not None for t in r["trajets"]))
        self.assertTrue(all(len(t["mois"]) >= 7 for t in r["trajets"] if t["code"] != "BSL"))
        self.assertFalse(any(t["alerte"] for t in r["trajets"]))
        j = J + timedelta(days=24)
        _, r = self.lancer(api(j, 0.7), j, env)
        self.assertTrue(any(t["alerte"] for t in r["trajets"]))

    def test_recherches_en_plus(self):
        self.lancer(api(J), env={"SERPAPI_KEY": "x"})
        self.lancer(api(J), env={"SERPAPI_KEY": "x", "RECHERCHES_EN_PLUS": "28"})
        self.assertEqual(json.loads((self.d / "quota.json").read_text())["2027-01-31"], 35)
        lignes = lire_csv(self.d / "offres.csv")
        self.assertEqual(len(lignes), len({(o["dest"], o["depart"], o["retour"]) for o in lignes}))


    def test_fourchette_google_et_deux_durees(self):
        def lire(url, p, entetes=None):
            r = api(J)(url, p)
            if r.get("price_insights"):
                r["price_insights"] = {"typical_price_range": [r["best_flights"][0]["price"] * 1.5, 9999]}
            return r
        _, r = self.lancer(lire, env={"SERPAPI_KEY": "x", "RECHERCHES_EN_PLUS": "28"})
        self.assertEqual({t["alerte"]["repere"] for t in r["trajets"] if t["meilleure"]}, {"google"})
        self.assertEqual({t["duree"] for t in r["trajets"] if t["meilleure"]}, {14, 21})

    def test_meilleur_prix_reverifie(self):
        env, vus = {"SERPAPI_KEY": "x"}, []
        for i in range(6):
            j = J + timedelta(days=i)
            self.lancer(api(j), j, env)
            o = [(x["dest"], x["depart"], x["retour"]) for x in lire_csv(self.d / "offres.csv")]
            vus.append(len(o) - len(set(o)))
        self.assertGreaterEqual(vus[-1], 2)


    def test_seulement_et_solde(self):
        self.lancer(api(J), env={"SERPAPI_KEY": "x", "SEULEMENT": "par, BSL", "RECHERCHES_EN_PLUS": "7"})
        self.assertLessEqual({o["dest"] for o in lire_csv(self.d / "offres.csv")}, {"PAR", "BSL"})
        self.lancer(api(J + timedelta(days=1), reste=3), J + timedelta(days=1), {"SERPAPI_KEY": "x"})
        self.assertEqual(json.loads((self.d / "quota.json").read_text())["2027-02-01"], 3)

    def test_train_dans_le_tableau(self):
        _, r = self.lancer(api(J))
        self.assertTrue(all("train" in t for t in r["trajets"] if t["code"] == "PAR"))
        self.assertFalse(any("train" in t for t in r["trajets"] if t["code"] == "MRU"))
        self.assertEqual(len(lire_csv(self.d / "trains.csv")), 2)
        self.lancer(api(J + timedelta(days=1)), J + timedelta(days=1))
        self.assertEqual(len(lire_csv(self.d / "trains.csv")), 2)

    def test_panne_sncf(self):
        def panne(url):
            raise ErreurSource("réponse HTTP 500")
        with patch("vols.trains._telecharger", panne):
            code, r = self.lancer(api(J))
        self.assertEqual(code, 0)
        self.assertIn("en panne", r["etat"]["SNCF"])


class Trains(unittest.TestCase):
    def test_correspondances(self):
        cfg = json.loads((Path(trains.__file__).parent.parent / "config.json").read_text())["train"]
        h = trains.Horaires(["87271494", "87113001"], "87212027", telecharger("horaires"))
        vol = {"dest": "PAR", "arrivee_code": "CDG", "arrivee_heure": "2027-02-10 06:30",
               "retour_code": "CDG", "retour_heure": "2027-03-03 20:00"}
        cdg, est = trains.correspondances(cfg, h, {}, vol)["options"]
        self.assertEqual([t["numero"] for t in cdg["aller"]], ["bon", "tot"])
        self.assertEqual(cdg["aller"][1]["depart"], "2027-02-11 07:00")
        self.assertEqual([t["numero"] for t in cdg["retour"]][:1], ["ret"])
        self.assertEqual(est["aller"][0]["arrivee"], "2027-02-11 01:20")
        loin = trains.correspondances(cfg, h, {}, {**vol, "arrivee_heure": "2027-08-10 06:30"})["options"][0]
        self.assertFalse(loin["publie"] or loin["aller"])


class Unites(unittest.TestCase):
    def test_mois(self):
        self.assertEqual(mois_a_couvrir(date(2026, 12, 23), 2), ["2026-12-01", "2027-01-01", "2027-02-01"])

    def test_bagage(self):
        for t, a in ((["1 free carry-on", "1st checked bag: 99-187"], "en supplément"), (["1 free checked bag"], "inclus"),
                     (["1 free carry-on"], "inconnu"), (None, "inconnu"), (["No checked bags"], "inconnu")):
            self.assertEqual(bagage(t), a)

    def test_vendeur_seul_non_classe(self):
        v = {"jour": "2027-01-01", "dest": "MRU", "depart": "a", "retour": "b", "vendeur": "X", "type": "agence", "prix": "10"}
        self.assertEqual(analyse.sites([v]), [])


if __name__ == "__main__":
    unittest.main()
