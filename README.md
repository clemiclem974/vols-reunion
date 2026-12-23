# Suivi des vols depuis La Réunion

Chaque jour, l'outil relève les prix des allers-retours au départ de RUN, garde l'historique et met à jour un tableau de bord.

## Mise en route

1. Créer un compte [Travelpayouts](https://www.travelpayouts.com/), rejoindre le programme Aviasales et copier le jeton d'API.
2. Créer un compte [SerpApi](https://serpapi.com/) (offre gratuite, 250 recherches par mois) et copier la clé.
3. Sur GitHub, dans Settings > Secrets and variables > Actions, ajouter `TRAVELPAYOUTS_TOKEN` et `SERPAPI_KEY`.
4. Dans l'onglet Actions, lancer « Relevé quotidien » une première fois.

## Voir le tableau de bord

- **Dépôt privé** : dans l'onglet Actions, ouvrir le dernier relevé, télécharger `tableau-de-bord` dans « Artifacts », puis ouvrir le fichier.
- **Dépôt public** : dans Settings > Pages, choisir la source « GitHub Actions ». La page est alors mise en ligne à chaque relevé.

Ne jamais écrire une clé dans un fichier du dépôt.

## Ce que mesure l'outil

- **Aviasales** (facultatif) : prix trouvés par des internautes ces 48 dernières heures, par mois de départ. Sert à l'historique et aux baisses.
- **Google Flights, via SerpApi** : chaque jour, un voyage par destination, en changeant de mois et de durée : un tour complet prend environ 22 jours. Pour certains voyages, Google fournit aussi les prix des deux derniers mois. Un jour sur deux, comparaison entre sites pour une destination, avec le bagage en soute quand il est indiqué.
- **Baisse nette** : 15 % sous le prix médian du même voyage sur 60 jours (au moins 8 relevés). Avant cela, sous la fourchette habituelle donnée par Google. Un jour sur deux, deux meilleurs prix sont revérifiés.
- **Trains vers Strasbourg** : pour les vols vers Paris et Bâle, premiers trains directs après l'arrivée et fourchette officielle de prix (données ouvertes SNCF, licence ODbL). Le prix du jour n'est pas publié par la SNCF ; le tarif TER depuis Saint-Louis n'est pas suivi. Les temps de correspondance se règlent dans `config.json`.
- **Achat avant le départ** : affiché quand un voyage a 90 jours d'historique.
- La fiabilité des vendeurs n'est pas notée : l'outil distingue seulement compagnie et agence.

Pour un relevé supplémentaire, lancer « Relevé quotidien » à la main avec un nombre de recherches en plus et, si besoin, les destinations voulues.

Les réglages sont dans `config.json`, l'historique dans `data/`.

## Commandes

```bash
python -m unittest discover -s tests
```

```bash
python tests/demo.py
```

La seconde crée un aperçu avec des prix inventés dans `demo/site`.
