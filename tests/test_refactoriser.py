"""Un script simplifié donne toujours exactement la même table."""

import random

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from banquise import moteur, script
from banquise.operations import OPERATIONS
from banquise.refactoriser import compter, parties, simplifier

DEPART = 't = pl.scan_csv("/x/t.csv")'


def ecrire(*etapes):
    return "\n".join(["import polars as pl", DEPART, *(OPERATIONS[o].ecrire("t", p) for o, p in etapes)]) + "\n"


def f(formule):
    return "filtrer", {"formule": formule}


def tri(*cles):
    return "trier", {"cles": [{"colonne": c.strip("-"), "sens": "desc" if c[0] == "-" else "asc"} for c in cles]}


def c(nom, formule):
    return "colonne", {"nom": nom, "formule": formule}


def conv(tolerer=False, **types):
    return "convertir", {"types": [{"colonne": k, "type": v, "origine": "nombre"} for k, v in types.items()], "tolerer": tolerer}


@pytest.mark.parametrize(("avant", "apres"), [
    ([f("[a] > 1"), f("[a] > 1")], [f("[a] > 1")]),
    ([f("[a] > 1"), tri("b"), f("[a] < 9"), f("[a] <> 5")], [f("ET([a] > 1; [a] < 9; [a] <> 5)"), tri("b")]),
    ([f("[a] > 1"), f("[b] > 1")], None),
    ([f("[a] > MOYENNE([a])"), f("[a] > MOYENNE([a])")], None),
    ([f("[a] > 1"), c("a", "[b]"), f("[a] > 1")], None),
    ([f("[s] <> \"x\""), f("CNUM([s]) > 1")], None),
    ([tri("a"), f("[b] > 1"), tri("-a"), tri("b")], [f("[b] > 1"), tri("b", "-a")]),
    ([tri("a"), c("x", "CUMUL([a])"), tri("b")], None),
    ([tri("a"), ("limiter", {"n": 5}), tri("b")], None),
    ([("limiter", {"n": 5}), ("limiter", {"n": 9})], [("limiter", {"n": 5})]),
    ([("supprimer", {"colonnes": ["a"]}), f("[b] > 1"), ("supprimer", {"colonnes": ["s"]})], [f("[b] > 1"), ("supprimer", {"colonnes": ["a", "s"]})]),
    ([("supprimer", {"colonnes": ["a"]}), c("a", "[b]"), ("supprimer", {"colonnes": ["a"]})], None),
    ([("supprimer", {"colonnes": ["a"]}), ("garder", {"colonnes": ["b", "s"]}), ("supprimer", {"colonnes": ["s"]})], [("garder", {"colonnes": ["b"]})]),
    ([("renommer", {"noms": [{"colonne": "a", "nouveau": "x"}]}), ("renommer", {"noms": [{"colonne": "x", "nouveau": "y"}, {"colonne": "b", "nouveau": "a"}]})],
     [("renommer", {"noms": [{"colonne": "a", "nouveau": "y"}, {"colonne": "b", "nouveau": "a"}]})]),
    ([("renommer", {"noms": [{"colonne": "a", "nouveau": "x"}]}), ("renommer", {"noms": [{"colonne": "x", "nouveau": "a"}]})], []),
    ([conv(a="Float64"), f("[b] > 1"), conv(b="String")], [f("[b] > 1"), conv(a="Float64", b="String")]),
    ([conv(a="Float64"), f("[a] > 1"), conv(b="String")], None),
    ([("retirer_vides", {"colonnes": ["a"]}), tri("b"), ("retirer_vides", {"colonnes": ["b", "a"]})], [("retirer_vides", {"colonnes": ["a", "b"]}), tri("b")]),
    ([("dedoublonner", {"colonnes": []}), ("dedoublonner", {"colonnes": []})], [("dedoublonner", {"colonnes": []})]),
    ([c("x", "[a] * 2"), tri("b"), c("x", "[a] * 2")], [c("x", "[a] * 2"), tri("b")]),
    ([c("x", "[a] * 2"), c("x", "[a] * 3")], [c("x", "[a] * 3")]),
    ([c("x", "[a] * 2"), c("x", "[x] * 3")], None),
])
def test_regles(avant, apres):
    assert simplifier(ecrire(*avant), "t") == ecrire(*(avant if apres is None else apres))


def test_code_libre_et_autres_tables_sont_des_frontieres():
    tri1, tri2 = (OPERATIONS["trier"].ecrire("t", tri(k)[1]) for k in "ab")
    for milieu in ("t = t.pipe(f)", "u = t.head(3)", "print(t)"):
        code = "\n".join(["import polars as pl", DEPART, tri1, milieu, tri2]) + "\n"
        assert simplifier(code, "t") == code
    code = "\n".join(["import polars as pl", DEPART, tri1, "u = v.head(3)", tri2]) + "\n"
    assert compter(simplifier(code, "t"), "t") == 2
    perso = ecrire(tri("a")).rstrip() + "  # par date\n" + tri2 + "\n"
    assert simplifier(perso, "t") == perso


def test_repetitions():
    code = "import polars as pl\n#: t[a] = 0\n#: t[a] = 0,0\n#: u[a] = 0\n" + DEPART + "\nt = t.head(3)\nimport polars as pl\n" + DEPART + '\n#: t = {"lignes": 1}\n#: t = {"lignes": 2}\n'
    assert simplifier(code, "t") == "import polars as pl\n#: t[a] = 0,0\n#: u[a] = 0\n" + DEPART + '\n#: t = {"lignes": 2}\n'
    lue = "\n".join([DEPART, "u = t.head(1)", DEPART]) + "\n"
    assert simplifier(lue, "t") == lue


def testparties():
    assert parties('ET([a;b] = "x;)"; SI([a]; 1; 2) = 1)') == ['[a;b] = "x;)"', "SI([a]; 1; 2) = 1"]
    assert parties("ET([a]; [b]) = ET([c])") == ["ET([a]; [b]) = ET([c])"]


def _au_hasard(r):
    col = lambda *x: r.choice(x or "abs")  # noqa: E731
    k = r.randrange(12)
    if k < 3:
        return f(r.choice(["[a] > 2", "[a] < 8", "[b] <> 3", "ESTVIDE([b])", 'CONTIENT([s]; "x")', "[b] > MOYENNE([b])", "OU([a] = 1; [b] = 2)", "NON(ESTVIDE([a]))"]))
    if k < 5:
        return tri(*r.sample(["a", "-b", "s", "x"], r.randint(1, 2)))
    if k < 7:
        return c(col("a", "b", "x", "y"), r.choice(["[a] * 2", "[b] + [a]", "CUMUL([a])", "[x] + 1", "NO.LIGNE()", "SI([a] > 3; [a]; [b])"]))
    if k == 7:
        return "retirer_vides", {"colonnes": r.sample(["a", "b", "s"], r.randint(0, 2))}
    if k == 8:
        return "dedoublonner", {"colonnes": r.sample(["a", "b", "s"], r.randint(0, 2))}
    if k == 9:
        return r.choice([("limiter", {"n": r.randint(3, 60)}), conv(r.random() < 0.5, **{col("a", "b"): r.choice(["Float64", "Int64"])})])
    if k == 10:
        noms = r.sample(["a", "b", "s", "x", "y", "z"], 2)
        return "renommer", {"noms": [{"colonne": noms[0], "nouveau": noms[1]}]}
    return r.choice(["supprimer", "garder"]), {"colonnes": r.sample(["a", "b", "s", "x", "y"], r.randint(1, 4))}


def test_meme_resultat_au_hasard(tmp_path):
    r = random.Random(7)
    pl.DataFrame({
        "a": [r.choice([None, *range(10)]) for _ in range(80)], "b": [r.choice([None, *range(5)]) for _ in range(80)], "s": [r.choice([None, "x", "Xy", "z"]) for _ in range(80)],
    }).write_parquet(tmp_path / "t.parquet")
    simples = 0
    for _ in range(1500):
        code = ecrire(*(_au_hasard(r) for _ in range(r.randint(2, 7)))).replace('scan_csv("/x/t.csv")', f'scan_parquet("{tmp_path.as_posix()}/t.parquet")')

        def lancer(source):
            ns = {}
            exec(source, ns)
            return ns["t"].collect()

        try:
            attendu = lancer(code)
        except pl.exceptions.PolarsError:
            continue
        nouveau = simplifier(code, "t")
        simples += nouveau != code
        assert_frame_equal(lancer(nouveau), attendu)
        assert simplifier(nouveau, "t") == nouveau
        assert all(e.genre != "libre" for e in script.etapes(nouveau))
    assert simples > 100


def test_moteur(tmp_path):
    (tmp_path / "t.csv").write_text("a,b\n1,2\n3,4\n")
    code = ecrire(tri("a"), tri("b")).replace("/x/t.csv", (tmp_path / "t.csv").as_posix())
    r = moteur.traiter({"op": "refactoriser", "code": code, "table": "t", "limite": 100})
    assert (r["avant"], r["apres"]) == (3, 2)
    faux = moteur.traiter({"op": "refactoriser", "code": code + "t = t.sort('rien')\n", "table": "t", "limite": 100})
    assert "Corrigez" in faux["echec"]["message"]
