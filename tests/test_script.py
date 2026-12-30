import ast

import polars as pl
import pytest

from banquise import script
from banquise.operations import OPERATIONS, SaisieErreur, identifiant

VENTES = pl.LazyFrame({"region": ["a", "b", "a"], "montant": [1.0, 2.0, None], "txt": ["1,5", "2", "x"]})
CLIENTS = pl.LazyFrame({"region": ["a", "a", "c"], "nom": ["A1", "A2", "C"]})

CAS = [
    ("filtrer", {"formule": '[region] = "a"'}, 2),
    ("filtrer", {"formule": '[region] <> "#"'}, 3),
    ("colonne", {"nom": "ttc", "type": "auto", "formule": "[montant] * 1,2", "tolerer": False}, 3),
    ("colonne", {"nom": "n", "type": "Int64", "formule": "[montant]", "tolerer": False}, 3),
    ("colonne", {"nom": "n", "type": "Float64", "formule": "[txt]", "tolerer": True}, 3),
    ("colonne", {"nom": "n", "type": "auto", "formule": "TEXTE([montant])", "tolerer": False}, 3),
    ("trier", {"cles": [{"colonne": "montant", "sens": "desc"}, {"colonne": "region", "sens": "asc"}]}, 3),
    ("garder", {"colonnes": ["montant", "region"]}, 3),
    ("supprimer", {"colonnes": ["txt"]}, 3),
    ("renommer", {"noms": [{"colonne": "txt", "nouveau": "Libellé é\"x"}]}, 3),
    ("convertir", {"types": [{"colonne": "montant", "type": "String"}, {"colonne": "txt", "type": "texte>decimal"}], "tolerer": True}, 3),
    ("dedoublonner", {"colonnes": ["region"]}, 2),
    ("dedoublonner", {"colonnes": []}, 3),
    ("retirer_vides", {"colonnes": ["montant"]}, 2),
    ("retirer_vides", {"colonnes": []}, 2),
    ("limiter", {"n": 1}, 1),
    ("regrouper", {"cles": ["region"], "calculs": [{"fonction": "sum", "colonne": "montant", "nom": "total"}, {"fonction": "len", "colonne": "", "nom": "nb"}]}, 2),
    ("regrouper", {"cles": [], "calculs": [{"fonction": "mean", "colonne": "montant", "nom": "m"}]}, 1),
    ("joindre", {"autre": "clients", "mode": "left", "cles": [{"gauche": "region", "droite": "region"}], "premiere": True}, 3),
    ("joindre", {"autre": "clients", "mode": "left", "cles": [{"gauche": "region", "droite": "region"}], "premiere": False}, 5),
    ("joindre", {"autre": "clients", "mode": "full", "cles": [{"gauche": "region", "droite": "region"}], "premiere": True}, 4),
    ("joindre", {"autre": "clients", "mode": "anti", "cles": [{"gauche": "region", "droite": "region"}], "premiere": False}, 1),
    ("empiler", {"tables": ["clients"]}, 6),
    ("vers_long", {"colonnes": ["txt"], "fixes": ["region"], "variable": "variable", "valeur": "valeur"}, 3),
    ("vers_large", {"index": ["txt"], "colonne": "region", "titres": ["a", "b"], "valeur": "montant", "fonction": "sum"}, 3),
]


@pytest.mark.parametrize("ident, p, lignes", CAS)
def test_aller_retour(ident, p, lignes):
    op = OPERATIONS[ident]
    code = op.ecrire("ventes", p, "resultat")
    ns = {"pl": pl, "ventes": VENTES, "clients": CLIENTS}
    exec(code, ns)
    assert ns["resultat"].collect().height == lignes
    e = script.etapes(code)[0]
    assert (e.operation, e.params, e.table, e.cible) == (ident, p, "ventes", "resultat"), code
    assert e.titre and isinstance(e.detail, str)


def test_formule_modifiee_a_la_main():
    """Un commentaire qui ne correspond plus au code n'est pas affiché comme une formule."""
    code = OPERATIONS["filtrer"].ecrire("t", {"formule": "[a] > 1"})
    assert script.etapes(code)[0].genre == "operation"
    assert script.etapes(code.replace("> 1)", "> 2)"))[0].genre == "libre"


SCRIPT = '''import polars as pl

ventes = pl.scan_csv("/x/ventes.csv", separator=";")
# note
ventes = ventes.filter(pl.col("a") > 1)  # filtre : [a] > 1


def f(x):
    return x


ventes = ventes.pipe(f)  # à moi
#~ ventes = ventes.head(3)
#~ ventes = ventes.head(
#~     4
#~ )
'''


def test_etapes():
    e = script.etapes(SCRIPT)
    assert [(x.genre, x.debut, x.fin, x.active) for x in e] == [
        ("preparation", 1, 1, True), ("source", 3, 3, True), ("operation", 5, 5, True),
        ("libre", 8, 9, True), ("libre", 12, 12, True),
        ("operation", 13, 13, False), ("operation", 14, 16, False),
    ]
    assert e[1].detail == "ventes.csv"


def test_basculer_est_reversible():
    for i, e in enumerate(script.etapes(SCRIPT)):
        change = script.basculer(SCRIPT, e)
        assert script.basculer(change, script.etapes(change)[i]) == SCRIPT


def test_remplacer_ne_touche_que_l_etape():
    e = script.etapes(SCRIPT)[2]
    nouveau = script.remplacer(SCRIPT, e, "ventes = ventes.head(9)")
    assert nouveau.splitlines()[4] == "ventes = ventes.head(9)"
    assert nouveau.splitlines()[:4] + nouveau.splitlines()[5:] == SCRIPT.splitlines()[:4] + SCRIPT.splitlines()[5:]
    assert "ventes.filter" not in script.supprimer(SCRIPT, e)


def test_ajouter():
    s = script.ajouter("", 'v = pl.scan_csv(en_utf8("/a.csv", "cp1252"))')
    ast.parse(s)
    assert s.startswith("import polars as pl\n") and s.count("def en_utf8") == 1
    assert [e.genre for e in script.etapes(s)] == ["preparation", "preparation", "source"]
    s2 = script.ajouter(s, 'w = pl.scan_csv(en_utf8("/b.csv", "cp1252"))')
    assert s2.count("def en_utf8") == 1


def test_syntaxe():
    with pytest.raises(script.ScriptErreur) as e:
        script.etapes("a = 1\nb = (\n")
    assert e.value.ligne == 2


def test_saisie_incomplete():
    with pytest.raises(SaisieErreur):
        OPERATIONS["trier"].ecrire("t", {"cles": []})


def test_identifiant():
    assert identifiant("Été 2024 (v2)") == "ete_2024_v2"
    assert identifiant("2024") == "t_2024"
    assert identifiant("class") == "t_class"
    assert identifiant("日本") == "table"
