"""Chercher une liste dans des libellés : tous les textes, pas seulement le premier."""

import os

import polars as pl
import pytest

from banquise import extraits, moteur, script
from banquise.operations import OPERATIONS, SaisieErreur

DEMO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demo")
P = {"dans": ["a", "b"], "autre": "produits", "cherche": "nom", "rend": "code", "nom": "trouve", "plusieurs": "reunir", "mots": False, "exact": False}
LIBELLES = pl.DataFrame({
    "a": ["Achat VIN ROUGE et vinaigre", "Crème brulée 4x10", "rien", None, "pain, coca-cola", ""],
    "b": ["creme", "", "bœuf haché", "Vin", None, None],
})
PRODUITS = pl.DataFrame({
    "nom": ["Vin", "vin rouge", "crème", " Boeuf ", "coca", "Coca-Cola", "", "VIN", None, "lait"],
    "code": ["V", "VR", "C", "B", "K", "K", "zz", "V2", "nn", "L"],
    "taux": [1.5, 2.0, 3.0, 4.0, 5.0, 5.0, 6.0, 7.0, 8.0, 9.0],
})


def source(p, table="l"):
    code = script.ajouter("", "l = l0.lazy()")
    return script.ajouter(script.ajouter(code, "produits = p0.lazy()"), OPERATIONS["reperer"].ecrire(table, p))


def calculer(**p):
    ns = {"l0": LIBELLES, "p0": PRODUITS}
    exec(source(P | p), ns)
    return ns["l"].collect(engine="streaming")


def test_tous_les_textes_sont_ramenes():
    assert calculer()["trouve"].to_list() == ["V ; VR ; C ; V2", "C", "B", "V ; V2", "K", None]
    assert calculer(rend="nom")["trouve"].to_list()[4] == "coca ; Coca-Cola"
    assert calculer(rend="taux")["trouve"].to_list()[:2] == ["1,5 ; 2 ; 3 ; 7", "3"]


def test_mots_entiers_et_casse():
    assert calculer(dans=["a"], rend="nom", mots=True)["trouve"].to_list() == ["Vin ; vin rouge", "crème", None, None, "coca ; Coca-Cola", None]
    ns = {"l0": pl.DataFrame({"a": ["vinaigre", "du vin.", "VIN-blanc"]}), "p0": PRODUITS}
    exec(source(P | {"dans": ["a"], "rend": "nom", "mots": True}), ns)
    assert ns["l"].collect()["trouve"].to_list() == [None, "Vin", "Vin"]
    assert calculer(rend="nom", exact=True)["trouve"].to_list()[:2] == ["VIN", None]


def test_une_ligne_par_texte_garde_le_type_et_les_lignes_sans_resultat():
    d = calculer(rend="taux", plusieurs="lignes")
    assert d.schema["trouve"] == pl.Float64 and d["trouve"].to_list() == [1.5, 2.0, 3.0, 7.0, 3.0, 4.0, 1.5, 7.0, 5.0, None]
    assert calculer(rend="taux", plusieurs="premiere")["trouve"].to_list() == [1.5, 3.0, 4.0, 1.5, 5.0, None]


@pytest.mark.parametrize("plusieurs", ["reunir", "lignes", "premiere"])
def test_liste_vide(plusieurs):
    ns = {"l0": LIBELLES, "p0": PRODUITS.clear()}
    exec(source(P | {"plusieurs": plusieurs}), ns)
    assert ns["l"].collect()["trouve"].to_list() == [None] * 6


@pytest.mark.parametrize("p", [{}, {"mots": True, "exact": True, "plusieurs": "lignes"}, {"nom": 'à "b"', "dans": ["a"]}])
def test_l_etape_se_relit_et_suit_les_noms(p):
    s = source(P | p)
    e = script.etapes(s)[-1]
    assert e.operation == "reperer" and e.params == P | p and (e.table, e.cible) == ("l", "l")
    assert s.count("def reperer") == 1 and script.ajouter(s, OPERATIONS["reperer"].ecrire("l", P | {"nom": "x"})).count("def reperer") == 1
    change = script.etapes(script.renommer_table(s, "produits", "articles"))[-1]
    assert change.params["autre"] == "articles" and "produits" not in script.renommer_table(s, "produits", "articles")
    assert "pipe(reperer, produits" in extraits.extraire(s, "l", ["l", "produits"]).texte


def test_ce_qui_manque_est_dit():
    with pytest.raises(SaisieErreur, match="déjà un champ"):
        OPERATIONS["reperer"].completer(P | {"nom": "a"}, [("a", "String")], [("nom", "String")])
    with pytest.raises(SaisieErreur, match="au moins un champ"):
        OPERATIONS["reperer"].completer(P | {"dans": []}, [], [])


def test_demo_dans_le_moteur():
    code = script.ajouter("", f'produits = pl.scan_csv("{DEMO}/produits.csv", separator=";")')
    code = script.ajouter(code, f'libelles = pl.scan_csv("{DEMO}/libelles.csv", separator=";", decimal_comma=True)')
    p = P | {"dans": ["libelle", "note"], "cherche": "produit", "rend": "produit", "nom": "produits_cites", "mots": True}
    r = moteur.op_executer({"code": script.ajouter(code, OPERATIONS["reperer"].ecrire("libelles", p)), "table": "libelles", "limite": 300, "strict": True, "essai": 200})
    assert r["erreur"] is None
    trouves = [x[-1] for x in r["apercu"]["lignes"]]
    assert sum(x is not None and " ; " in x for x in trouves) > 50 and None in trouves
