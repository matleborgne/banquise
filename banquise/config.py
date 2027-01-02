"""Préférences, dans ~/.config/banquise/config.json."""

from __future__ import annotations

import json
import os

DEFAUTS = {"cache": "", "cache_max_go": 100, "csv_francais": True, "tailles": {}, "modules_autorises": {}, "modules_retires": [], "zoom": 100}


def _chemin() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "banquise", "config.json")


def _tout() -> dict:
    try:
        with open(_chemin(), encoding="utf-8") as f:
            return DEFAUTS | json.load(f)
    except (OSError, ValueError):
        return dict(DEFAUTS)


def lire(cle: str):
    return _tout()[cle]


def ecrire(cle: str, valeur):
    donnees = _tout() | {cle: valeur}
    os.makedirs(os.path.dirname(_chemin()), exist_ok=True)
    with open(_chemin() + ".tmp", "w", encoding="utf-8") as f:
        json.dump(donnees, f, indent=2, ensure_ascii=False)
    os.replace(_chemin() + ".tmp", _chemin())
