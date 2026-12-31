"""Un onglet ne montre que sa table, et ce qu'on y change retrouve sa place dans le script entier."""

import random

import pytest

from banquise import extraits, script

ENTIER = '''import polars as pl
#: onglets = ["b", "a"]
#: a[k] = 0
#: a = {"figer": ["k"]}
#: b = {"figer": ["z"]}
# Les ventes
a = pl.scan_csv("/x/a.csv")
a = a.filter(pl.col("k") > 1)  # filtre : [k] > 1
b = pl.scan_csv("/x/b.csv")
a = a.join(b.select(pl.col("k").alias("k"), pl.col("t").alias("t")).unique(subset=["k"], keep="first", maintain_order=True), on="k", how="left", maintain_order="left")  # t = b[t] pour [k]
seuil = 3
#~ a = a.head(3)
g = a.group_by(["k"]).agg(pl.len().alias("n")).sort(["k"])
b = b.head(seuil)
'''
TABLES = ["a", "b", "g"]


def texte(source, table, tables=TABLES):
    return extraits.extraire(source, table, tables).texte


def recoller(source, table, change, tables=TABLES):
    e = extraits.extraire(source, table, tables)
    return extraits.recoller(source, table, e, change(e.texte))


def test_extraire():
    assert texte(ENTIER, "a").splitlines()[:5] == [
        "import polars as pl", "#: lf[k] = 0", '#: lf = {"figer": ["k"]}', "# Les ventes", 'lf = pl.scan_csv("/x/a.csv")',
    ]
    assert "#~ lf = lf.head(3)" in texte(ENTIER, "a") and "seuil" not in texte(ENTIER, "a")
    assert texte(ENTIER, "b") == 'import polars as pl\n#: lf = {"figer": ["z"]}\nlf = pl.scan_csv("/x/b.csv")\nseuil = 3\nlf = lf.head(seuil)\n'
    assert texte(ENTIER, "g") == 'import polars as pl\nlf = a.group_by(["k"]).agg(pl.len().alias("n")).sort(["k"])\n'


def test_etapes_liees():
    def titres(table):
        e = script.etapes(ENTIER)
        return [(e[i].operation or e[i].genre, propre) for i, propre in extraits.etapes_de(ENTIER, table, TABLES)]

    assert titres("b") == [("source", True), ("correspondance", False), ("libre", True), ("libre", True)]
    assert titres("a")[-1] == ("regrouper", False)


@pytest.mark.parametrize("table", TABLES)
def test_sans_changement(table):
    assert recoller(ENTIER, table, lambda t: t) == ENTIER


def test_modifier_en_place():
    # La table g lit a : une étape modifiée reste avant elle.
    r = recoller(ENTIER, "a", lambda t: t.replace("> 1)", "> 5)"))
    assert r == ENTIER.replace("> 1)", "> 5)")
    r = recoller(ENTIER, "b", lambda t: t + "\n# note\nlf = lf.tail(\n    2)\n")
    assert r == ENTIER + "\n# note\nb = b.tail(\n    2)\n"
    with pytest.raises(script.ScriptErreur):
        recoller(ENTIER, "a", lambda t: t + "lf = lf.head(\n")


def test_commentaire_reste_dans_son_onglet():
    r = recoller(ENTIER, "g", lambda t: t + "# fini\n")
    assert texte(r, "g").rstrip().endswith("# fini") and "fini" not in texte(r, "a") + texte(r, "b")


def propres(t):
    return [x for x in t.splitlines() if x.strip() and not x.startswith("# ") and "seuil" not in x]


def test_au_hasard():
    r = random.Random(3)
    lignes = ["lf = lf.head(5)", "", "# note", "lf = lf.tail(\n    2)", "autre = 4", '#: lf[z] = 0', "#~ lf = lf.head(1)"]
    for _ in range(600):
        source = ENTIER
        for _ in range(3):
            t = r.choice(TABLES)
            avant = {x: texte(source, x) for x in TABLES}

            x = avant[t].splitlines()
            n = r.randint(1, len(x))
            if r.random() < 0.4 and n < len(x) and "autre" not in x[n]:
                del x[n]
            x.insert(n, r.choice(lignes))
            attendu = "\n".join(x) + "\n"
            try:
                script.etapes(attendu)
            except script.ScriptErreur:
                continue
            source = recoller(source, t, lambda s, a=attendu: a)
            if t in extraits.tables_ecrites(script.etapes(source)) and "autre" not in attendu:
                assert propres(texte(source, t)) == propres(attendu)
            for x in set(TABLES) - {t}:
                if "autre" not in source:
                    # Une note sous l'import, ou une valeur que plus rien n'utilise, se voit partout.
                    assert propres(texte(source, x)) == propres(avant[x])


def test_jointure_collee_avant_sa_table():
    source = 'import polars as pl\nb = pl.scan_csv("/x/b.csv")\na = pl.scan_csv("/x/a.csv")\na = a.head(9)\nb = b.head(2)\n'
    r = recoller(source, "b", lambda t: t.replace("lf = lf.head(2)", 'lf = lf.join(a, on="k")\nlf = lf.head(2)'), ["a", "b"])
    assert r == 'import polars as pl\nb = pl.scan_csv("/x/b.csv")\na = pl.scan_csv("/x/a.csv")\na = a.head(9)\nb = b.join(a, on="k")\nb = b.head(2)\n'
    r = recoller(source, "b", lambda t: t.replace('b.csv")\n', 'b.csv").join(a, on="k")\n'), ["a", "b"])
    assert r.index("a = a.head(9)") < r.index("b = pl.scan_csv") < r.index("b = b.head(2)")


def test_nom_generique():
    s = 'import polars as pl\nlf = pl.scan_csv("/x/Mes ventes.csv")\ndef f(lf):\n    return lf.head()\nlf = lf.pipe(f)\n'
    r = extraits.recoller("", None, extraits.Extrait(), s)
    assert "mes_ventes = mes_ventes.pipe(f)" in r and "def f(lf):\n    return lf.head()" in r
    assert texte(r, "mes_ventes", ["mes_ventes"]) == s


def test_coller():
    a, b = texte(ENTIER, "a"), 'import polars as pl\n#: lf[z] = 0\nlf = pl.scan_csv("/x/c.csv")\nlf = lf.head(7)\n'
    corps = "".join(a.splitlines(keepends=True)[5:])
    tout, ecarte = extraits.coller(b, 0, len(b), a)
    assert ecarte == "a.csv"
    assert tout == 'import polars as pl\n#: lf[k] = 0\n#: lf = {"figer": ["k"]}\nlf = pl.scan_csv("/x/c.csv")\n# Les ventes\n' + corps
    fin, _ = extraits.coller(b, len(b), len(b), a)
    assert "scan_csv" not in fin and "import" not in fin and fin.endswith(corps)
    assert extraits.coller(b, len(b), len(b), corps) is None  # rien à adapter
    assert extraits.coller("import polars as pl\n", 20, 20, a) is None  # un onglet vide prend tout


def test_commentaires_a_leur_place():
    """Au-dessus d'une étape, entre deux étapes et à la fin, une note reste où elle est écrite."""
    for table in TABLES:
        lignes = texte(ENTIER, table).splitlines()
        debut = next(n for n, x in enumerate(lignes) if x.startswith("lf ="))
        for n in range(debut, len(lignes) + 1):
            voulu = [*lignes[:n], "# note", *lignes[n:]]
            source = recoller(ENTIER, table, lambda _t, v=voulu: "\n".join(v) + "\n")
            assert [x for x in texte(source, table).splitlines() if x] == voulu
            assert all("note" not in texte(source, x) for x in TABLES if x != table)
