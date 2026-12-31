"""Importation : lignes et colonnes sautées, types d'après les noms, et formats autres que CSV."""

import json
import sqlite3
import struct

import polars as pl
import pytest

from banquise import importer, moteur, script, sources


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("BANQUISE_CACHE", str(tmp_path / "cache"))


def lire_source(chemin, genre, **options):
    r = moteur.traiter({"op": "source", "genre": genre, "chemin": str(chemin), "options": options})
    assert "echec" not in r, r
    s = sources.Source(str(chemin), r["genre"], r["options"], [importer.Colonne(**c) for c in r["colonnes"]], r["virgule"])
    return s, r


def executer(ligne):
    """Table obtenue par le script, seul puis avec la copie Parquet : les deux doivent être égales."""
    code = script.ajouter("", ligne)
    ns = {}
    exec(code, ns)
    direct = ns["t"].collect()
    q = {"op": "executer", "code": code, "table": "t", "limite": 1000}
    r = moteur.traiter(q)
    assert r["erreur"] is None, r["erreur"]
    assert len(r["sources"]) == 1 and r["sources"][0]["expression"] == ligne.split(" = ", 1)[1].replace("'", '"') or r["sources"]
    for s in r["sources"]:
        assert "echec" not in moteur.traiter({"op": "convertir", **s})
    r2 = moteur.traiter(q)
    assert r2["sources"][0]["pret"] and r2["apercu"]["lignes"] == r["apercu"]["lignes"]
    e = script.etapes(code)[-1]
    assert e.genre == "source" and e.cible == "t"
    return direct


def aller_retour(s):
    ligne = sources.ecrire("t", s)
    nom, relu = sources.lire(ligne)
    assert nom == "t" and sources.ecrire("t", relu) == ligne
    return ligne


# --- CSV ---


def test_lignes_et_colonnes_a_sauter(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("Rapport des ventes;;;;\nÉdité le 31/12/2025;;;;\n;;;;\n;Client;CodeArticle;Montant;\n;Durand;701000;12,50;\n;Petit;701001;3,00;\n")
    l = importer.analyser(str(f))
    assert l.sauter == 3 and l.entete
    assert [c.type for c in l.colonnes] == ["Ignorer", "String", "String", "Float64", "Ignorer"]
    ligne = importer.ecrire("t", l)
    assert "skip_lines=3" in ligne and ".drop([" in ligne and importer.lire(ligne) == ("t", l)
    df = executer(ligne)
    assert df.rows() == [("Durand", "701000", 12.5), ("Petit", "701001", 3.0)]
    # Un réglage donné est gardé.
    assert importer.analyser(str(f), sauter=0).sauter == 0
    with pytest.raises(importer.ImportErreur):
        importer.analyser(str(f), sauter=50)


def test_sans_titres(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("Durand;12,5;01/02/2024\nPetit;3,5;02/02/2024\nDurand;4,5;03/02/2024\n")
    l = importer.analyser(str(f))
    assert not l.entete and [c.type for c in l.colonnes] == ["String", "Float64", "Date"]
    ligne = importer.ecrire("t", l)
    assert importer.lire(ligne) == ("t", l) and executer(ligne).height == 3
    f.write_text("client;2023;2024\nDurand;1;2\nPetit;3;4\n")
    assert importer.analyser(str(f)).entete


@pytest.mark.parametrize(
    ("nom", "attendu"),
    [("Montant", "mesure"), ("MontantHT", "mesure"), ("TxTaxe", "mesure"), ("taux_tva", "mesure"), ("montantht", "mesure"), ("Quantité", "mesure"), ("QTE", "mesure"),
     ("NumPiece", "identifiant"), ("N° pièce", "identifiant"), ("CodeTaux", "identifiant"), ("codeclient", "identifiant"), ("SIRET", "identifiant"),
     ("id", "identifiant"), ("Piece", ""), ("Article", ""), ("Compte", ""), ("SoldeCompte", "mesure"), ("Version", "")],
)
def test_role(nom, attendu):
    assert importer.role(nom) == attendu


def test_types_selon_le_nom():
    def t(nom, *v):
        return importer._type(nom, set(v), False).type

    assert t("NumPiece", "1", "2") == t("Produit", "1", "2") == t("CodeTVA", "5.5", "20.0") == "String"
    assert t("Qte", "1", "2") == "Int64" and t("Inconnu", "1.5", "2") == "Float64"


# --- Largeur fixe ---


def test_largeur_fixe(tmp_path):
    f = tmp_path / "a.txt"
    corps = [("00012", "Durand SA", "12,50", "31/12/2025"), ("00013", "Élise et fils", "1234,00", "01/01/2026"), ("00014", "Petit", "7,25", "02/01/2026")] * 5
    entete = f"{'Code':<6}{'Nom':<16}{'Montant':>9} {'Date':<10}"
    f.write_bytes("\n".join(["Export du jour", entete, *(f"{a:<6}{b:<16}{c:>9} {d:<10}" for a, b, c, d in corps), ""]).encode("cp1252"))
    assert sources.est_fixe(str(f))
    encodage, lignes = sources.lignes_de(str(f))
    saut = sources.deviner_saut(lignes)
    assert encodage == "cp1252" and saut == 1
    coupes = sources.deviner_coupes(lignes[saut:])
    noms = sources.noms_fixes(sources.titres_fixes(lignes[saut:], coupes), len(coupes))
    assert noms == ["Code", "Nom", "Montant", "Date"]
    champs = [[a, b and b - a, n] for a, b, n in zip(coupes, [*coupes[1:], None], noms, strict=True)]
    s, _ = lire_source(f, "fixe", encodage=encodage, sauter=2, coupes=champs)
    assert [c.type for c in s.colonnes] == ["String", "String", "Float64", "Date"]
    df = executer(aller_retour(s))
    assert df.height == 15 and df.row(1)[1:3] == ("Élise et fils", 1234.0) and df["Code"][0] == "00012"


def test_coupes_collees():
    assert sources.deviner_coupes(["20251231DURAND 0012", "20260101PETIT  0013", "20260102LEROY  0014"]) == [0, 8, 15]
    assert sources.deviner_coupes(["31/12/2025   12,50", "01/01/2026    3,00"]) == [0, 10]  # un montant plus long tiendra
    assert sources.deviner_coupes(["A12", "B13", "C14"]) == [0]


def test_un_csv_n_est_pas_fixe(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("a;b\n1;2\n3;4\n")
    assert not sources.est_fixe(str(f))


# --- Autres formats ---


def test_excel(tmp_path):
    import xlsxwriter

    f = tmp_path / "a.xlsx"
    with xlsxwriter.Workbook(f) as c:
        w = c.add_worksheet("Mes données")
        w.write(1, 1, "Rapport")
        for i, x in enumerate(["CodeArticle", "Montant", "Quantité"]):
            w.write(4, 1 + i, x)
            for n in range(3):
                w.write(5 + n, 1 + i, [701000 + n, 10.5 + n, n][i])
    s, r = lire_source(f, "excel")
    assert r["choix"] == ["Mes données"] and r["options"]["sauter"] == 4
    assert [(c.nom, c.type) for c in s.colonnes] == [("CodeArticle", "String"), ("Montant", ""), ("Quantité", "")]
    df = executer(aller_retour(s))
    assert df.row(0) == ("701000", 10.5, 0)
    s, _ = lire_source(f, "excel", feuille="Mes données", sauter=5, entete=False)
    assert executer(aller_retour(s)).height == 3


def test_json(tmp_path):
    f = tmp_path / "a.json"
    objets = [{"code": i, "montant": i / 2, "adresse": {"ville": "Brest", "gps": {"lat": 1.5}}, "tags": ["a", "b"]} for i in range(1, 4)]
    f.write_text(json.dumps({"meta": {"n": 3}, "data": objets}))
    s, r = lire_source(f, "json")
    assert r["options"]["chemin"] == ["data"] and [c.nom for c in s.colonnes] == ["code", "montant", "adresse.ville", "adresse.gps.lat", "tags"]
    df = executer(aller_retour(s))
    assert df.schema["code"] == pl.String and df["adresse.gps.lat"][0] == 1.5 and df.height == 3
    f.write_text(json.dumps(objets))
    s, _ = lire_source(f, "json")
    assert executer(aller_retour(s)).height == 3
    f.write_text(json.dumps({"a": {"b": objets}}))
    s, r = lire_source(f, "json")
    assert r["options"]["chemin"] == ["a", "b"] and executer(aller_retour(s)).height == 3
    f.write_text("\n".join(map(json.dumps, objets)))
    s, r = lire_source(f, "json")
    assert r["genre"] == "ndjson" and executer(aller_retour(s)).height == 3


def test_xml(tmp_path):
    f = tmp_path / "a.xml"
    lignes = "".join(f'<vente id="{i}"><client>Élise &amp; fils</client><Montant>{i},50</Montant><art>a</art><art>b</art><l><v>Brest</v></l><vide/></vente>' for i in range(1, 4))
    f.write_text(f'<?xml version="1.0" encoding="UTF-8"?><x xmlns="urn:x"><jour>1</jour><ventes>{lignes}</ventes></x>', encoding="utf-8")
    s, r = lire_source(f, "xml")
    assert r["options"]["balise"] == "vente"
    df = executer(aller_retour(s))
    assert df.columns == ["id", "client", "Montant", "art", "l.v", "vide"]
    assert df.row(0) == ("1", "Élise & fils", 1.5, "a ; b", "Brest", None)
    f.write_text("<a><b></a>")
    assert "mal formé" in moteur.traiter({"op": "source", "genre": "xml", "chemin": str(f), "options": {}})["echec"]["message"]


def test_sqlite(tmp_path):
    f = tmp_path / "a b.db"
    b = sqlite3.connect(f)
    b.execute("create table ventes (NumPiece integer, montant real, client text)")
    b.executemany("insert into ventes values (?,?,?)", [(1, 1.5, "x"), (2, None, "y")])
    b.commit()
    b.close()
    assert sources.genre_de(str(f)) == "sqlite"
    s, r = lire_source(f, "sqlite")
    assert r["choix"] == ["ventes"] and executer(aller_retour(s)).rows() == [("1", 1.5, "x"), ("2", None, "y")]


def test_dbf(tmp_path):
    f = tmp_path / "a.dbf"
    champs = [(b"NOM", b"C", 6), (b"MONTANT", b"N", 7), (b"JOUR", b"D", 8)]
    tete = struct.pack("<B3sIHH20x", 3, b"\x7e\x0c\x1f", 3, 32 + 32 * 3 + 1, 1 + 21)
    descr = b"".join(struct.pack("<11sc4xBB14x", n, t, k, 2 if t == b"N" else 0) for n, t, k in champs)
    f.write_bytes(tete + descr + b"\r" + b" \xc9lise   12.5020251231" + b"*Efface   1.0020250101" + b" Petit    3.0020250101" + b"\x1a")
    s, _ = lire_source(f, "dbf")
    df = executer(aller_retour(s))
    assert [str(t) for t in df.dtypes] == ["String", "Float64", "Date"] and df["NOM"].to_list() == ["Élise", "Petit"]


def test_avro_et_fonction_modifiee(tmp_path):
    f = tmp_path / "a.avro"
    pl.DataFrame({"montant": [1.5], "code": [3]}).write_avro(f)
    s, _ = lire_source(f, "avro")
    assert executer(aller_retour(s)).rows() == [(1.5, "3")]
    # Une fonction d'aide que l'utilisateur a changée s'exécute telle quelle, sans copie.
    x = tmp_path / "a.xml"
    x.write_text("<a><b><c>1</c></b><b><c>2</c></b></a>")
    code = script.ajouter("", f't = lire_xml("{x.as_posix()}", "b")').replace("return pl.concat(lots, how=\"diagonal_relaxed\").lazy()", "return pl.concat(lots).lazy().head(1)")
    r = moteur.traiter({"op": "executer", "code": code, "table": "t", "limite": 10})
    assert r["sources"] == [] and r["apercu"]["lignes"] == [["1"]]
