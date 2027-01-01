import datetime
import os

import fichiers_heterogenes as fictifs
import polars as pl
import pytest

from banquise import assemblage
from banquise.assemblage import Assemblage, lire_date, lire_nombre, profil, trouver_titres
from banquise.rapprocher import Plan

J = datetime.date


@pytest.fixture(autouse=True)
def _cache(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("BANQUISE_CACHE", str(tmp_path_factory.mktemp("cache")))


def analyser(dossier, **options):
    a = Assemblage()
    r = a.analyser([str(dossier)], **options)
    return a, r, Plan(r)


def assembler(a, r, plan, sortie, **q):
    return a.assembler({"etat": r["etat"], "plan": plan.donnees(), "destination": str(sortie), "options": {"fichier": True, "ligne": True}, "modele": plan.modele(), **q})


def tout(tmp_path, fichiers, types=None, **q):
    """Écrit ces fichiers, les assemble sans rien corriger et rend la table, le bilan et le plan."""
    d = tmp_path / "entree"
    d.mkdir()
    for nom, contenu in fichiers.items():
        (d / nom).write_bytes(contenu.encode() if isinstance(contenu, str) else contenu)
    a, r, plan = analyser(d)
    for nom, t in (types or {}).items():
        next(c for c in plan.champs if c["nom"] == nom)["type"] = t
    bilan = assembler(a, r, plan, tmp_path / "sortie.parquet", **q)
    return pl.read_parquet(tmp_path / "sortie.parquet"), bilan, plan


def test_toutes_les_presentations_donnent_la_table_exacte(tmp_path):
    attendu = fictifs.ecrire(tmp_path / "entree", 60)
    a, r, plan = analyser(tmp_path / "entree")
    noms = ["Date facture", "N° facture", "Client", "Code client", "Région", "Quantité", "Montant HT", "Montant TTC", "Date échéance"]
    assert {c["nom"] for c in plan.champs} == set(noms)
    assert not r["illisibles"]
    bilan = assembler(a, r, plan, tmp_path / "sortie.parquet")
    juste = pl.DataFrame([(f, *(x[c] for c in fictifs.CHAMPS)) for f, x in attendu], schema=["fichier", *noms], orient="row", infer_schema_length=None)
    lu = pl.read_parquet(tmp_path / "sortie.parquet")
    lu = lu.with_columns(pl.col("fichier").str.split(" › ").list.first()).select(juste.columns)
    assert lu.schema == juste.schema
    cles = ["fichier", "N° facture", "Montant HT"]
    assert lu.sort(cles).equals(juste.sort(cles))
    assert bilan["lignes"] == len(attendu) and not bilan["illisibles"] and not bilan["echecs"]
    controle = pl.read_csv(bilan["controle"], separator=";")
    assert set(controle["motif"]) == {"ligne de total", "une seule case remplie", "titres répétés"}


DATES = {
    "03/02/2024": J(2024, 2, 3), "3.2.24": J(2024, 2, 3), "2024-02-03": J(2024, 2, 3), "2024/2/3": J(2024, 2, 3), "3 février 2024": J(2024, 2, 3), "03-févr.-24": J(2024, 2, 3),
    "1er mars 2024": J(2024, 3, 1), "samedi 3 août 2024": J(2024, 8, 3), "3 Dec 2023": J(2023, 12, 3), "February 3, 2024": J(2024, 2, 3), "2024-02-03T00:00:00Z": J(2024, 2, 3),
    "03/02/1998 00:00": J(1998, 2, 3), "3/2/98": J(1998, 2, 3), "20240203": J(2024, 2, 3), "03022024": J(2024, 2, 3), "45325": J(2024, 2, 3),
}


@pytest.mark.parametrize("texte", DATES)
def test_dates(texte):
    df = pl.DataFrame({"v": [texte, "31/02/2024", "abc", None]})
    assert df.select(assemblage.expr_date(pl.col("v"), "jma").alias("v"))["v"].dt.date().to_list() == [DATES[texte], None, None, None]
    assert profil("date", [texte])["famille"] == "date"


def test_date_americaine_et_heure():
    df = pl.DataFrame({"v": ["02/03/2024 14:05", "12/31/2023 8h30"]})
    assert df.select(assemblage.expr_date(pl.col("v"), "mja").alias("v"))["v"].to_list() == [datetime.datetime(2024, 2, 3, 14, 5), datetime.datetime(2023, 12, 31, 8, 30)]


@pytest.mark.parametrize("v", ["12/2024", "F2024-001", "01 02 03 04 05", "99/99/2024", "1.5", "12-34", "2024"])
def test_pas_une_date(v):
    assert lire_date(v) is None


NOMBRES = [
    ("1 234,50 €", ",", 1234.5), ("1.234,50", ",", 1234.5), ("1,234.50", ".", 1234.5), ("1'234.50", ".", 1234.5), ("(12,5)", ",", -12.5), ("12,5-", ",", -12.5), ("−3", ".", -3),
    ("$1,000", ".", 1000), ("12 %", ",", 12), ("1.5e3", ".", 1500), ("1\u202f000,0", ",", 1000), ("EUR 12.00", ".", 12), ("+7", ",", 7), (",5", ",", 0.5),
]


@pytest.mark.parametrize("texte,signe,valeur", NOMBRES)
def test_nombres(texte, signe, valeur):
    assert pl.DataFrame({"v": [texte, "abc"]}).select(assemblage.expr_nombre(pl.col("v"), signe).alias("v"))["v"].to_list() == [valeur, None]
    assert lire_nombre(texte) is not None


def test_ligne_de_titres():
    lignes = [["Rapport", "", ""], ["Agence", "Lyon", ""], ["", "", ""], ["Date", "Client", "Montant"], ["01/02/2024", "Martin", "12,5"], ["02/02/2024", "Petit", "3"]]
    assert trouver_titres(lignes)[0] == 3
    assert trouver_titres(lignes[4:])[0] is None


def test_separateur_de_milliers_ambigu(tmp_path):
    """« 1.234 » vaut mille deux cent trente-quatre si une autre valeur du fichier a une virgule décimale."""
    df, _, _ = tout(tmp_path, {"a.csv": "montant;prix\n1.234;2,50\n2.345;3,75\n9.999;4,10\n", "b.csv": "montant;prix\n1234;2.5\n2345;3.75\n10.5;4.1\n"})
    assert df["montant"].to_list() == [1234, 2345, 9999, 1234, 2345, 10.5]
    assert df["prix"].to_list() == [2.5, 3.75, 4.1] * 2


def test_jour_et_mois_suivent_le_fichier(tmp_path):
    """Un fichier américain sans jour au-dessus de 12 suit son autre colonne de dates."""
    df, bilan, _ = tout(tmp_path, {
        "a.csv": "date facture;date échéance;montant\n25/01/2024;25/02/2024;1\n26/01/2024;26/02/2024;2\n",
        "b.csv": "date facture;date échéance;montant\n01/02/2024;01/31/2024;3\n03/04/2024;04/30/2024;4\n",
    })
    assert df["date facture"].to_list() == [J(2024, 1, 25), J(2024, 1, 26), J(2024, 1, 2), J(2024, 3, 4)]
    assert bilan["supposes"] == []


def test_ordre_des_dates_impose(tmp_path):
    """Rien ne tranche dans b.csv, et les autres fichiers se contredisent : c'est signalé, et l'utilisateur peut choisir."""
    d = tmp_path / "e"
    d.mkdir()
    for nom, titre, jours in (("a.csv", "ville", ("25/01/2024", "26/01/2024")), ("c.csv", "ville", ("01/25/2024", "01/26/2024")), ("b.csv", "pays", ("01/02/2024", "03/04/2024"))):
        (d / nom).write_text(f"date;{titre}\n" + "".join(f"{j};x\n" for j in jours))
    a, r, plan = analyser(d)
    bilan = assembler(a, r, plan, tmp_path / "s.parquet")
    assert bilan["supposes"] == ["b.csv"]
    plan.sens[next(p["id"] for p in r["presentations"] if p["noms"] == ["b.csv"])] = "mja"
    assert assembler(a, r, plan, tmp_path / "s.parquet")["supposes"] == []
    assert pl.read_parquet(tmp_path / "s.parquet").filter(pl.col("fichier") == "b.csv")["date"].to_list() == [J(2024, 1, 2), J(2024, 3, 4)]


def test_valeurs_illisibles_signalees(tmp_path):
    df, bilan, _ = tout(tmp_path, {"a.csv": "date;client;montant\n" + "".join(f"0{i}/01/2024;c{i};{i},5\n" for i in range(1, 10)) + "31/02/2024;c;bientôt\n10/01/2024;d;n/a\n"})
    assert df.height == 11 and df["montant"].null_count() == 2
    assert bilan["illisibles"] == [["date", 1, [["31/02/2024", "a.csv"]]], ["montant", 1, [["bientôt", "a.csv"]]]]
    c = pl.read_csv(bilan["controle"], separator=";")
    assert c.select("ligne", "motif", "colonne", "valeur").rows() == [(11, "valeur illisible", "date", "31/02/2024"), (11, "valeur illisible", "montant", "bientôt")]
    assert df["ligne"].to_list() == list(range(2, 13))


def test_decimales_au_dela_de_l_extrait(tmp_path):
    """Une colonne proposée en entiers garde les décimales trouvées plus loin."""
    df, bilan, plan = tout(tmp_path, {"a.csv": "client;quantité;ville\n" + "".join(f"c{i};{i};v{i}\n" for i in range(9000)) + "fin;1,5;x\n" + "".join(f"d{i};{i};v{i}\n" for i in range(9000))})
    assert next(c for c in plan.champs if c["nom"] == "quantité")["type"] == "Int64"
    assert bilan["decimales"] == ["quantité"] and df["quantité"].dtype == pl.Float64
    assert df["quantité"].sum() == 2 * sum(range(9000)) + 1.5


def test_copies_illisibles_et_resultats_precedents(tmp_path):
    d = tmp_path / "e"
    d.mkdir()
    for n in ("a 2.csv", "a 10.csv"):
        (d / n).write_text("client;montant\nMartin;1,5\nPetit;2,5\n")
    (d / "b.csv").write_text("client;montant\nRoux;3,5\nNoir;4,5\n")
    (d / "vide.csv").write_text("")
    (d / "abime.xlsx").write_bytes(b"PK\x03\x04 rien")
    (d / "image.png").write_bytes(b"x")
    a, r, plan = analyser(d)
    assert [c[:2] for c in r["copies"]] == [["a 10.csv", "a 2.csv"]]
    assert {x[0] for x in r["illisibles"]} == {"vide.csv", "abime.xlsx"} and r["autres"] == 1
    assert assembler(a, r, plan, d / "total.parquet")["lignes"] == 4
    # La table produite dans le même dossier n'est pas reprise comme source.
    assert analyser(d)[1]["fichiers"] == 5
    assert len(analyser(d, garder_copies=True)[0].unites) == 3
    with pytest.raises(ValueError, match="fait partie"):
        assembler(a, r, plan, d / "b.csv")


def test_ligne_trop_longue_et_guillemets(tmp_path):
    df, bilan, _ = tout(tmp_path, {"a.csv": 'client;ville;montant\n"Martin ; Fils";Lyon;1,5\n"Deux\nlignes";Paris;2,5\nRoux;Nice;3,5;en trop\n'})
    assert df["client"].to_list() == ["Martin ; Fils", "Deux\nlignes", "Roux"]
    assert bilan["motifs"] == {"plus de cases que de titres": 1}


def test_sans_titres(tmp_path):
    """Un fichier sans titres est lu en entier ; son contenu propose les colonnes, à confirmer."""
    regions = ["Bretagne", "Normandie", "Occitanie", "Alsace", "Corse", "Centre"]
    corps = "".join(f"{i + 10}/01/2024;{regions[i % 6]};{i},50\n" for i in range(12))
    df, _, plan = tout(tmp_path, {"a.csv": "date;région;montant\n" + corps, "b.csv": "date;région;montant\n" + corps.replace("2024", "2023"), "c.csv": "date;région;montant\n" + corps.replace("2024", "2021"), "z.csv": corps.replace("2024", "2022")})
    assert df.height == 48
    assert df.filter(pl.col("fichier") == "z.csv")["région"].to_list() == [regions[i % 6] for i in range(12)]
    assert all(plan.titres[t]["confiance"] == "douteux" for t in plan.titres if plan.infos[t]["sans_titre"])


def test_meme_titre_contenu_different(tmp_path):
    """« Client » contient des noms ici et des codes là : les codes rejoignent « Code client »."""
    noms = ["Martin", "Petit", "Roux", "Morel", "Durand"]
    fichiers = {f"a{k}.csv": "client;code client;montant\n" + "".join(f"{noms[i % 5]};C{i % 5}00;{i + k},5\n" for i in range(8)) for k in range(4)}
    fichiers["b.csv"] = "client;montant\n" + "".join(f"C{i % 5}00;{i},5\n" for i in range(8))
    df, _, plan = tout(tmp_path, fichiers)
    b = df.filter(pl.col("fichier") == "b.csv")
    assert b["client"].null_count() == 8 and b["code client"].to_list()[:2] == ["C000", "C100"]
    assert [plan.infos[t]["variante"] for t in plan.a_verifier()] == ["chiffres"]


def test_calcul_annule_puis_repris(tmp_path):
    """Un autre processus reprend l'analyse gardée sur le disque."""
    fictifs.ecrire(tmp_path / "e", 11)
    _, r, plan = analyser(tmp_path / "e")
    assert assembler(Assemblage(), r, plan, tmp_path / "s.parquet")["lignes"] > 0
    ap = Assemblage().apercu({"etat": r["etat"], "plan": plan.donnees()})
    assert ap["colonnes"][0] == ["fichier", "String"] and len({x[0] for x in ap["lignes"]}) >= 8
    assert not os.path.exists(str(tmp_path / "s.parquet.partiel"))
