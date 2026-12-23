"""Aperçu avec des prix inventés : python tests/demo.py puis ouvrir demo/site."""
import json
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

R = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(R), str(R / "tests")]
from faux import api, telecharger  # noqa: E402
from vols.__main__ import main  # noqa: E402

shutil.rmtree(R / "demo", ignore_errors=True)
(R / "demo/site").mkdir(parents=True)
shutil.copy(R / "site/index.html", R / "demo/site")
for i in range(40, -1, -1):
    j = date.today() - timedelta(days=i)
    with patch("vols.sources._lire", api(j, 0.78 if i == 0 else 1)), patch("vols.trains._telecharger", telecharger), patch("builtins.print"):
        main(R / "demo/data", R / "demo/site", j, {"TRAVELPAYOUTS_TOKEN": "x", "SERPAPI_KEY": "x"})
f = R / "demo/site/data.json"
f.write_text(json.dumps({**json.loads(f.read_text()), "demo": True}, ensure_ascii=False))
