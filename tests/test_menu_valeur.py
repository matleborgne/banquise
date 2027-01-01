"""Chaque filtre proposé au clic droit doit donner le bon résultat dans Polars."""

import datetime as dt

import polars as pl
import pytest

pytest.importorskip("gi")
from banquise import actions, menu_valeur, script  # noqa: E402
from banquise.menu_valeur import filtres, libelle, totaux  # noqa: E402
from banquise.moteur import _valeur  # noqa: E402
from banquise.operations import OPERATIONS  # noqa: E402

DATES = [dt.date(2026, 2, 3), dt.date(2026, 2, 28), dt.date(2026, 12, 31), dt.date(2025, 2, 3), None]
CAS = {
    "n": [1, 2, 3, 2, None],
    "x": [1.5, -2.25, 3e20, 1e-9, None],
    "t": ['a "b"', "b", "é", "", None],
    "o": [True, False, True, None, None],
    "d": DATES,
    "h": [dt.datetime(2026, 2, 3, 4, 5, 6, 789), dt.datetime(2026, 2, 3, 23), dt.datetime(2026, 2, 4), dt.datetime(2025, 12, 31), None],
    "avec espace_": [1, 1, 2, 2, None],
}


COMPARAISONS = [
    ("Plus grand", lambda x, v: x > v), ("Après", lambda x, v: x > v), ("Au moins", lambda x, v: x >= v), ("À partir", lambda x, v: x >= v),
    ("Plus petit", lambda x, v: x < v), ("Avant", lambda x, v: x < v), ("Au plus", lambda x, v: x <= v), ("Jusqu", lambda x, v: x <= v),
    ("Le même mois", lambda x, v: (x.year, x.month) == (v.year, v.month)), ("La même année", lambda x, v: x.year == v.year),
    ("Le même jour", lambda x, v: x.date() == v.date()),
]


@pytest.mark.parametrize("colonne", CAS)
def test_filtres(colonne):
    df = pl.DataFrame(CAS)
    dtype = str(df.schema[colonne])
    for v in df[colonne]:
        sections = filtres(colonne, dtype, _valeur(v))
        obtenus = {}
        for section in sections:
            for _, texte, formule in section:
                code = OPERATIONS["filtrer"].ecrire("df", {"formule": formule})
                assert script.etapes(code)[0].params == {"formule": formule}
                ns = {"pl": pl, "df": df}
                exec(code, ns)
                obtenus[texte] = ns["df"][colonne].to_list()
        textes = list(obtenus)
        valeurs = CAS[colonne]
        assert obtenus[textes[0]] == [x for x in valeurs if x == v]
        assert obtenus[textes[1]] == [x for x in valeurs if x != v]
        pleins = [x for x in valeurs if x is not None]
        if v is None or colonne in ("t", "o"):
            continue
        for debut, test in COMPARAISONS:
            for t in textes:
                if t.startswith(debut):
                    assert obtenus[t] == [x for x in pleins if test(x, v)], t


def test_valeurs_sans_filtre():
    assert filtres("x", "Float64", float("nan")) == []
    assert filtres("l", "List(Int64)", "[1]") == []
    assert libelle("x" * 50, "String") == "« " + "x" * 27 + "… »"


COLONNES = [["k", "Int64"], ["a", "Int64"], ["t", "String"], ["b", "Float64"]]


def test_totaux():
    titres = [e.titre for e in totaux(["k"], COLONNES).entrees()]
    assert titres == ["Nombre de lignes", "Somme de tous les nombres", "Somme de a", "Somme de b", "Choisir les calculs…"]


def _menus():
    champ = menu_valeur.colonne("a", "Int64", True, False, True, COLONNES)
    yield champ
    yield menu_valeur.colonne("t", "String", False, True, False, COLONNES)
    yield menu_valeur.construire("a", "Int64", 3, COLONNES, champ)
    yield menu_valeur.construire("t", "String", None, COLONNES, champ, True)
    yield menu_valeur.construire("l", "List(Int64)", "[1]", COLONNES, champ)
    yield menu_valeur.selection(["a", "b"], COLONNES, [])
    yield menu_valeur.selection(["t", "a", "b"], COLONNES, ["t", "a", "b"])


def test_clic_droit_range_comme_les_menus_du_haut():
    """Chaque entrée est dans le groupe, donc la couleur, de la même action en haut de la fenêtre."""
    for menu in _menus():
        assert len({e.titre for e in menu.entrees()}) == len(menu.entrees())
        for groupe in menu.groupes:
            assert groupe and all(entrees for _, entrees, *_ in groupe)
            for famille, entrees, *_ in groupe:
                assert famille in actions.FAMILLES
                for e in entrees:
                    ident = actions.PAREILLES.get(e.cible[0], e.cible[0])
                    fiche = actions.trouver(ident)[1]
                    if fiche and e.titre != "Regrouper":
                        assert actions.trouver(ident)[0] == famille, e
