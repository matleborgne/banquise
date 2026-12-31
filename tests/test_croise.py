"""Tableau croisé à quatre zones : le code écrit se relit, et donne les bons totaux."""

from datetime import date

import polars as pl
import pytest

from banquise import extraits, moteur, script
from banquise.operations import OPERATIONS, SaisieErreur

OP = OPERATIONS["croise"]
T = pl.LazyFrame({
    "client": ["a", "a", "b", "b", None], "region": ["N", "S", "N", None, "N"], "an": [2025, 2026, 2025, 2025, 2026],
    "jour": [date(2025, 1, 2), date(2026, 3, 4), date(2025, 1, 2), None, date(2026, 3, 4)], "actif": [True, False, True, True, None],
    "ht": [1.0, 2.0, 4.0, 8.0, 16.0], "ttc": [2.0, 3.0, 5.0, 9.0, 17.0],
})
HT, TTC = ({"colonne": c, "fonction": "sum", "nom": f"Somme de {c}"} for c in ("ht", "ttc"))


def p(index=(), colonnes=(), titres=(), valeurs=(HT,), total=False, filtre=""):
    return {"filtre": filtre, "index": list(index), "colonnes": list(colonnes), "titres": [list(t) for t in titres], "valeurs": list(valeurs), "total": total}


def lancer(params):
    code = OP.ecrire("t", params, "u")
    ns = {"pl": pl, "t": T}
    exec(code, ns)
    return code, ns["u"].collect()


def test_deux_lignes_deux_colonnes_deux_valeurs():
    code, r = lancer(p(["client", "an"], ["region"], [["N"], ["S"], [None]], [HT, TTC], True))
    assert r.columns == [
        "client", "an", "N - Somme de ht", "N - Somme de ttc", "S - Somme de ht", "S - Somme de ttc", "(vide) - Somme de ht", "(vide) - Somme de ttc",
        "Total général - Somme de ht", "Total général - Somme de ttc",
    ]
    assert r.row(3) == ("b", 2025, 4.0, 5.0, 0.0, 0.0, 8.0, 9.0, 12.0, 14.0)
    assert r["Total général - Somme de ht"].sum() == 31


@pytest.mark.parametrize("params", [
    p(["client"], ["region"], [["N"], ["S"]]),
    p(["client", "an"], ["region", "an"], [["N", 2025], ["S", 2026], [None, 2025]], [HT, TTC], True),
    p(["client"], ["jour"], [[date(2025, 1, 2)], [None]], total=True),
    p(["client"], ["ht"], [[5.5], [20.0], [-1.0], [None]], total=True),
    p(valeurs=[]),
    p(["client", "region"], valeurs=[]),
    p(["client"]),
    p(valeurs=[], filtre="[ht] > 1"),
    p([], ["actif"], [[True], [False], [None]], [HT, HT | {"fonction": "mean", "nom": "Moyenne"}]),
    p(["client"], filtre='[region] = "N"'),
    p(["client", "region"], valeurs=[HT, {"colonne": "client", "fonction": "count", "nom": "Nombre de client"}], filtre="ET([ht] > 1; [an] = 2025)"),
    p(["client"], ["region"], [["N"]], [HT | {"fonction": f, "nom": ""} for f in ("sum",)], filtre="[ht] > 1"),
])
def test_aller_retour(params):
    code, _ = lancer(params)
    e = script.etapes(code)[0]
    assert e.operation == "croise" and e.table == "t" and e.cible == "u", code
    attendu = params if len(params["valeurs"]) > 1 or not params["colonnes"] else params | {"valeurs": [params["valeurs"][0] | {"nom": ""}]}
    assert e.params == attendu
    assert OP.ecrire("t", e.params, "u") == code


def test_toutes_les_fonctions():
    for f, _ in OP.FONCTIONS:
        code, r = lancer(p(["client"], ["region"], [["N"], ["S"]], [{"colonne": "ht", "fonction": f, "nom": ""}]))
        assert r.columns == ["client", "N", "S"] and script.etapes(code)[0].params["valeurs"][0]["fonction"] == f


def test_refus():
    with pytest.raises(SaisieErreur, match="Deux colonnes"):
        OP.ecrire("t", p(["client"], valeurs=[HT, HT]), "u")
    with pytest.raises(SaisieErreur, match="Aucune valeur"):
        OP.ecrire("t", p(["client"], ["region"]), "u")


def test_combinaisons(tmp_path):
    T.collect().write_parquet(tmp_path / "t.parquet")
    q = {"op": "combinaisons", "code": f'import polars as pl\nt = pl.scan_parquet("{tmp_path.as_posix()}/t.parquet")\n', "table": "t"}
    r = moteur.traiter(q | {"colonnes": ["jour", "region"]})
    assert r["valeurs"] == [["2025-01-02", "N"], ["2026-03-04", "N"], ["2026-03-04", "S"], [None, None]] and r["types"] == ["Date", "String"]
    r = moteur.traiter(q | {"colonnes": ["ht"]})  # un nombre décimal, comme un taux, va aussi en colonnes
    assert r["types"] == ["Float64"] and len(r["valeurs"]) > 1


def test_zones():
    pytest.importorskip("gi")
    from banquise.croise import Zones, anciens_params

    z = Zones({c: str(t) for c, t in T.collect_schema().items()}, {"index": ["client", "region"]})
    z.placer("region", "colonnes", None, ("lignes", 1))
    z.cocher("ht", True)
    z.cocher("an", True)
    assert (z.lignes, z.colonnes, z.noms("valeurs")) == (["client"], ["region"], ["ht", "an"])
    z.placer("an", "lignes", 0, ("valeurs", 1))
    assert z.lignes == ["an", "client"] and z.noms("valeurs") == ["ht"]
    z.placer("an", "lignes", 2, ("lignes", 0))
    assert z.lignes == ["client", "an"]
    z.placer("client", "filtres")
    assert z.lignes == ["an"] and z.filtres == ["client"]
    z.conditions |= {"client": 'ET([client] = "a"; [client] <> "b")', "an": "[an] = 2025"}
    assert z.filtre() == 'ET([client] = "a"; [client] <> "b"; [an] = 2025)'
    relu = Zones(z.types, z.params([["N"]], True))
    assert relu.filtres == ["client"] and relu.filtre() == z.filtre() and relu.lignes == ["an"]
    z.cocher("client", False)
    assert z.filtre() == "[an] = 2025"
    ancien = Zones(z.types, anciens_params({"index": ["client"], "colonne": "region", "titres": ["N"], "valeur": "ht", "fonction": "max"}))
    assert ancien.valeurs == [{"colonne": "ht", "fonction": "max", "nom": ""}] and ancien.colonnes == ["region"]


def test_vide_puis_lignes_seules():
    """Le tableau croisé naît vide ; avec des lignes seules, il liste leurs valeurs."""
    code, r = lancer(p(valeurs=[]))
    assert code == "u = t.select()  # tableau croisé" and r.columns == [] and script.etapes(code)[0].detail == "vide"
    _, r = lancer(p(["client"], valeurs=[]))
    assert r.columns == ["client"] and set(r["client"]) == set(T.collect()["client"]) and r.height == r["client"].n_unique()


def test_marque_distingue_du_regroupement():
    code, _ = lancer(p(["client"]))
    assert script.etapes(code)[0].operation == "croise"
    assert script.etapes(code.split("  #")[0])[0].operation == "regrouper"
    ancien = code.split("  #")[0].replace("t.group_by", 't.filter(pl.col("ht") > 1).group_by') + "  # filtre : [ht] > 1"  # versions précédentes
    assert script.etapes(ancien)[0].operation == "croise"


def test_rafraichir():
    entete = 'import polars as pl\nt = pl.scan_csv("a.csv")\n'
    croise = "u = t.select()  # tableau croisé\n"
    tri, calcul = 'u = u.sort(["a"])\n', 't = t.with_columns((pl.col("a") + 1).alias("b"))  # b = [a] + 1\n'
    assert extraits.rafraichir(entete + croise + calcul + tri, "u") == entete + calcul + croise + tri
    assert extraits.rafraichir(entete + calcul + croise + tri, "u") == entete + calcul + croise + tri
    boucle = entete + croise + 't = t.join(u, on="a")\n'
    assert extraits.rafraichir(boucle, "u") == boucle
