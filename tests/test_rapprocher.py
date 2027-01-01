import pytest

from banquise.rapprocher import IGNORE, Plan, note_nom, rapprocher, termes


def titre(nom, famille="mots", fichiers=10, rang=0.0, **plus):
    genre = {"date": "Date", "chiffres": "Float64", "mots": "String", "libre": "String", "vide": ""}[famille]
    return {"titre": nom, "famille": famille, "type": genre, "fichiers": fichiers, "rang": rang, "valeurs": [], "formes": {}, "mediane": 100.0 if famille == "chiffres" else None, "entiers": 0.0, "sans_titre": False, **plus}


def groupes(r):
    """Ensembles de titres réunis."""
    champs = {}
    for t, v in r["titres"].items():
        champs.setdefault(v["champ"], set()).add(t)
    return {frozenset(x) for x in champs.values()}


@pytest.mark.parametrize("a,b", [
    ("Montant HT", "MT_HT"), ("montantht", "Montant H.T."), ("N° facture", "Invoice Number"), ("Qté", "Quantity"), ("Dt_Echeance", "Date d'échéance"), ("CodeClient", "Cd cli"),
    ("Désignation", "Libellé"), ("Code postal", "CP postal"), ("Fournisseur", "Fournisseurs"), ("Numero commande", "N° de cde"),
])
def test_noms_equivalents(a, b):
    assert note_nom(a, b) >= 0.9


@pytest.mark.parametrize("a,b", [
    ("Montant HT", "Montant TTC"), ("Date facture", "Date échéance"), ("Nom client", "Nom fournisseur"), ("Débit", "Crédit"), ("Nom", "Prénom"), ("Code client", "Code produit"),
    ("Date début", "Date fin"), ("Prix unitaire", "Quantité"),
])
def test_noms_opposes(a, b):
    assert note_nom(a, b) < 0.5


def test_termes():
    assert termes("Dt_Facture") == termes("Date de la facture") == {"date", "facture"}


def test_jamais_deux_titres_d_un_meme_fichier():
    t = {"date": titre("Date", "date"), "date saisie": titre("Date saisie", "date"), "dt": titre("Dt", "date", 2)}
    r = rapprocher(t, [(frozenset({"date", "date saisie"}), 10), (frozenset({"dt"}), 2)])
    assert groupes(r) == {frozenset({"date", "dt"}), frozenset({"date saisie"})}


def test_valeurs_communes():
    v = ["bretagne", "normandie", "corse", "alsace"]
    t = {"région": titre("Région", valeurs=v), "zone": titre("Zone", fichiers=3, valeurs=v[:3]), "nom": titre("Nom", valeurs=["a", "b", "c"])}
    r = rapprocher(t, [(frozenset({"région", "nom"}), 10), (frozenset({"zone"}), 3)])
    assert frozenset({"région", "zone"}) in groupes(r)
    assert r["titres"]["zone"]["confiance"] == "douteux" and "bretagne" in r["titres"]["zone"]["raison"]


def plan():
    titres = {"date": titre("Date", "date", 12), "montant ht": titre("Montant HT", "chiffres", 10, 0.5), "base": titre("Base", "chiffres", 2, 0.5, mediane=10_000.0), "ville": titre("Ville", fichiers=10, rang=0.8)}
    return Plan({"titres": titres, "ensembles": [[["date", "montant ht", "ville"], 10], [["date", "base"], 2]]})


def test_corrections():
    p = plan()
    ht = p.titres["montant ht"]["champ"]
    p.deplacer("base", ht)
    assert p.couverture(ht) == 12 and "100 fois plus grandes" in p.alertes(ht)[0]
    nouveau = p.deplacer("base", None)
    assert p.champ(nouveau)["nom"] == "Base" and p.couverture(ht) == 10
    assert p.nommer(nouveau, "montant ht") and not p.nommer(nouveau, "Base HT")
    p.deplacer("base", IGNORE)
    assert p.champ(nouveau) is None
    p.fusionner(p.titres["ville"]["champ"], ht)
    assert "ensemble dans 10 fichiers" in p.alertes(ht)[0]


def test_modele_repris():
    p = plan()
    ht = p.titres["montant ht"]["champ"]
    p.deplacer("base", ht)
    p.nommer(ht, "Hors taxes")
    p.deplacer("ville", IGNORE)
    q = plan()
    q.infos["mt ht"] = titre("Mt HT", "chiffres", 4)
    q.ensembles.append((frozenset({"mt ht"}), 4))
    q.reprendre(p.modele())
    assert [c["nom"] for c in q.champs] == ["Date", "Hors taxes"]
    assert {q.infos[t]["titre"] for t in q.titres_de(q.titres["base"]["champ"])} == {"Montant HT", "Base", "Mt HT"}
    assert q.titres["ville"]["champ"] == IGNORE and not q.a_verifier()
    with pytest.raises(ValueError, match="modèle"):
        q.reprendre({"banquise": 1})
