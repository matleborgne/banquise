import datetime as dt

import polars as pl
import pytest

from banquise.formule import FONCTIONS, FormuleErreur, distinguer_casse, traduire, valeur

T = pl.DataFrame(
    {
        "a": [3, -7, None],
        "b": [2.5, -2.5, 10.0],
        "t": ["Été  ici", "x", None],
        "g": ["u", "u", "v"],
        "d": [dt.date(2024, 1, 31), dt.date(2024, 3, 3), None],
        "mot clé": [1, 2, 3],
        "n": ["1 234,5", "2", None],
    }
)


def calc(f):
    return T.select(eval(traduire(f), {"pl": pl}).alias("r"))["r"].to_list()


@pytest.mark.parametrize(
    "formule, attendu",
    [
        ("[a] * 1,5", [4.5, -10.5, None]),
        ("= a + 1", [4, -6, None]),
        ("[mot clé] - 1 - 1", [-1, 0, 1]),
        ("10 - ([mot clé] - 1)", [10, 9, 8]),
        ("12 / ([mot clé] * 2)", [6, 3, 2]),
        ("-2^2 + 0*[mot clé]", [4, 4, 4]),  # comme Excel
        ("2^3^2 + 0*[mot clé]", [64, 64, 64]),  # Excel associe à gauche
        ("[mot clé] * 50%", [0.5, 1, 1.5]),
        ("1 + 2 * 3", [7]),
        ("007", [7]),
        ('SI([a] > 0; "oui"; "non")', ["oui", "non", "non"]),
        ('SI([a] > 0; "oui")', ["oui", None, None]),
        ("SI.CONDITIONS([a]>0; 1; [a]<0; 2; 3)", [1, 2, 3]),
        ("ET([a] > 0; [b] > 0)", [True, False, None]),
        ("NON([b] > 0)", [False, True, False]),
        ("NON(ET([b] > 0; [b] < 5))", [False, True, True]),
        ('[t] <> "x"', [True, False, True]),
        ("ESTVIDE([a])", [False, False, True]),
        ("SI.VIDE([a]; 0)", [3, -7, 0]),
        ('DANS([g]; "v"; "w")', [False, False, True]),
        ("SOMME([a])", [-4]),
        ("SOMME([b]; [mot clé])", [3.5, -0.5, 13]),
        ("SOMME([b]) PAR [g]", [0, 0, 10]),
        ("[b] / SOMME([mot clé]) PAR [g]", [2.5 / 3, -2.5 / 3, 10 / 3]),
        ("CUMUL([mot clé]) PAR [g] TRI [mot clé] DÉCROISSANT", [3, 2, 3]),
        ("RANG([b])", [2, 3, 1]),
        ("NO.LIGNE() PAR [g]", [1, 2, 1]),
        ("PRECEDENT([mot clé])", [None, 1, 2]),
        ("SUIVANT([mot clé])", [2, 3, None]),
        ("ARRONDI([b]; 0)", [3, -3, 10]),  # Excel s'éloigne de zéro
        ("PLAFOND([b]; 5)", [5, 0, 10]),
        ("ENT([b])", [2, -3, 10]),
        ("MOD([a]; 3)", [0, 2, None]),
        ("GAUCHE([t]; 3)", ["Été", "x", None]),
        ("STXT([t]; 2; 2)", ["té", "", None]),
        ("SUPPRESPACE([t])", ["Été ici", "x", None]),
        ('SUBSTITUE([t]; "."; "-")', ["Été  ici", "x", None]),
        ('[g] & "-" & [a]', ["u-3", "u--7", "v-"]),
        ("CNUM([n])", [1234.5, 2, None]),
        ("TEXTE([d]; \"jj/mm/aaaa\")", ["31/01/2024", "03/03/2024", None]),
        ("[d] = DATE(2024; 1; 31)", [True, False, None]),
        ("MOIS.DECALER([d]; 1)", [dt.date(2024, 2, 29), dt.date(2024, 4, 3), None]),
        ("MOIS.DECALER([d]; -1)", [dt.date(2023, 12, 31), dt.date(2024, 2, 3), None]),
        ("FIN.MOIS([d])", [dt.date(2024, 1, 31), dt.date(2024, 3, 31), None]),
        ("JOURSEM([d])", [4, 1, None]),
        ("JOURSEM([d]; 2)", [3, 7, None]),
        ("JOURS(DATE(2024;2;1); [d])", [1, -31, None]),
        ("ANNÉE([d])", [2024, 2024, None]),
        ('"a""b" & ""', ['a"b']),
    ],
)
def test_calcul(formule, attendu):
    obtenu = calc(formule)
    assert obtenu == (pytest.approx(attendu) if isinstance(attendu[0], float) else attendu)


@pytest.mark.parametrize(
    "formule, message",
    [
        ("", "vide"),
        ("SI([a] > 0", "parenthèse"),
        ("SI([a], 1)", "point-virgule"),
        ("[a", "crochet"),
        ('"abc', "guillemet"),
        ("FOO(1)", "inconnue"),
        ("GAUCHE()", "Utilisation"),
        ("RECHERCHEV([a]; 1)", "Ramener une valeur"),
        ('[a] + "x"', "&"),
        ("1 < [a] < 3", "ET"),
        ("[a] +", "incomplète"),
        ("AUJOURDHUI()", "reproductible"),
    ],
)
def test_erreurs(formule, message):
    with pytest.raises(FormuleErreur, match=message):
        traduire(formule)


def test_aucune_injection():
    code = traduire('"\"\"); import os; (\"\"" & [x"); y]')
    import ast

    noms = {n.id for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Name)}
    assert noms == {"pl"}


def test_exemples_d_aide_valides():
    for f in {id(f): f for f in FONCTIONS.values()}.values():
        for exemple in f.usage.split(" ou "):
            if "…" in exemple or "condition" in exemple or "valeur" in exemple or "cond1" in exemple:
                continue
            eval(traduire(exemple), {"pl": pl})


def test_valeurs():
    assert valeur("2024-02-03", "Date") == "DATE(2024; 2; 3)"
    assert valeur("2024-02-03T04:05:06.000007", "Datetime") == "DATEHEURE(2024; 2; 3; 4; 5; 6; 7)"
    assert valeur(1.5, "Float64") == "1,5"
    assert eval(traduire(valeur(1e22, "Float64")), {"pl": pl}) is not None
    assert valeur('a"b', "String") == '"a""b"'


R = pl.DataFrame({"t": ["Été (1)", "ÉTÉ$", "x.y", None], "d": [dt.date(2024, 1, 31), dt.date(2024, 3, 3), None, None], "f": [1.0, 2.5, 3.0, None]})


@pytest.mark.parametrize(
    "formule, attendu",
    [
        ('CONTIENT([t]; "été")', [True, True, False, None]),
        ('CONTIENT([t]; "été"; VRAI)', [False, False, False, None]),
        ('CONTIENT([t]; "ÉTÉ"; FAUX)', [True, True, False, None]),
        ('CONTIENT([t]; "(1)")', [True, False, False, None]),
        ('CONTIENT([t]; ".")', [False, False, True, None]),
        ('COMMENCE.PAR([t]; "ét")', [True, True, False, None]),
        ('COMMENCE.PAR([t]; "Ét"; VRAI)', [True, False, False, None]),
        ('FINIT.PAR([t]; "té$")', [False, True, False, None]),
        ('FINIT.PAR([t]; "Y"; VRAI)', [False, False, False, None]),
        ('SUBSTITUE([t]; "é"; "$1")', ["$1t$1 (1)", "$1T$1$", "x.y", None]),
        ('SUBSTITUE([t]; "É"; "e"; VRAI)', ["eté (1)", "eTe$", "x.y", None]),
        ("DANS([d]; DATE(2024; 1; 31); DATE(2020; 1; 1))", [True, False, None, None]),
        ("DANS([f]; 1; 2,5)", [True, True, False, None]),
    ],
)
def test_recherches(formule, attendu):
    assert R.select(eval(traduire(formule), {"pl": pl}).alias("r"))["r"].to_list() == attendu


def test_recherche_mal_ecrite():
    for f in ('CONTIENT([t]; "a"; "b")', "DANS([d]; DATE(2024; 1; 31); 3)", "DANS([d]; [f])"):
        with pytest.raises(FormuleErreur):
            traduire(f)
    f = 'ET(CONTIENT([t]; "a;)("); NON(FINIT.PAR(SUBSTITUE([t]; "x"; "y"); "b")); CONTIENT([t]; "c"; FAUX); [f] > 1)'
    assert distinguer_casse(f) == 'ET(CONTIENT([t]; "a;)("; VRAI); NON(FINIT.PAR(SUBSTITUE([t]; "x"; "y"; VRAI); "b"; VRAI)); CONTIENT([t]; "c"; FAUX); [f] > 1)'
