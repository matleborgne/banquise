import datetime as dt
import json
import subprocess
import sys

import polars as pl
import pytest

from banquise import importer, moteur, script


@pytest.fixture(autouse=True)
def session():
    moteur.nettoyer_cache(set())
    moteur.SESSION = moteur.Session()


def executer(code, **q):
    r = moteur.traiter({"op": "executer", "code": code, **q})
    assert "echec" not in r, r
    return r


def convertir(r):
    for s in r["sources"]:
        c = moteur.traiter({"op": "convertir", **s})
        assert "echec" not in c, c


@pytest.fixture
def ventes(tmp_path):
    f = tmp_path / "ventes été.csv"
    f.write_text("cp;montant;date;qte;région\n01000;1,5;03/02/2024;1;Ain\n75001;2;13/02/2024;NA;Île\n", encoding="cp1252")
    return f


def test_import_complet(ventes):
    l = importer.analyser(str(ventes))
    assert (l.encodage, l.separateur, l.virgule, l.nuls) == ("cp1252", ";", True, ["NA"])
    assert [(c.nom, c.type) for c in l.colonnes] == [("cp", "String"), ("montant", "Float64"), ("date", "Date"), ("qte", "Int64"), ("région", "String")]
    ligne = importer.ecrire("v", l)
    assert importer.lire(ligne) == ("v", l)
    code = script.ajouter("", ligne)
    attendu = [["01000", 1.5, "2024-02-03", 1, "Ain"], ["75001", 2.0, "2024-02-13", None, "Île"]]
    r = executer(code)
    assert r["erreur"] is None and r["sources"][0]["pret"] is False
    assert r["apercu"]["lignes"] == attendu
    # Tant que seul le début est lisible, aucun total ne doit être donné.
    assert "préparation" in moteur.traiter({"op": "compter", "code": code, "table": "v"})["echec"]["message"]
    convertir(r)
    r = executer(code)
    assert r["sources"][0]["pret"] is True
    assert r["apercu"]["lignes"] == attendu
    assert moteur.traiter({"op": "compter", "code": code, "table": "v"})["lignes"] == 2

    # Le script seul, sans l'application, donne le même résultat.
    sortie = subprocess.run([sys.executable, "-c", code + "\nprint(v.collect().rows())"], capture_output=True, text=True, check=True).stdout
    assert eval(sortie, {"datetime": dt}) == [("01000", 1.5, dt.date(2024, 2, 3), 1, "Ain"), ("75001", 2.0, dt.date(2024, 2, 13), None, "Île")]


def test_cache_perime(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("a\n1\n")
    code = script.ajouter("", importer.ecrire("t", importer.analyser(str(f))))
    convertir(executer(code))
    assert executer(code)["sources"][0]["pret"]
    f.write_text("a\n1\n2\n")
    r = executer(code)
    assert not r["sources"][0]["pret"] and len(r["apercu"]["lignes"]) == 2


def test_colonne_a_relire_en_texte(tmp_path):
    """Une valeur imprévue hors des extraits est expliquée, et la colonne peut passer en texte."""
    f = tmp_path / "a.csv"
    f.write_text("qte;d\n1;01/01/2024\n2;01/01/2024\n")
    ligne = importer.ecrire("t", importer.analyser(str(f)))
    f.write_text("qte;d\n1;01/01/2024\nx;99/01/2024\n")
    code = script.ajouter("", ligne)
    e = executer(code)["erreur"]
    assert e["lecture"] and e["colonne"] == "qte"
    ligne = importer.en_texte(ligne, "qte")
    e = executer(script.ajouter("", ligne))["erreur"]
    assert e["colonne"] == "d", e
    ligne = importer.en_texte(ligne, "d")
    assert executer(script.ajouter("", ligne))["apercu"]["lignes"][1] == ["x", "99/01/2024"]


def test_types_devines(tmp_path):
    def types(texte):
        f = tmp_path / "x.csv"
        f.write_text(texte)
        l = importer.analyser(str(f))
        pl.scan_csv(f, separator=l.separateur).collect_schema()
        return [(c.type, c.format) for c in l.colonnes]

    assert types("a,b\n1.5,x\n2,\n") == [("Float64", ""), ("String", "")]
    assert types("a,b\n01/31/2024,2024-01-01 10:00\n02/01/2024,2024-01-01 11:00\n") == [("Date", "%m/%d/%Y"), ("Datetime", "%Y-%m-%d %H:%M")]
    assert types("a;b\n99999999999999999999;31/02/2024\n") == [("String", ""), ("String", "")]
    assert types('a;qte\n"x;\ny";1\n') == [("String", ""), ("Int64", "")]


def test_gros_fichier_echantillonne(tmp_path):
    f = tmp_path / "gros.csv"
    n = 2_000_000
    pl.DataFrame({"qte": range(n)}).with_columns(x=pl.when(pl.col("qte") > n * 0.6).then(pl.lit("abc")).otherwise(pl.lit("1"))).write_csv(f)
    assert f.stat().st_size > importer.EXTRAITS * importer.TAILLE_EXTRAIT
    assert [c.type for c in importer.analyser(str(f)).colonnes] == ["Int64", "String"]


def test_erreur_a_la_bonne_ligne():
    code = 'import polars as pl\na = pl.LazyFrame({"x": [1]})\nb = a.select("y")\nc = a.head(1)\n'
    r = executer(code)
    assert r["erreur"]["ligne"] == 3 and "« y »" in r["erreur"]["message"]
    assert [t["nom"] for t in r["tables"]] == ["a"]
    assert executer("x = (")["erreur"]["ligne"] == 1
    assert executer("def f():\n    return zz\n\nf()")["erreur"]["ligne"] == 2


def test_code_libre():
    code = 'import polars as pl\nl = [1]\nl.append(2)\nt = pl.DataFrame({"x": l})\nprint("bonjour")\nt["x"].sum()\n'
    r = executer(code)
    assert r["sortie"] == "bonjour\n3\n" and r["apercu"]["lignes"] == [[1], [2]]
    # Rejouer une fin modifiée ne doit pas ajouter deux fois à la liste.
    r = executer(code.replace("sum()", "len()"))
    assert r["sortie"] == "bonjour\n2\n"
    r = executer(code.replace("append(2)", "append(5)"))
    assert r["apercu"]["lignes"] == [[1], [5]]


def test_etat_reutilise(tmp_path):
    temoin = tmp_path / "temoin"
    code = f'import polars as pl\nopen({str(temoin)!r}, "a").write("x")\nt = pl.LazyFrame({{"x": [1]}})\nt = t.head(1)\n'
    executer(code)
    executer(code + "t = t.head(2)\n")
    assert temoin.read_text() == "x"


def test_jusqua():
    code = 'import polars as pl\nt = pl.LazyFrame({"x": [1, 2]})\nt = t.head(1)\n'
    assert len(executer(code, jusqua=2)["apercu"]["lignes"]) == 2
    assert len(executer(code)["apercu"]["lignes"]) == 1


def test_mesures():
    code = 'import polars as pl\nt = pl.LazyFrame({"x": [1, 2, 2, None], "s": ["a", "b", "b", None], "l": [[1], [2], [3], None]})\n'
    q = {"code": code, "table": "t"}
    assert moteur.traiter({"op": "compter", **q})["lignes"] == 4
    r = moteur.traiter({"op": "valeurs", "colonne": "s", **q})
    assert r["valeurs"][0] == "b" and not r["tronque"]
    for c in "xsl":
        r = moteur.traiter({"op": "statistiques", "colonne": c, **q})
        assert dict(r["mesures"])["Vides"] == 1, r


@pytest.mark.parametrize("genre", ["csv", "xlsx", "parquet"])
def test_export(tmp_path, genre):
    code = 'import polars as pl\nt = pl.LazyFrame({"x": [1.5, 2.5], "é": ["a", "b"]})\n'
    f = tmp_path / f"s.{genre}"
    r = moteur.traiter({"op": "exporter", "code": code, "table": "t", "chemin": str(f)})
    assert r.get("taille"), r
    if genre == "csv":
        assert f.read_text(encoding="utf-8-sig") == "x;é\n1,5;a\n2,5;b\n"
    else:
        lu = pl.read_excel(f) if genre == "xlsx" else pl.read_parquet(f)
        assert lu.rows() == [(1.5, "a"), (2.5, "b")]
    assert [x.name for x in tmp_path.iterdir()] == [f.name]


def test_excel(tmp_path):
    f = tmp_path / "c.xlsx"
    pl.DataFrame({"a": [1, 2]}).write_excel(f, worksheet="Mes données")
    assert moteur.traiter({"op": "source", "genre": "excel", "chemin": str(f), "options": {}})["choix"] == ["Mes données"]
    code = f'import polars as pl\nt = pl.read_excel("{f.as_posix()}", sheet_name="Mes données").lazy()\n'
    r = executer(code)
    assert r["apercu"]["lignes"] == [[1], [2]]
    convertir(r)
    r = executer(code)
    assert r["sources"][0]["pret"] and r["apercu"]["lignes"] == [[1], [2]]


def test_export_echoue_sans_ecraser(tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("ancien")
    code = 'import polars as pl\nt = pl.LazyFrame({"x": ["a"]}).with_columns(pl.col("x").cast(pl.Int64))\n'
    assert "echec" in moteur.traiter({"op": "exporter", "code": code, "table": "t", "chemin": str(f)})
    assert f.read_text() == "ancien" and len(list(tmp_path.iterdir())) == 1


def test_dialogue():
    p = subprocess.Popen([sys.executable, "-m", "banquise.moteur"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    code = 'import os, polars as pl\nos.system("echo pollution")\nt = pl.DataFrame({"x": [1]})\ninput()\n'
    out, _ = p.communicate(json.dumps({"id": 7, "op": "executer", "code": code}) + "\n", timeout=30)
    pret, r = map(json.loads, out.splitlines())
    assert pret["polars"] == pl.__version__
    assert r["id"] == 7 and r["erreur"]["ligne"] == 4 and r["tables"][0]["nom"] == "t"


def test_apercu_garde_en_memoire(monkeypatch):
    code = 'import polars as pl\nt = pl.LazyFrame({"x": [1, 2]})\n'
    calculs = []
    original = moteur._calculer
    monkeypatch.setattr(moteur, "_calculer", lambda lf: calculs.append(1) or original(lf))
    a = executer(code)["apercu"]
    assert executer("#: t[x] = 0\n" + code)["apercu"] == a and len(calculs) == 1
    executer(code, forcer=True)
    assert len(calculs) == 2
    executer(code + "t = t.head(1)\n")
    assert len(calculs) == 3


def test_apercu_refait_apres_code_libre():
    code = 'import polars as pl\nl = [1]\nt = pl.DataFrame({"x": l})\nl.append(2)\n'
    assert executer(code)["apercu"]["lignes"] == [[1]]
    code2 = code + 't = pl.DataFrame({"x": l})\n'
    assert executer(code2)["apercu"]["lignes"] == [[1], [2]]


def test_export_formats_lignes_et_classeur(tmp_path):
    import openpyxl

    code = 'import polars as pl\nimport datetime as dt\nt = pl.LazyFrame({"m": [1.5, -2.5], "d": [dt.date(2026, 1, 2)] * 2})\nu = t.head(1)\n'
    f = tmp_path / "c.xlsx"
    r = moteur.traiter({"op": "exporter", "code": code, "table": "t", "chemin": str(f), "lignes": 1, "formats": {"m": '#,##0.00"€"', "zz": "0"}})
    assert r.get("taille"), r
    ws = openpyxl.load_workbook(f).active
    assert ws.max_row == 2 and ws["A2"].number_format == '#,##0.00"€"' and ws["B2"].number_format == "dd/mm/yyyy"
    r = moteur.traiter({"op": "exporter", "code": code, "tables": ["t", "u"], "chemin": str(f), "formats": {"t": {"m": "0.0"}}})
    assert r.get("taille"), r
    c = openpyxl.load_workbook(f)
    assert c.sheetnames == ["t", "u"] and c["t"].max_row == 3 and c["t"]["A2"].number_format == "0.0"
    assert moteur._noms_feuilles(["a" * 40, "a" * 41])["a" * 41] == "a" * 29 + "_2"


def test_statistiques_vue():
    code = 'import polars as pl\nt = pl.LazyFrame({"n": [1, 2, None], "s": ["a", "a", "b"], "l": [[1], [2], [3]], "o": [True, None, None]} | {f"c{i}": [i] * 3 for i in range(60)})\n'
    r = moteur.traiter({"op": "statistiques_vue", "code": code, "table": "t"})
    assert r["lignes"] == 3 and len(r["colonnes"]) == 64
    n, s, liste, o = (c["mesures"] for c in r["colonnes"][:4])
    assert n == {"vides": 1, "differentes": 2, "somme": 3, "moyenne": 1.5, "ecart": pytest.approx(0.7071, abs=1e-3), "minimum": 1, "maximum": 2}
    assert s["minimum"] == "a" and s["differentes"] == 2 and liste == {"vides": 0} and o["vides"] == 2
    assert r["colonnes"][63]["mesures"]["somme"] == 177


def test_export_de_la_vue_et_des_statistiques(tmp_path):
    import openpyxl

    code = 'import polars as pl\nt = pl.LazyFrame({"a": [1], "b": [2], "c": [3]})\n'
    f = tmp_path / "v.csv"
    r = moteur.traiter({"op": "exporter", "code": code, "table": "t", "colonnes": ["c", "a"], "chemin": str(f)})
    assert r.get("taille") and f.read_text("utf-8-sig") == "c;a\n3;1\n"
    contenu = {"op": "exporter", "titres": ["x", "y"], "contenu": [["=1+1", 2.5], ["b", None]], "chemin": str(tmp_path / "s.xlsx")}
    assert moteur.traiter(contenu).get("taille")
    ws = openpyxl.load_workbook(tmp_path / "s.xlsx").active
    assert [[c.value for c in x] for x in ws.rows] == [["x", "y"], ["=1+1", 2.5], ["b", None]] and ws["A2"].data_type == "s"
    assert moteur.traiter(contenu | {"chemin": str(tmp_path / "s.csv")}).get("taille")
    assert (tmp_path / "s.csv").read_text("utf-8-sig").splitlines() == ["x;y", "=1+1;2,5", "b;"]


def test_excel_en_texte(tmp_path):
    f = tmp_path / "c.xlsx"
    pl.DataFrame({"a": [1, 2], "d": [1.5, None]}).write_excel(f, worksheet="F")
    code = f'import polars as pl\nt = pl.read_excel("{f.as_posix()}", sheet_name="F", infer_schema_length=0).lazy()\n'
    r = executer(code)
    assert r["apercu"]["colonnes"] == [["a", "String"], ["d", "String"]] and r["apercu"]["lignes"] == [["1", "1.5"], ["2", None]]
    convertir(r)
    assert executer(code)["apercu"]["lignes"] == [["1", "1.5"], ["2", None]]


def test_references_repetees():
    code = 'import polars as pl\nt = pl.LazyFrame({"a": [1, 1, 2, 2, None, None], "b": [1, 2, 3, 3, 1, 2]})\n'
    assert moteur.traiter({"op": "repetees", "code": code, "table": "t", "colonne": "a", "valeur": "b"})["nombre"] == 1


def test_totaux_et_resume():
    code = (
        'import polars as pl\nimport datetime as dt\nt = pl.LazyFrame({"n": [1, 2, None, 5], "d": [dt.date(2025, 1, 2), None, dt.date(2024, 3, 4), None], "s": [None, "a", "", "b"]})\n'
        't = t.filter(pl.col("n") > 1)\n'
    )
    q = {"code": code, "table": "t"}
    assert moteur.traiter({"op": "total", "avant": 3, **q}) | {"id": 0} == {"id": 0, "lignes": 2, "avant": 4}
    assert moteur.traiter({"op": "total", "avant": None, "jusqua": 3, **q})["lignes"] == 4
    r = moteur.traiter({"op": "resumer", "resumer": ["s", "n", "d"], "jusqua": 3, **q})
    assert r["lignes"] == 4 and r["colonnes"] == [
        {"vides": 1}, {"vides": 1, "somme": 8, "moyenne": 8 / 3}, {"vides": 2, "premiere": "2024-03-04", "derniere": "2025-01-02"},
    ]


def test_choix_pour_un_filtre():
    code = (
        'import polars as pl\nimport datetime as dt\nt = pl.LazyFrame({"s": ["b", "A", "b", None, "é(", ""], "n": [3.5, 1.0, float("nan"), None, 1.0, 2.0],'
        ' "d": [dt.date(2024, 5, 6), None, None, None, None, dt.date(2023, 1, 2)], "l": [[1]] * 6})\n'
    )

    def choix(c, **q):
        return moteur.traiter({"op": "choix", "code": code, "table": "t", "colonne": c, **q})

    r = choix("s")
    assert r["valeurs"] == ["", "A", "b", "é(", None] and r["nombres"] == [1, 1, 2, 1, 1] and all(r["gardees"]) and not r["tronque"]
    assert choix("s", gardes=['pl.col("s") == "b"', 'pl.col("s").is_not_null()'])["gardees"] == [False, False, True, False, False]
    assert choix("s", recherche="É(")["valeurs"] == ["é("]
    r = choix("s", maximum=1)
    assert r["valeurs"] == ["b"] and r["tronque"]
    r = choix("n")
    assert r["valeurs"] == [1.0, 2.0, 3.5, None] and r["tronque"]
    assert choix("n", recherche="3,5")["valeurs"] == [3.5]
    assert choix("d", recherche="/2023")["valeurs"] == ["2023-01-02"]
    assert "echec" in choix("l")


@pytest.mark.parametrize(
    ("formule", "message"),
    [
        ("[x] * [t]", "deux types différents : un décimal et un texte"),
        ("[x] = [t]", "deux types différents"),  # le schéma seul l'accepterait
        ("ANNEE([t])", "pas possible sur un texte"),
        ("MAJUSCULE([x])", "attend un texte, pas un décimal"),
        ("[x] * 2", None),
        ("SOMME([x]) PAR [t]", None),
    ],
)
def test_essai_avant_ajout(tmp_path, formule, message):
    """Une étape impossible est refusée sans même regarder le résultat."""
    from banquise.operations import OPERATIONS

    pl.DataFrame({"x": [1.5, 2.5], "t": ["a", "b"]}).write_parquet(tmp_path / "t.parquet")
    code = script.ajouter("", f't = pl.scan_parquet("{tmp_path / "t.parquet"}")')
    code = script.ajouter(code, OPERATIONS["colonne"].ecrire("t", {"nom": "z", "formule": formule}))
    r = moteur.op_executer({"code": code, "table": "t", "limite": 0, "strict": True, "essai": 200})
    assert message in r["erreur"]["message"] if message else r["erreur"] is None


@pytest.mark.parametrize(("formule", "message"), [("[x] > 2", None), ("[x]", "demande une condition"), ("[x] * 2", "demande une condition"), ("[x] > \"a\"", "deux types différents")])
def test_un_filtre_demande_une_condition(tmp_path, formule, message):
    from banquise.operations import OPERATIONS

    pl.DataFrame({"x": [1.5, 2.5]}).write_parquet(tmp_path / "t.parquet")
    code = script.ajouter("", f't = pl.scan_parquet("{tmp_path / "t.parquet"}")')
    code = script.ajouter(code, OPERATIONS["filtrer"].ecrire("t", {"formule": formule}))
    r = moteur.op_executer({"code": code, "table": "t", "limite": 0, "strict": True, "essai": 200})
    assert message in r["erreur"]["message"] if message else r["erreur"] is None
