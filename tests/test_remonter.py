from datetime import date, datetime

import polars as pl
import pytest

from banquise import extraits, remonter, script
from banquise.formule import FormuleErreur
from banquise.operations import OPERATIONS

V = pl.LazyFrame({
    "client": ["Durand", "Durand", "Petit", None], "tva": ["R", "N", "R", "N"], "jour": [date(2026, 1, 2), date(2026, 1, 2), date(2026, 3, 4), None],
    "taux": [0.055, 0.2, 0.055, 0.2], "ht": [1.0, 2.0, 4.0, 8.0], "quand": [datetime(2026, 1, 2, 3, 4), None, None, None],
})
DEBUT = 'import polars as pl\nv = pl.scan_parquet("/x/v.parquet")\n'


def poser(p, op="croise"):
    return DEBUT + OPERATIONS[op].ecrire("v", p, "t") + "\n"


def jouer(source):
    ns = {}
    exec(source.replace('pl.scan_parquet("/x/v.parquet")', "V0"), ns | {"V0": V}, ns)
    return ns


def croise(colonne, titres, **p):
    return {"filtre": "", "index": ["client"], "colonnes": [colonne], "titres": [[t] for t in titres], "valeurs": [{"colonne": "ht", "fonction": "sum", "nom": ""}], "total": True} | p


@pytest.mark.parametrize("colonne, titres", [
    ("tva", ["R", "N"]), ("jour", [date(2026, 1, 2), None]), ("taux", [0.055, 0.2]), ("quand", [datetime(2026, 1, 2, 3, 4), None]),
])
@pytest.mark.parametrize("filtre", ["", "[ht] < 8"])
def test_chaque_case_retrouve_ses_lignes(colonne, titres, filtre):
    p = croise(colonne, titres, filtre=filtre)
    source = poser(p)
    t = jouer(source)["t"].collect()
    colonnes = [[c, str(d)] for c, d in t.collect_schema().items()]
    for ligne in t.rows():
        for c, v in zip(t.columns, ligne, strict=True):
            f = remonter.conditions("croise", script.etapes(source)[-1].params, colonnes, list(ligne), c)
            detail = jouer(remonter.montrer(source, "v", f))
            lignes = detail["v"].collect()
            assert (lignes["client"].unique().to_list() == [v]) if c == "client" else (lignes["ht"].sum() == (v or 0))
            assert detail["t"].collect().equals(t)  # le tableau croisé ne change pas


def test_titre_et_etiquette():
    p = croise("tva", ["R", "N"])
    cols = [["client", "String"], ["R", "Float64"], ["N", "Float64"], ["Total général", "Float64"]]
    assert remonter.conditions("croise", p, cols, None, "R") == ['[tva] = "R"']
    assert remonter.conditions("croise", p, cols, ["Petit", 4.0, None, 4.0], "client") == ['[client] = "Petit"']
    assert remonter.conditions("croise", p, cols, ["Petit", 4.0, None, 4.0], "Total général") == ['[client] = "Petit"']
    assert remonter.conditions("regrouper", {"cles": [], "calculs": []}, [["n", "UInt32"]], [4], "n") == []
    assert remonter.conditions("vers_large", {"index": ["client"], "colonne": "tva", "titres": ["R"]}, cols, ["Petit", 4.0, None, 4.0], "R") == ['[client] = "Petit"', '[tva] = "R"']
    with pytest.raises(FormuleErreur):
        remonter.conditions("croise", p, [["autre", "String"], *cols[1:]], ["Petit", 4.0, None, 4.0], "R")


def test_le_detail_suivant_remplace_et_le_filtre_choisi_reste():
    s = poser(croise("tva", ["R", "N"])) + OPERATIONS["filtrer"].ecrire("v", {"formule": "[ht] < 8"}) + "\n"
    un = remonter.montrer(s, "v", ['[tva] = "R"'])
    assert un.endswith('# filtre du détail : [tva] = "R"\n') and script.etapes(un)[-1].params == {"formule": '[tva] = "R"', "detail": True}
    deux = remonter.montrer(un, "v", ['[tva] = "N"'])
    assert '"R") ' not in deux.splitlines()[-1] and jouer(deux)["v"].collect()["ht"].to_list() == [2.0]
    assert remonter.montrer(deux, "v", []) == s
    assert remonter.montrer(un, "v", ['[tva] = "R"']) == un


def test_actualiser_ignore_le_detail():
    s = poser(croise("tva", ["R", "N"]))
    un = remonter.montrer(s, "v", ['[tva] = "R"'])
    assert extraits.rafraichir(un, "t") == un
    plus = script.ajouter(un, "v = v.with_columns((pl.col(\"ht\") * 2).alias(\"d\"))")
    r = jouer(extraits.rafraichir(plus, "t"))
    assert r["t"].collect().equals(jouer(s)["t"].collect()) and r["v"].collect().height == 2


def test_second_double_clic():
    f = '[tva] = "R"'
    avec = script.ajouter(DEBUT, OPERATIONS["filtrer"].ecrire("v", {"formule": f}))
    assert remonter.retirer(avec, "v", f) == DEBUT and remonter.retirer(DEBUT, "v", f) is None
    reuni = script.ajouter(DEBUT, OPERATIONS["filtrer"].ecrire("v", {"formule": f'ET([ht] < 8; {f}; [taux] > 0)'}))
    assert script.etapes(remonter.retirer(reuni, "v", f))[-1].params == {"formule": "ET([ht] < 8; [taux] > 0)"}
    # Un filtre posé avant que la table soit refaite ne concerne plus ce que l'on voit.
    refait = avec + "v = v.group_by([\"tva\"]).agg(pl.len().alias(\"n\"))\nv = pl.scan_parquet(\"/x/b.parquet\")\n"
    assert remonter.retirer(refait, "v", f) is None
