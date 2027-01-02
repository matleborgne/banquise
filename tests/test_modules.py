"""Modules de l'utilisateur : lecture de la fiche, recopie dans le script, partage, modèles et transformation."""

import ast
import os
import re
import zipfile

import polars as pl
import pytest

from banquise import extraits, modeles, modules, moteur, refactoriser, script, transformer

DEMO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demo")
SIMPLE = '''"""Majorer un prix"""
import polars as pl
from __future__ import annotations


TAUX = 2


def _aide(x):
    return x * TAUX


def majorer(table, prix, facteur=1.5, texte="""a
b"""):
    # un commentaire gardé
    return table.with_columns((_aide(pl.col(prix)) * facteur).alias("majore"))


if __name__ == "__main__":
    print("seul")
'''.replace("from __future__ import annotations\n", "")


@pytest.fixture(autouse=True)
def dossier(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "donnees"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    modules.A_RECOPIER.clear()
    return tmp_path


def calculer(code, table, limite=100_000):
    r = moteur.op_executer({"code": code, "table": table, "limite": limite, "strict": True})
    assert not r["erreur"], r["erreur"]
    noms = [c for c, _ in r["apercu"]["colonnes"]]
    return [dict(zip(noms, x, strict=True)) for x in r["apercu"]["lignes"]]


def poser(source, table, texte, ident, p, cible=None):
    op = modules.preparer(texte, modules.lire_texte(texte, ident), source)
    return script.ajouter(source, op.ecrire(table, p, cible)), op


def demo(nom):
    with open(os.path.join(DEMO, "modules", nom), encoding="utf-8") as f:
        return f.read()


def ouvrir(table, fichier, *dates):
    fin = "".join(f'.with_columns(pl.col("{d}").str.to_date("%d/%m/%Y"))' for d in dates)
    return f'{script.ENTETE}\n{table} = pl.scan_csv({os.path.join(DEMO, fichier)!r}, separator=";", decimal_comma=True){fin}\n'


# --- Fiche ---


def test_fiche_devinee_sans_declaration():
    f = modules.lire_texte(SIMPLE, "majorer")
    assert (f.titre, f.genre, f.fonction) == ("Majorer un prix", "script", "majorer")
    assert [(r.nom, r.genre, r.defaut) for r in f.reglages] == [("prix", "champ", None), ("facteur", "nombre", 1.5), ("texte", "texte", "a\nb")]


@pytest.mark.parametrize("texte, message", [
    ("x = 1\n", "pas de fonction"), ("def f(\n", "ligne 1"), ('BANQUISE = {"titre": open("x")}\ndef f(t): pass\n', "textes"),
    ('BANQUISE = {"genre": "virus"}\n', "inconnu"), ('BANQUISE = {"genre": "complet"}\n', "vue"),
    ('BANQUISE = {"reglages": {"a": {"genre": "choix"}}}\ndef f(t, a): pass\n', "choix"),
])
def test_fiche_refusee(texte, message):
    with pytest.raises(modules.ModuleErreur, match=message):
        modules.lire_texte(texte, "x")


def test_changer_la_fiche_garde_le_reste():
    d = {"titre": 'Un "titre"', "fonction": "majorer", "reglages": {"prix": {"titre": "Prix", "genre": "champ"}}}
    une = modules.changer_fiche(SIMPLE, d)
    assert modules.declaration(une) == d
    assert "# un commentaire gardé" in une and modules.changer_fiche(une, d) == une
    assert modules.lire_texte(une, "x").titre == 'Un "titre"'


def test_lire_ne_lance_rien(tmp_path):
    temoin = tmp_path / "temoin"
    texte = f"open({str(temoin)!r}, 'w').write('x')\n" + SIMPLE
    c = tmp_path / "piege.py"
    c.write_text(texte, encoding="utf-8")
    modules.est_module(str(c)), modules.lire(str(c)), modules.signes(texte), modules.manquants(texte), modules.empreinte(str(c))
    modules.preparer(texte, modules.lire(str(c)), "")
    assert not temoin.exists()


# --- Dans un script de travail ---

BASE = f'{script.ENTETE}\nventes = pl.LazyFrame({{"prix": [1.0, 2.0], "majorer": [1, 2]}})\n'


def test_etape_de_module():
    code, op = poser(BASE, "ventes", SIMPLE, "maj", {"prix": "prix", "facteur": "1,5", "texte": "x"})
    assert [x["majore"] for x in calculer(code, "ventes")] == [3.0, 6.0]
    assert "__main__" not in code and "# un commentaire gardé" in code
    e = [e for e in script.etapes(code) if e.genre == "operation"]
    assert len(e) == 1 and e[0].operation == "module:mod_maj" and e[0].titre == "Majorer un prix"
    assert e[0].params == {"prix": "prix", "facteur": "1,5", "texte": "x"}
    assert op.ecrire("ventes", e[0].params) in code
    # Le texte sur deux lignes n'a pas été décalé.
    f = next(n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.FunctionDef) and n.name == "majorer")
    assert ast.literal_eval(f.args.defaults[-1]) == "a\nb"
    # Retirer la dernière étape retire aussi le module recopié.
    assert script.supprimer(code, e[0]).strip() == BASE.strip()
    desactive = script.basculer(code, e[0])
    assert "def mod_maj" in desactive and not [e for e in script.etapes(desactive) if e.genre == "operation"][0].active


def test_deux_versions_cohabitent():
    p = {"prix": "prix", "facteur": "1", "texte": "x"}
    code, _ = poser(BASE, "ventes", SIMPLE, "maj", p)
    meme, op = poser(code, "ventes", SIMPLE, "maj", p)
    assert op.nom == "mod_maj" and meme.count("def mod_maj") == 1
    autre, op = poser(code, "ventes", SIMPLE.replace("TAUX = 2", "TAUX = 10"), "maj", p, "autre")
    assert op.nom == "mod_maj_2"
    assert calculer(autre, "ventes")[0]["majore"] == 2.0 and calculer(autre, "autre")[0]["majore"] == 10.0


def test_onglets_et_refactorisation():
    code, _ = poser(BASE + "autre = pl.LazyFrame({'x': [1]})\n", "ventes", SIMPLE, "maj", {"prix": "prix", "facteur": "1", "texte": "x"})
    tables = ["ventes", "autre"]
    assert "def mod_maj" in extraits.extraire(code, "ventes", tables).texte
    assert "def mod_maj" not in extraits.extraire(code, "autre", tables).texte
    renomme = script.renommer_table(code, "ventes", "achats")
    assert calculer(renomme, "achats")[0]["majore"] == 2.0
    refactoriser.simplifier(code, "ventes")
    extrait = extraits.extraire(code, "ventes", tables).texte
    texte, _ = extraits.coller("import polars as pl\nlf = pl.scan_csv('b.csv')\n", 0, 0, extrait.replace("pl.LazyFrame({\"prix\": [1.0, 2.0], \"majorer\": [1, 2]})", "pl.scan_csv('a.csv')"))
    assert "def mod_maj" in texte and "lf = mod_maj(lf" in texte


def test_erreurs_dites_a_l_etape():
    code, _ = poser(BASE, "ventes", SIMPLE, "maj", {"prix": "absent", "facteur": "1", "texte": "x"})
    e = moteur.op_executer({"code": code, "table": "ventes"})["erreur"]
    assert e["message"] == "Module « Majorer un prix » : Le champ « absent » n'existe pas à cette étape."
    assert code.splitlines()[e["ligne"] - 1].startswith("ventes = mod_maj(")
    rien = "def f(table):\n    table.head(1)\n"
    code, _ = poser(BASE, "ventes", rien, "rien", {})
    assert "return" in moteur.op_executer({"code": code, "table": "ventes"})["erreur"]["message"]


def test_table_en_memoire_et_seconde_table():
    texte = "import polars as pl\ndef f(table: pl.DataFrame, codes: pl.DataFrame, n: int = 1):\n    assert codes.height\n    return table.head(n).hstack(codes.head(n))\n"
    code, _ = poser(BASE + "codes = pl.LazyFrame({'c': [5, 6]})\n", "ventes", texte, "f", {"codes": "codes", "n": "2"}, "r")
    assert [x["c"] for x in calculer(code, "r")] == [5, 6]
    e = next(e for e in script.etapes(code) if e.genre == "operation")
    assert e.params["codes"] == "codes"
    b = next(b for b in extraits.blocs(code) if b.etape.genre == "operation")
    assert b.lus >= {"ventes", "codes"}


@pytest.mark.parametrize("genre, saisie, valeur", [("nombre", "0,02", 0.02), ("nombre", "1 000", 1000), ("nombres", "5,5 ; 10;20 %", [5.5, 10, 20]), ("textes", "70; 71", ["70", "71"])])
def test_saisies(genre, saisie, valeur):
    r = modules.Reglage("x", "X", genre)
    assert modules.en_valeur(r, saisie) == valeur
    assert modules.en_valeur(r, modules.en_texte(genre, valeur)) == valeur


def test_saisie_refusee():
    for r, v in ((modules.Reglage("x", "X", "nombre"), "abc"), (modules.Reglage("x", "X", "nombre"), ""), (modules.Reglage("x", "X", "champ"), "")):
        with pytest.raises(ValueError):
            modules.en_valeur(r, v)


# --- Modules de la démonstration ---


def test_demo_verifier_taux():
    source = ouvrir("ventes", "tva_ventes.csv")
    p = {"ht": "ht", "tva": "tva", "taux_indique": "", "taux": "0 ; 2,1 ; 5,5 ; 10 ; 20", "tolerance": "0,02", "seulement": False}
    code, _ = poser(source, "ventes", demo("verifier_taux_tva.py"), "verifier", p)
    lignes = calculer(code, "ventes")
    fausses = [x for x in lignes if abs(x["tva"] - x["ht"] * x["taux"] / 100) > 0.02]
    assert len(lignes) == 400 and len(fausses) == 14
    assert all(x["controle_tva"] == "à vérifier" for x in fausses)
    assert all(x["controle_tva"] == "correct" and x["taux_attendu"] == x["taux"] for x in lignes if x not in fausses)
    code, _ = poser(source, "ventes", demo("verifier_taux_tva.py"), "verifier", p | {"taux_indique": "taux", "seulement": True})
    assert {x["facture"] for x in calculer(code, "ventes")} == {x["facture"] for x in fausses}


def test_demo_deux_lignes():
    source = ouvrir("ecritures", "tva_ecritures.csv")
    p = {"piece": "piece", "compte": "compte", "credit": "credit", "debit": "debit", "comptes_vente": "70", "comptes_tva": "4457", "taux": "2,1 ; 5,5 ; 10 ; 20", "tolerance": "0,02", "garder": "Une ligne par vente"}
    code, op = poser(source, "ecritures", demo("taux_tva_deux_lignes.py"), "deux", p, "resultat")
    brut, lignes = calculer(code, "ecritures"), calculer(code, "resultat")
    assert op.nouvelle_table and len(lignes) == sum(str(x["compte"]).startswith("70") for x in brut) == 165
    # Le fichier écrit la TVA juste après sa vente : c'est la réponse attendue.
    attendu = []
    for a, b in zip(brut, [*brut[1:], {"compte": ""}], strict=True):
        if str(a["compte"]).startswith("70"):
            ht = (a["credit"] or 0) - (a["debit"] or 0)
            tva = (b["credit"] or 0) - (b["debit"] or 0) if str(b["compte"]).startswith("4457") else 0
            possibles = [t for t in (0, 2.1, 5.5, 10, 20) if abs(ht * t / 100 - tva) <= 0.021]
            attendu.append(possibles[0] if possibles else None)
    assert [x["taux_tva"] for x in lignes] == attendu
    assert [sum(x["controle_tva"] == c for x in lignes) for c in ("correct", "sans TVA", "à vérifier")] == [157, 5, 3]
    code, _ = poser(source, "ecritures", demo("taux_tva_deux_lignes.py"), "deux", p | {"garder": "Toutes les lignes"}, "resultat")
    toutes = calculer(code, "resultat")
    assert len(toutes) == len(brut) and [x["taux_tva"] for x in toutes if str(x["compte"]).startswith("70")] == attendu


def test_une_vente_taxee_et_une_exoneree():
    source = f'{script.ENTETE}\ne = pl.LazyFrame({{"p": ["A"] * 3 + ["B"] * 4, "c": [707, 445710, 707, 707, 707, 445710, 411], "m": [100.0, 20.0, 50.0, 100.0, 300.0, 80.0, -480.0]}})\n'
    p = {"piece": "p", "compte": "c", "credit": "m", "debit": "", "comptes_vente": "70", "comptes_tva": "4457", "taux": "5,5;10;20", "tolerance": "0,02", "garder": "Une ligne par vente"}
    code, _ = poser(source, "e", demo("taux_tva_deux_lignes.py"), "deux", p)
    assert [x["taux_tva"] for x in calculer(code, "e")] == [20, 0, 20, 20]


def test_demo_controle_complet():
    chemin = os.path.join(DEMO, "modules", "controle_tva")
    assert modules.lire(chemin).genre == "complet"
    texte = modules.lire_fichier(os.path.join(chemin, modules.CALCULS))
    source, lignes = ouvrir("ventes", "tva_ventes.csv"), {}
    for fonction in ("par_taux", "a_verifier"):
        f = modules.lire_texte(texte, "controle_tva", fonction)
        op = modules.preparer(texte, f, source)
        p = {r.nom: modules.en_texte(r.genre, r.defaut) for r in f.reglages} | {"ht": "ht", "tva": "tva"}
        lignes[fonction] = calculer(script.ajouter(source, op.ecrire("ventes", p, "r")), "r")
    assert sum(x["lignes"] for x in lignes["par_taux"]) == 400 and sum(x["a_verifier"] for x in lignes["par_taux"]) == 14 == len(lignes["a_verifier"])


def test_tous_les_modules_de_la_demo_se_recoivent():
    trouves = modules.chercher(os.path.join(DEMO, "modules"))
    assert sorted(modules.lire(c).genre for c in trouves) == ["complet", "modele", "script", "script"]
    for c in trouves:
        assert not [s for f in modules.fichiers(c) for s in modules.signes(modules.lire_fichier(os.path.join(c, f) if os.path.isdir(c) else c))]


# --- Modèles ---


def test_modele_sur_des_champs_aux_noms_differents():
    texte = demo("preformater_releve.py")
    f = modules.lire_texte(texte, "releve")
    source = ouvrir("brut", "releve_brut.csv", "date_operation")
    colonnes = moteur.op_executer({"code": source, "table": "brut"})["apercu"]["colonnes"]
    choix = modeles.a_choisir(f, colonnes)
    assert choix == {"Date": "date_operation", "Libellé": "libelle_operation", "Débit": "montant_debit", "Crédit": "montant_credit"}
    code = modeles.appliquer(source, "brut", texte, {v: k for k, v in choix.items()})
    lignes = calculer(code, "brut")
    assert list(lignes[0]) == ["date", "libelle", "debit", "credit", "montant"] and len(lignes) == 80
    assert [x["date"] for x in lignes] == sorted(x["date"] for x in lignes)
    assert script.formats(code)[("brut", "montant")] == "# ##0,00 €"
    # Ce sont des étapes ordinaires : chacune se modifie.
    assert all(e.genre != "libre" for e in script.etapes(code)) and "BANQUISE" not in code


def test_modele_aller_retour_avec_un_module():
    source = BASE + 'ventes = ventes.rename({"majorer": "n"})\n'
    code, _ = poser(source, "ventes", SIMPLE, "maj", {"prix": "prix", "facteur": "2", "texte": "x"})
    m = modeles.matiere(code, "ventes", ["ventes"])
    assert len(m.etapes) == 2
    texte = modeles.ecrire(m, [i for i, e in enumerate(m.etapes) if e.genre == "operation"], True, [["prix", "Float64"], ["majorer", "Int64"]], "Essai")
    f = modules.lire_texte(texte, "essai")
    assert f.champs == {"prix": "Float64", "majorer": "Int64"} and not f.tables
    attendu = calculer(code, "ventes")
    assert calculer(modeles.appliquer(BASE, "ventes", texte, {}), "ventes") == attendu
    # Deux fois dans le même travail, le module n'est recopié qu'une fois.
    deux = modeles.appliquer(modeles.appliquer(BASE + BASE.splitlines()[-1].replace("ventes", "b") + "\n", "ventes", texte, {}), "b", texte, {})
    assert deux.count("def mod_maj") == 1 and calculer(deux, "b") == attendu


def test_modele_qui_ferait_autre_chose_est_refuse():
    for ligne in ("import os\nos.remove('x')\n", "autre = lf.head(1)\n"):
        with pytest.raises(modules.ModuleErreur):
            modeles.appliquer(BASE, "ventes", 'BANQUISE = {"genre": "modele"}\n' + ligne, {})


# --- Transformer un script ---


def test_transformer_le_script_de_la_demo():
    with open(os.path.join(DEMO, "script_a_transformer.py"), encoding="utf-8") as f:
        a = transformer.analyser_script(f.read())
    assert (a.mode, a.resultat, a.nouvelle, a.titre) == ("script", "meilleurs", True, "Meilleurs clients")
    assert [(p.nom, p.genre, p.valeur) for p in a.propositions] == [("MINIMUM", "nombre", 40000), ("client", "champ", "client"), ("ht", "champ", "ht")]
    texte = transformer.construire(a, "Meilleurs clients", "Les plus gros")
    f = modules.lire_texte(texte, "meilleurs")
    assert f.nouvelle and [r.nom for r in f.reglages] == ["MINIMUM", "client", "ht"] and "# Total de chaque client" in texte
    assert "ventes.csv" not in texte and "read_csv" not in texte and "print" not in texte
    source = ouvrir("v", "ventes.csv")
    code, _ = poser(source, "v", texte, "m", {"MINIMUM": "40000", "client": "region", "ht": "ht"}, "r")
    vrai = pl.read_csv(os.path.join(DEMO, "ventes.csv"), separator=";", decimal_comma=True).group_by("region").agg(pl.col("ht").sum().round(2)).filter(pl.col("ht") >= 40000).sort("ht", descending=True)
    assert [x["total"] for x in calculer(code, "r")] == vrai["ht"].to_list()


CHAINE = '''import polars as pl

def nettoyer(d):
    return d.filter(pl.col("n") > SEUIL)

def main():
    SEUILS = [1]
    df = pl.scan_csv("a.csv")
    codes = pl.read_csv("b.csv")
    df = df.join(codes.lazy(), on="cle", how="left")
    nettoyer(df).sort("n").collect().write_csv("s.csv")

SEUIL = 1
if __name__ == "__main__":
    main()
'''


def test_transformer_main_deux_fichiers_et_resultat_ecrit_sans_nom():
    a = transformer.analyser_script(CHAINE)
    assert a.resultat == "resultat"
    texte = transformer.construire(a, "Essai")
    source = f'{script.ENTETE}\nt = pl.LazyFrame({{"id": [1, 2, 3], "n": [3, 1, 2]}})\nc = pl.LazyFrame({{"id": [1, 3], "x": ["a", "b"]}})\n'
    f = modules.lire_texte(texte, "essai")
    assert [r.genre for r in f.reglages][0] == "table"
    p = {r.nom: modules.en_texte(r.genre, r.defaut) for r in f.reglages} | {f.reglages[0].nom: "c", "cle": "id", "n": "n"}
    code, _ = poser(source, "t", texte, "essai", p, "r")
    assert [(x["n"], x["x"]) for x in calculer(code, "r")] == [(2, "b"), (3, "a")]


def test_transformer_une_suite_entre_parentheses():
    a = transformer.analyser_script('import polars as pl\ndf = pl.scan_csv("a.csv", schema_overrides={"n": pl.Int64})\n(\n    df.filter(pl.col("n") > 1)\n    .select("n")\n    .sink_csv("b.csv")\n)\n')
    texte = transformer.construire(a, "Essai")
    source = f'{script.ENTETE}\nt = pl.LazyFrame({{"é": [1, 2, 3], "x": [0, 0, 0]}})\n'
    code, _ = poser(source, "t", texte, "essai", {"n": "é"}, "r")
    assert calculer(code, "r") == [{"é": 2}, {"é": 3}]


def test_transformer_une_fonction():
    a = transformer.analyser_script(SIMPLE)
    texte = transformer.construire(a, "Titre", "Aide", nouvelle=True)
    f = modules.lire_texte(texte, "x")
    assert (a.mode, f.titre, f.aide, f.nouvelle, len(f.reglages)) == ("fonction", "Titre", "Aide", True, 3)


@pytest.mark.parametrize("texte, message", [
    ("import pandas as pd\nd = pd.read_csv('x')\n", "pandas"), ("import introuvable_xyz\ndef f(t): return t\n", "introuvable_xyz"), ("print(1)\n", "aucun fichier"),
    ("import polars as pl\npl.read_csv('x')\n", "variable"),
])
def test_transformer_refuse_clairement(texte, message):
    with pytest.raises(modules.ModuleErreur, match=message):
        transformer.analyser_script(texte)


# --- Recevoir et partager ---


def test_accord_lie_au_contenu(tmp_path):
    c = tmp_path / "majorer.py"
    c.write_text(SIMPLE, encoding="utf-8")
    vu = modules.empreinte(str(c))
    cible = modules.installer(str(c), vu)
    f = modules.installes()[0]
    assert modules.autorise(f)
    with open(cible, "a", encoding="utf-8") as g:
        g.write("# changé\n")
    assert not modules.autorise(f)
    c.write_text(SIMPLE + "# autre\n", encoding="utf-8")
    with pytest.raises(modules.ModuleErreur, match="changé"):
        modules.installer(str(c), vu)
    # Un fichier simplement déposé dans le dossier se voit, sans être autorisé.
    with open(os.path.join(modules.dossier(), "depose.py"), "w", encoding="utf-8") as g:
        g.write("rien = 1\n")
    assert [(f.ident, bool(f.erreur), modules.autorise(f)) for f in modules.installes()] == [("depose", True, False), ("majorer", False, False)]


def test_retirer_ne_touche_pas_au_fichier(tmp_path):
    c = tmp_path / "majorer.py"
    c.write_text(SIMPLE, encoding="utf-8")
    vu = modules.empreinte(str(c))
    cible = modules.installer(str(c), vu)
    modules.retirer(cible)
    modules.retirer(cible)
    assert modules.installes() == [] and [f.chemin for f in modules.installes(retires=True)] == [cible]
    assert modules.empreinte(cible) == vu and c.exists()
    modules.remettre(cible)
    assert modules.autorise(modules.installes()[0]) and modules.installes(retires=True) == []
    # Le recevoir de nouveau le remet aussi.
    modules.retirer(cible)
    modules.installer(str(c), vu)
    assert len(modules.installes()) == 1


def test_partager_puis_recevoir(tmp_path):
    f = modules.lire(os.path.join(DEMO, "modules", "controle_tva"))
    archive = str(tmp_path / "controle_tva.zip")
    modules.partager(f, archive)
    recu = modules.chercher(modules.decompresser(archive))
    assert len(recu) == 1 and modules.empreinte(recu[0]) == modules.empreinte(f.chemin)
    modules.installer(recu[0], modules.empreinte(recu[0]))
    assert modules.autorise(modules.installes()[0])


@pytest.mark.parametrize("nom", ["../dehors.py", "/dehors.py", "a/../../dehors.py", "C:/dehors.py", "..\\dehors.py"])
def test_archive_piegee(tmp_path, nom):
    archive = str(tmp_path / "x.zip")
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(nom, "x = 1")
    with pytest.raises(modules.ModuleErreur, match="anormal"):
        modules.decompresser(archive)


def test_lien_refuse(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "module.py").write_text('BANQUISE = {"genre": "complet"}\ndef vue(b): pass\n', encoding="utf-8")
    os.symlink("/etc", d / "lien")
    with pytest.raises(modules.ModuleErreur, match="lien"):
        modules.empreinte(str(d))


def test_signes():
    dits = [p for p, _ in modules.signes("import subprocess, requests\nopen('x')\neval('1')\n")]
    assert len(dits) == 4 and modules.signes("import polars as pl\n") == []
    assert re.search("fichiers", modules.signes("import polars as pl\npl.read_csv('x')")[0][0])
