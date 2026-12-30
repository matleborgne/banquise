import ast

import polars as pl
import pytest

from banquise import script
from banquise.operations import OPERATIONS, SaisieErreur, identifiant, paire_probable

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
    ("convertir", {"types": [{"colonne": "montant", "type": "String", "format": "", "origine": "autre"}, {"colonne": "txt", "type": "Float64", "format": "", "origine": "texte"}], "tolerer": True}, 3),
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


def test_reglages_de_vue():
    s = "import polars as pl\n#: v[b] = 0\nv = pl.scan_csv('a')\n"
    s1 = script.changer_vue(s, "v", masquer=["a", "é\"]"], lignes=2)
    assert script.vues(s1) == {"v": {"masquer": ["a", "é\"]"], "figer": [], "lignes": 2}}
    assert script.formats(s1) == {("v", "b"): "0"} and len(script.etapes(s1)) == 2
    s2 = script.changer_vue(s1, "v", figer=["b"], lignes=0)
    assert script.vues(s2)["v"] == {"masquer": ["a", "é\"]"], "figer": ["b"], "lignes": 0}
    assert script.changer_vue(s2, "v", masquer=[], figer=[]) == s
    assert script.vues('#: v = {"lignes": "x"}\n#: w = {abc}\n#: z = {"figer": 3}\n') == {}


def test_etat_colonnes():
    def ecrire(op, p, table="t", cible=None):
        return OPERATIONS[op].ecrire(table, p, cible) + "\n"

    code = "import polars as pl\nt = pl.scan_csv('a.csv')\n"
    code += ecrire("filtrer", {"formule": 'ET([a] > 1; [b] = "[non]")'})
    code += ecrire("colonne", {"nom": "c", "type": "auto", "formule": "[a] * 2"})
    code += ecrire("retirer_vides", {"colonnes": ["d"]})
    code += ecrire("renommer", {"noms": [{"colonne": "a", "nouveau": "A"}, {"colonne": "c", "nouveau": "C"}]})
    e = script.etapes(code)
    assert script.etat_colonnes(e, "t") == ({2: {"A", "b"}, 4: {"d"}}, {"C": 3})
    assert script.etat_colonnes(e, "autre") == ({}, {})
    # Une table tirée d'une autre repart de zéro.
    code += ecrire("filtrer", {"formule": "[A] = 1"}, cible="u")
    assert script.etat_colonnes(script.etapes(code), "u") == ({6: {"A"}}, {})
    code = script.basculer(code, script.etapes(code)[2])
    assert script.etat_colonnes(script.etapes(code), "t")[0] == {4: {"d"}}


def test_tableau_croise_sur_des_dates():
    from datetime import date

    op = OPERATIONS["vers_large"]
    p = {"index": ["n"], "colonne": "d", "titres": [date(2025, 1, 2)], "valeur": "v", "fonction": "sum"}
    code = op.ecrire("t", p, "u")
    ns = {"pl": pl, "t": pl.LazyFrame({"d": [date(2025, 1, 1), date(2025, 1, 2)], "n": ["a", "a"], "v": [1, 2]})}
    exec(code, ns)
    assert ns["u"].collect().rows() == [("a", 2)]
    e = script.etapes("import polars as pl\nt = pl.scan_csv('a')\n" + code)[-1]
    assert e.operation == "vers_large" and e.params == p


def test_correspondance():
    op = OPERATIONS["correspondance"]
    p = {"autre": "tva", "reference": "code", "valeur": "taux", "cle": "code_tva", "nom": "taux de tva"}
    ventes, tva = [["code_tva", "Int64"], ["ht", "Float64"]], [["code", "String"], ["taux", "Float64"]]
    p = op.completer(p, ventes, tva)
    assert p["type"] == "Int64"
    code = op.ecrire("v", p)
    ns = {"pl": pl, "v": pl.LazyFrame({"code_tva": [2, 1, 9, None, 2], "ht": [1.0, 2, 3, 4, 5]}),
          "tva": pl.LazyFrame({"code": ["01", "2", "2", None, "x"], "taux": [0.2, 0.055, 0.1, 9, 8]})}
    exec(code, ns)
    assert ns["v"].collect()["taux de tva"].to_list() == [0.055, 0.2, None, None, 0.055]
    assert ns["v"].collect().columns == ["code_tva", "ht", "taux de tva"]
    for q in (p, p | {"type": ""}, p | {"valeur": "code", "cle": "code"}):
        e = script.etapes("import polars as pl\ntva = pl.scan_csv('a')\n" + op.ecrire("v", q))[-1]
        assert e.operation == "correspondance" and e.params == q
    for gauche, droite in (("Int64", "Float64"), ("String", "Float64"), ("Datetime('us')", "String")):
        with pytest.raises(SaisieErreur):
            op.completer(p, [["code_tva", gauche]], [["code", droite]])
    with pytest.raises(SaisieErreur):
        op.completer(p | {"nom": "ht"}, ventes, tva)
    # Une jointure ordinaire reste une jointure.
    j = OPERATIONS["joindre"].ecrire("v", {"autre": "tva", "mode": "left", "cles": [{"gauche": "code_tva", "droite": "code"}], "premiere": True})
    assert script.etapes("import polars as pl\n" + j)[-1].operation == "joindre"


def test_paire_probable():
    v = [["client", ""], ["code_tva", ""], ["montant", ""]]
    assert paire_probable(v, [["libelle", ""], ["Code TVA", ""], ["taux", ""]]) == ("code_tva", "Code TVA")
    assert paire_probable(v, [["code", ""], ["taux", ""]]) == ("code_tva", "code")
    assert paire_probable(v, [["x", ""], ["client", ""]], "montant")[0] == "montant"
    assert paire_probable(v, []) == ("", "")


def test_fermer():
    code = "import polars as pl\n#: a[x] = 0\n#: b[x] = 0\na = pl.scan_csv('a')\nb = pl.scan_csv('b')\na = a.head(3)\n#~ a = a.head(1)\n"
    nouveau, dep = script.fermer(code, "a")
    assert dep == [] and nouveau == "import polars as pl\n#: b[x] = 0\nb = pl.scan_csv('b')\n"
    for suite, qui in (("c = a.head(1)\n", ["c"]), ("b = b.join(a, on='x')\n", ["b"]), ("#~ c = a.head(1)\n", ["c"]), ("for i in [1]:\n    a = a.head(i)\n", ["du code libre"])):
        assert script.fermer(code + suite, "a") == (code + suite, qui)
    s = script.changer_vue(code, "a", ferme=True)
    assert script.vues(s)["a"]["ferme"] is True and script.changer_vue(s, "a", ferme=False) == code


def test_ancienne_recherche():
    """Un filtre écrit avant la version 0.8 reste une étape modifiable, avec le même résultat."""
    code = 'import polars as pl\nt = pl.scan_csv(\'a\')\nt = t.filter(pl.col("n").str.contains("ab", literal=True))  # filtre : CONTIENT([n]; "ab")\n'
    e = script.etapes(code)[-1]
    assert e.operation == "filtrer" and e.params == {"formule": 'CONTIENT([n]; "ab"; VRAI)'}


def test_ordre_des_onglets():
    s = "import polars as pl\n#: a[x] = 0\na = pl.scan_csv('a')\n"
    s1 = script.changer_ordre(s, ["b", "a"])
    assert script.ordre(s1) == ["b", "a"] and script.vues(s1) == {} and script.formats(s1) == {("a", "x"): "0"}
    assert script.changer_ordre(s1, []) == s and script.ordre("#: onglets = [1, }\n#: onglets = [2]\n") == []
    assert script.ordre(script.fermer(s1, "a")[0]) == ["b"]


def test_renommer_table():
    code = "import polars as pl\n" + "\n".join([
        "#: a[a] = 0", '#: a = {"lignes": 1}', '#: onglets = ["b", "a"]', "a = pl.scan_csv('a.csv')", "b = pl.scan_csv('b.csv')",
        OPERATIONS["filtrer"].ecrire("a", {"formule": '[a] = "é a"'}),
        OPERATIONS["joindre"].ecrire("b", {"autre": "a", "mode": "left", "cles": [{"gauche": "k", "droite": "k"}], "premiere": True}),
        OPERATIONS["correspondance"].ecrire("b", {"autre": "a", "reference": "a", "valeur": "v", "cle": "k", "nom": "é"}),
        "#~ " + OPERATIONS["trier"].ecrire("a", {"cles": [{"colonne": "a", "sens": "asc"}]}),
        'c = pl.concat([b, a], how="diagonal_relaxed")', 'd = {"é": a, "a": 1}["é"].select(pl.col("a"))',
    ]) + "\n"
    r = script.renommer_table(code, "a", "ventes")
    avant, apres = script.etapes(code), script.etapes(r)
    assert [e.operation for e in avant] == [e.operation for e in apres] and [e.active for e in avant] == [e.active for e in apres]
    assert script.ordre(r) == ["b", "ventes"] and script.formats(r) == {("ventes", "a"): "0"} and script.vues(r)["ventes"]["lignes"] == 1
    assert '#~ ventes = ventes.sort(["a"]' in r and "é = ventes[v] pour [k]" in r and '{"é": ventes, "a": 1}' in r and '[a] = "é a"' in r
    jointure = next(e for e in apres if e.operation == "joindre")
    assert jointure.params["autre"] == "ventes" and jointure.params["suffixe"] == "_a"  # les colonnes gardent leur nom
    assert "a" not in script.noms_pris(r) and "ventes" in script.noms_pris(r)
    assert script.renommer_table(r, "ventes", "a") == code
