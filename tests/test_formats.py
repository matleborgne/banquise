import pytest

from banquise import formats, script
from banquise.formats import FormatErreur, compiler, composer, date, decomposer, nombre, vers_excel


def lisible(t):
    return t.replace("\u202f", " ").replace("\u00a0", " ")


@pytest.mark.parametrize(
    "code, v, attendu",
    [
        ("# ##0", -1000, "-1 000"),
        ("# ##0;- # ##0", -1000, "- 1 000"),
        ("# ##0 €;- # ##0 €", -1000, "- 1 000 €"),
        ("# ##0€", 1234567, "1 234 567€"),
        ("# ##0,00 €", 1234.565, "1 234,57 €"),  # arrondi d'Excel
        ("0", 2.5, "3"),
        ("0,0", -0.01, "0,0"),
        ("0000", 7, "0007"),
        ("0,0 %", 0.1234, "12,3 %"),
        ('0,0 "km/h"', 12, "12,0 km/h"),
        ('"n° 0" 0', 5, "n° 0 5"),
        ("(0);(0)", -5, "(5)"),
        ('0;-0;"nul" 0', 0, "nul 0"),
        ("0,00E+00", 12345, "1,23E+4"),
        ("# ##0", 10**30, "1" + " 000" * 10),
        ("# ##0,0", float("nan"), "NaN"),
        ("# ##0,00", "12.345", "12,35"),  # colonne Decimal
    ],
)
def test_nombres(code, v, attendu):
    assert lisible(nombre(code)(v)[0]) == attendu


def test_rouge():
    f = nombre("0;[Rouge]-0")
    assert f(-3) == ("-3", True) and f(3) == ("3", False)


@pytest.mark.parametrize(
    "code, v, attendu",
    [
        ("jj/mm/aaaa", "2026-02-03", "03/02/2026"),
        ("jjjj j mmmm aaaa", "2026-08-01", "samedi 1 août 2026"),
        ("jj mmm aa", "2026-02-03", "03 févr. 26"),
        ("mm/aaaa hh:mm:ss", "2026-02-03T04:05:06", "02/2026 04:05:06"),
        ('"le" jj/mm', "2026-02-03", "le 03/02"),
        ("hh:mm", "2026-02-03T04:05:06.123456", "04:05"),
    ],
)
def test_dates(code, v, attendu):
    assert date(code)(v)[0] == attendu


def test_formats_invalides():
    for code in ("", "abc", "0 0", '"0', "0;0;0;0"):
        with pytest.raises(FormatErreur):
            nombre(code)
    with pytest.raises(FormatErreur):
        date("///")
    assert compiler("0", "String") is None and compiler("jj/mm/aaaa", "Int64") is None


def test_composer_decomposer():
    for d in (0, 2):
        for m in (True, False):
            for s, _ in formats.SYMBOLES:
                for n, _ in formats.NEGATIFS:
                    code = composer(d, m, s, n)
                    assert decomposer(code) == (d, m, s, n)
                    nombre(code)(-12.3)
                    vers_excel(code, "Float64")


def test_vers_excel():
    assert vers_excel("# ##0,00 €;[Rouge]-# ##0,00 €", "Float64") == '#,##0.00"\u00a0€";[Red]"-"#,##0.00"\u00a0€"'
    assert vers_excel("0,0 %", "Float64") == '0.0"\u00a0"%'
    assert vers_excel("jjjj j mmmm aaaa", "Date") == '[$-40C]dddd" "d" "mmmm" "yyyy'
    assert vers_excel("0", "String") is None


def test_formats_dans_le_script():
    s = "import polars as pl\nv = pl.scan_csv('a')\n"
    s1 = script.changer_formats(s, "v", ["mon tant", "b"], "# ##0,00 €")
    assert script.formats(s1) == {("v", "mon tant"): "# ##0,00 €", ("v", "b"): "# ##0,00 €"}
    assert [e.genre for e in script.etapes(s1)] == ["preparation", "source"]
    s2 = script.changer_formats(s1, "v", ["b"], "0")
    connus = script.formats(s2)
    assert script.format_de(connus, "v", "b") == "0"
    assert script.format_de(connus, "autre", "mon tant") == "# ##0,00 €"
    assert script.changer_formats(s2, "v", ["mon tant", "b"], "") == s


def test_deplacer():
    s = "import polars as pl\na = 1\n# note sur b\nb = (\n  2)\n#~ c = 3\nd = 4\n"
    e = script.etapes(s)
    assert script.deplacer(s, e[2], e[1], False) == "import polars as pl\n# note sur b\nb = (\n  2)\na = 1\n#~ c = 3\nd = 4\n"
    assert script.deplacer(s, e[1], e[4], True) == "import polars as pl\n# note sur b\nb = (\n  2)\n#~ c = 3\nd = 4\na = 1\n"
    assert script.deplacer(s, e[4], e[2], False) == "import polars as pl\na = 1\nd = 4\n# note sur b\nb = (\n  2)\n#~ c = 3\n"
    assert script.deplacer(s, e[1], e[1], True) == s
    meme = "x = 1; y = 2\n"
    f = script.etapes(meme)
    assert script.deplacer(meme, f[0], f[1], True) == meme
    # Sans saut de ligne final
    t = "a = 1\nb = 2"
    f = script.etapes(t)
    assert script.deplacer(t, f[1], f[0], False) == "b = 2\na = 1\n"
