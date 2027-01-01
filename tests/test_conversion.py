"""Un type demandé doit être obtenu, quelle que soit l'écriture de départ."""

import datetime as dt

import polars as pl
import pytest

from banquise import conversion, moteur, script
from banquise.conversion import ConversionErreur, deviner, modele, origine, strf
from banquise.operations import OPERATIONS, SaisieErreur

J, H = dt.date(2024, 2, 3), dt.datetime(2024, 2, 3, 4, 5)
CAS = [
    (["1 234,5 €", " ", None, "1\u202f000", "-2.5"], "Float64", "", [1234.5, None, None, 1000.0, -2.5]),
    (["1 234", "12,0", "1234567890123456789", ""], "Int64", "", [1234, 12, 1234567890123456789, None]),
    (["Oui", "non", "VRAI", "0", None, ""], "Boolean", "", [True, False, True, False, None, None]),
    (["2024-02-03", " 2024-02-03 ", "", None], "Date", "AAAA-MM-JJ", [J, J, None, None]),
    (["20240203"], "Date", "aaaammjj", [J]),
    (["3/2/2024"], "Date", "j/m/aaaa", [J]),
    (["03.02.24"], "Date", "dd.mm.yy", [J]),
    (["2024-02-03T04:05"], "Date", "AAAA-MM-JJThh:mm", [J]),
    (["2024-02-03"], "Date", "%Y-%m-%d", [J]),
    (["202402"], "Date", "AAAAMM", [dt.date(2024, 2, 1)]),
    (["03/02/2024 04:05"], "Datetime", "JJ/MM/AAAA hh:mm", [H]),
    (["03/02/2024"], "Datetime", "JJ/MM/AAAA", [dt.datetime(2024, 2, 3)]),
    (["45325", "45325,0"], "Date", "Numéro Excel", [J, J]),
    ([20240203, None], "Date", "AAAAMMJJ", [J, None]),
    ([3022024], "Date", "JJMMAAAA", [J]),
    ([20240203.0], "Date", "AAAAMMJJ", [J]),
    ([45325], "Date", "Numéro Excel", [J]),
    ([45325.5], "Datetime", "Numéro Excel", [dt.datetime(2024, 2, 3, 12)]),
    ([J, None], "String", "AAAAMMJJ", ["20240203", None]),
    ([J], "String", "", ["03/02/2024"]),
    ([H], "String", "", ["03/02/2024 04:05:00"]),
    ([J], "Int64", "AAAAMMJJ", [20240203]),
    ([J], "Datetime", "", [dt.datetime(2024, 2, 3)]),
    ([H], "Date", "", [J]),
    ([1.9, 2.0], "Int64", "", [1, 2]),
    ([1, 0], "Boolean", "", [True, False]),
    ([1, 2], "String", "", ["1", "2"]),
    ([True, None], "Float64", "", [1.0, None]),
]


@pytest.mark.parametrize("valeurs, type_, format_, attendu", CAS)
@pytest.mark.parametrize("tolerer", [False, True])
def test_convertir(valeurs, type_, format_, attendu, tolerer):
    t = pl.LazyFrame({"é d": valeurs})
    op = OPERATIONS["convertir"]
    p = op.completer({"types": [{"colonne": "é d", "type": type_, "format": format_}], "tolerer": tolerer}, [["é d", str(t.collect_schema()["é d"])]])
    code = op.ecrire("t", p)
    ns = {"pl": pl, "t": t}
    exec(code, ns)
    r = ns["t"].collect()["é d"]
    assert r.to_list() == attendu and str(r.dtype).startswith(type_)
    e = script.etapes("import polars as pl\nt = pl.scan_csv('a')\n" + code)[-1]
    assert e.operation == "convertir" and e.params["types"][0]["type"] == type_, code
    assert op.ecrire("t", e.params) == code


@pytest.mark.parametrize("valeurs, type_, paires, attendu", [
    (["20%", "5,5 %", "-3\u202f%", "0,2", None, ""], "Float64", [["%", "e-2"]], [0.2, 0.055, -0.03, 0.2, None, None]),
    (["1.234,56", "12.345.678,9"], "Float64", [[".", ""]], [1234.56, 12345678.9]),
    (["1,234.56", "0.5"], "Float64", [[",", ""]], [1234.56, 0.5]),
    (["12 kg", "1 500 kg"], "Int64", [["kg", ""]], [12, 1500]),
    (["1'234.5", "−7"], "Float64", [["−", "-"], ["'", ""]], [1234.5, -7.0]),
    (["1,5", "1.234"], "Float64", [], [1.5, 1.234]),
])
def test_remplacements_devines(valeurs, type_, paires, attendu):
    assert conversion.deviner_remplacements([v for v in valeurs if v is not None]) == paires
    op = OPERATIONS["convertir"]
    code = op.ecrire("t", {"types": [{"colonne": "a", "type": type_, "origine": "texte", "remplacer": paires}]})
    ns = {"pl": pl, "t": pl.LazyFrame({"a": valeurs})}
    exec(code, ns)
    assert ns["t"].collect()["a"].to_list() == attendu
    lu = script.etapes(f"import polars as pl\nt = pl.scan_csv('a')\n{code}")[-1].params
    assert lu["types"][0].get("remplacer", []) == paires and op.ecrire("t", lu) == code


def test_remplacement_litteral():
    """Ni « . », ni « $ », ni les guillemets n'ont de sens caché."""
    code = OPERATIONS["convertir"].ecrire("t", {"types": [{"colonne": "a", "type": "Float64", "origine": "texte", "remplacer": [['"', ""], ["x$1", "$"], ["(", "-"], [")", ""]]}]})
    ns = {"pl": pl, "t": pl.LazyFrame({"a": ['"12"', "3x$1", "(4,5)"]})}
    exec(code, ns)
    assert ns["t"].collect()["a"].to_list() == [12.0, 3.0, -4.5]


def test_valeurs_impossibles():
    ns = {"pl": pl, "t": pl.LazyFrame({"a": ["2024-02-30", "x", "2024-02-03"], "n": ["abc", "1", "2,5"], "b": ["peut-être", "oui", None]})}
    types = [("a", "Date", "AAAA-MM-JJ"), ("n", "Float64", ""), ("b", "Boolean", "")]
    p = {"types": [{"colonne": c, "type": t, "format": f, "origine": "texte"} for c, t, f in types], "tolerer": True}
    exec(OPERATIONS["convertir"].ecrire("t", p), ns)
    assert ns["t"].collect().rows() == [(None, None, None), (None, 1.0, True), (J, 2.5, None)]


def test_anciens_scripts():
    for code in ('t.with_columns(pl.col("a").str.to_date("%d/%m/%Y"))', r't.with_columns(pl.col("a").str.replace_all(r"\s", "").str.replace(",", ".", literal=True).cast(pl.Float64, strict=False))',
                 't.with_columns(pl.col("a").cast(pl.Int64), pl.col("b").cast(pl.String))'):
        assert script.etapes(f"import polars as pl\nt = {code}")[-1].operation == "convertir"


def test_formats():
    assert strf("aaaa-mm-jj hh:mm:ss") == "%Y-%m-%d %H:%M:%S" and modele("%Y-%m-%d %H:%M:%S") == "AAAA-MM-JJ hh:mm:ss"
    assert modele("%d %b %Y") == "%d %b %Y"
    for faux in ("", "JJ/MM", "JJ MMM AAAA", "AAAA-MM-JJ hh", "AAAA-MM-JX"):
        with pytest.raises(ConversionErreur):
            strf(faux)
    with pytest.raises(SaisieErreur):
        OPERATIONS["convertir"].ecrire("t", {"types": [{"colonne": "a", "type": "Float64", "origine": "date"}]})
    assert origine("Datetime(time_unit='us', time_zone=None)") == "heure" and origine("UInt8") == "entier"


def test_deviner():
    assert deviner(["03/02/2024", "28/12/2024"]) == "JJ/MM/AAAA"
    assert deviner(["02/28/2024", "02/03/2024", "12/31/2024"]) == "MM/JJ/AAAA"
    assert deviner(["20240203", "20241231", ""]) == "AAAAMMJJ"
    assert deviner(["03022024", "31122024"]) == "JJMMAAAA"
    assert deviner(["03/02/24"]) == "JJ/MM/AA"
    assert deviner(["3/2/2024 4:05"]) == "JJ/MM/AAAA hh:mm"
    assert deviner(["2024-02-03T04:05:06"]) == "AAAA-MM-JJThh:mm:ss"
    assert deviner(["45325", "45326"]) == "Numéro Excel"
    assert deviner(["abc", "12"]) == deviner([]) == ""
    for m in conversion.MODELES_DATE:  # tout ce qui est proposé se lit
        assert deviner([dt.date(2032, 11, 27).strftime(strf(m))]) == m, m


def test_format_devine_par_le_moteur():
    code = 'import polars as pl\nt = pl.LazyFrame({"i": [None, 20240203], "f": [20240203.0, None], "s": ["2024-02-03", "x"], "v": [1.5, 2.5]})\n'
    for c, attendu in (("i", "AAAAMMJJ"), ("f", "AAAAMMJJ"), ("s", ""), ("v", "")):
        assert moteur.traiter({"op": "format_date", "code": code, "table": "t", "colonne": c})["format"] == attendu, c
