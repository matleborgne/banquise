"""Les cases cochées doivent donner exactement les lignes attendues."""

import datetime as dt
from decimal import Decimal

import polars as pl
import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "4.0")

from banquise.filtre_colonne import Choix  # noqa: E402
from banquise.formule import traduire  # noqa: E402
from banquise.menu_valeur import formule_choix  # noqa: E402
from banquise.moteur import _valeur  # noqa: E402

COLONNES = [
    ["a", "b", 'c "d"', "", None],
    [1, -2, 3, 4, None],
    [1.0, 2.5, 1e20, -0.1, None],
    [dt.date(2024, 1, 2), dt.date(2024, 1, 3), dt.date(1999, 12, 31), dt.date(2000, 1, 1), None],
    [dt.datetime(2024, 1, 2, 3, 4, 5, 600000), dt.datetime(2024, 1, 3), dt.datetime(2024, 1, 3, 1), dt.datetime(2020, 1, 1), None],
    [Decimal("1.50"), Decimal("2.25"), Decimal("3.00"), Decimal("4.75"), None],
    [True, False, None],
]


@pytest.mark.parametrize("colonne", COLONNES, ids=lambda c: type(c[0]).__name__)
def test_toutes_les_combinaisons(colonne):
    t = pl.DataFrame({"x": colonne})
    dtype = str(t["x"].dtype)
    lues = [_valeur(v) for v in t["x"].to_list()]
    for masque in range(1, 2 ** len(lues) - 1):
        for tronque in (False, True):
            c = Choix(lues, [True] * len(lues), tronque)
            c.cocher([v for i, v in enumerate(lues) if not masque >> i & 1], False)
            mode, valeurs, vides = c.resultat()
            f = formule_choix("x", dtype, valeurs, mode == "exclure", vides)
            obtenu = t.filter(eval(traduire(f), {"pl": pl}))["x"].to_list()
            assert obtenu == [v for i, v in enumerate(t["x"].to_list()) if masque >> i & 1], f


def test_choix():
    c = Choix(["a", "b"], [True, True], False)
    assert c.resultat()[0] == "tout"
    c.tout(False)
    assert c.resultat()[0] == "rien"
    c.cocher(["b"], True)
    assert c.resultat() == ("garder", ["b"], None)
    # Liste incomplète : décocher une valeur garde celles que l'on ne voit pas ; tout décocher puis choisir ne garde que le choix.
    c = Choix(["a", "b"], [True, True], True)
    c.cocher(["a"], False)
    assert c.resultat() == ("exclure", ["a"], True)
    c.tout(False)
    c.ajouter(["z"], [True])
    c.cocher(["a"], True)
    assert c.resultat()[0] == "garder" and set(c.resultat()[1]) == {"a", "z"}
    # Un filtre déjà posé est retrouvé.
    assert Choix(["a", "b", "c", None], [True, False, False, False]).resultat() == ("garder", ["a"], False)
    # Sans case vide dans la colonne, la formule reste simple.
    c = Choix(["a", "b", "c"], [True] * 3)
    c.cocher(["a"], False)
    assert formule_choix("x", "String", c.resultat()[1], True, c.resultat()[2]) == '[x] <> "a"'
