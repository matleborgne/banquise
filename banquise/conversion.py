"""Changer le type d'une colonne, quelle que soit la façon dont ses valeurs sont écrites aujourd'hui.

L'utilisateur ne choisit que le type voulu ; l'origine de la colonne décide du code.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter

from .formule import chaine, format_date

NUMERO_EXCEL = "Numéro Excel"  # 45325 pour le 03/02/2024
MODELES_DATE = [
    "JJ/MM/AAAA", "AAAA-MM-JJ", "AAAAMMJJ", "JJ-MM-AAAA", "JJ.MM.AAAA", "AAAA/MM/JJ", "JJ/MM/AA", "JJ-MM-AA", "JJ.MM.AA", "JJMMAAAA",
    "MM/JJ/AAAA", "AAAA-MM", "MM/AAAA", "AAAAMM", "JJMMAA", "AAMMJJ",
]
MODELES_HEURE = ["", " hh:mm", " hh:mm:ss", "Thh:mm", "Thh:mm:ss"]

POURCENT = ["%", "e-2"]  # « 20e-2 » se lit 0,2, sans division ni arrondi
NOMBRE = r""".str.replace_all(r"[\s€$£]", "").str.replace(",", ".", literal=True).replace("", None)"""
VRAI_FAUX = '{"vrai": True, "oui": True, "true": True, "1": True, "faux": False, "non": False, "false": False, "0": False}'
ORIGINES = ("autre", "texte", "entier", "decimal", "date", "heure", "ancien")


class ConversionErreur(ValueError):
    pass


def origine(dtype: str) -> str:
    if dtype.startswith(("Int", "UInt")):
        return "entier"
    if dtype.startswith(("Float", "Decimal")):
        return "decimal"
    if dtype.startswith("Datetime"):
        return "heure"
    return {"String": "texte", "Date": "date"}.get(dtype, "autre")


def usage_format(type_: str, origine_: str) -> str:
    """« lire » si le format dit comment la date est écrite, « ecrire » s'il dit comment l'écrire, sinon vide."""
    if type_ in ("Date", "Datetime") and origine_ in ("texte", "entier", "decimal"):
        return "lire"
    return "ecrire" if type_ in ("String", "Int64") and origine_ in ("date", "heure") else ""


def accepte_remplacements(type_: str, origine_: str) -> bool:
    return origine_ == "texte" and type_ in ("Float64", "Int64")


def format_propose(type_: str, origine_: str) -> str:
    if type_ == "Int64":
        return "AAAAMMJJ"
    return "JJ/MM/AAAA hh:mm:ss" if origine_ == "heure" else "JJ/MM/AAAA"


def strf(modele: str) -> str:
    """« AAAA-MM-JJ » vers « %Y-%m-%d », en refusant ce qui n'est pas compris."""
    modele = modele.strip()
    if not modele:
        raise ConversionErreur("Indiquez le format de la date, par exemple JJ/MM/AAAA ou AAAAMMJJ")
    if "%" in modele:
        code = modele  # écriture de Python, pour ceux qui la connaissent
    else:
        m = re.sub(r"(?i)y", "A", re.sub(r"(?i)d", "J", modele))
        m = re.sub(r"(?i)(?<![a-z])([jmh])(?![a-z])", r"\1\1", m)  # j/m/aaaa
        if re.search(r"(?i)mmm", m):
            raise ConversionErreur("Les mois écrits en lettres ne sont pas reconnus : utilisez MM")
        code = format_date(m)
        if reste := re.sub(r"%.|[TZ]|[^A-Za-z]", "", code):
            raise ConversionErreur(f"Format non reconnu : « {reste} ». Utilisez AAAA, AA, MM, JJ, hh, mm et ss")
    if not re.search("%[Yy]", code) or "%m" not in code:
        raise ConversionErreur("Le format doit contenir au moins l'année (AAAA) et le mois (MM)")
    if ("%H" in code) != ("%M" in code):
        raise ConversionErreur("L'heure s'écrit avec ses minutes : hh:mm")
    return code


def modele(code: str) -> str:
    """Inverse de `strf`, pour réafficher le format d'une étape."""
    lisible = code
    for a, b in (("%Y", "AAAA"), ("%y", "AA"), ("%m", "MM"), ("%d", "JJ"), ("%H", "hh"), ("%M", "mm"), ("%S", "ss")):
        lisible = lisible.replace(a, b)
    return code if "%" in lisible else lisible


def ecrire(colonne: str, type_: str, origine_: str = "autre", format_: str = "", tolerer: bool = False, remplacer: list | None = None) -> str:
    """Expression Polars qui convertit la colonne `colonne`, déjà entre guillemets.

    `remplacer` : paires (texte, remplaçant) appliquées, dans l'ordre, avant de lire un nombre.
    """
    col, strict = f"pl.col({colonne})", ", strict=False" if tolerer else ""
    temporel = origine_ in ("date", "heure")
    if temporel and type_ in ("Float64", "Boolean"):
        raise ConversionErreur("Une date ne peut devenir que du texte, un entier, une date ou une date avec l'heure")
    if origine_ == "ancien":  # code écrit par les versions 0.1 à 0.6
        if type_ == "Date":
            return f'{col}.str.to_date("{strf(format_)}"{strict})'
        return rf"""{col}.str.replace_all(r"\s", "").str.replace(",", ".", literal=True).cast(pl.Float64{strict})"""
    usage = usage_format(type_, origine_)
    if usage == "ecrire":
        texte = f'{col}.dt.to_string("{strf(format_ or format_propose(type_, origine_))}")'
        return texte if type_ == "String" else f"{texte}.cast(pl.Int64{strict})"
    if usage == "lire":
        if format_ == NUMERO_EXCEL:
            nombre = f"{col}{NOMBRE}" if origine_ == "texte" else col
            # Excel compte les jours depuis le 30/12/1899, soit 25 569 jours avant 1970.
            jours = f"{nombre}.cast(pl.Float64{strict}).sub(25569)"
            return f"{jours}.cast(pl.Int32{strict}).cast(pl.Date)" if type_ == "Date" else f"{jours}.mul(86400000).round().cast(pl.Int64{strict}).cast(pl.Datetime(\"ms\"))"
        code = strf(format_)
        if origine_ == "texte":
            col += '.str.strip_chars().replace("", None)'
        else:
            col += (f".cast(pl.Int64{strict})" if origine_ == "decimal" else "") + ".cast(pl.String)"
            col += f".str.zfill({len(modele(code))})"  # 3022024 pour le 03022024
        if type_ == "Date" and "%H" not in code:
            return f'{col}.str.to_date("{code}"{strict})'
        return f'{col}.str.to_datetime("{code}"{strict})' + (".cast(pl.Date)" if type_ == "Date" else "")
    if origine_ == "texte":
        if accepte_remplacements(type_, origine_):
            col += "".join(f".str.replace_all({chaine(a)}, {chaine(b)}, literal=True)" for a, b in remplacer or [] if a)
        if type_ == "Float64":
            return f"{col}{NOMBRE}.cast(pl.Float64{strict})"
        if type_ == "Int64":  # Decimal garde tous les chiffres des grands nombres, et accepte « 12,0 »
            return f"{col}{NOMBRE}.cast(pl.Decimal(38, 6){strict}).cast(pl.Int64{strict})"
        if type_ == "Boolean":
            defaut = "default=None, " if tolerer else ""
            return f'{col}.str.strip_chars().str.to_lowercase().replace("", None).replace_strict({VRAI_FAUX}, {defaut}return_dtype=pl.Boolean)'
    return f"{col}.cast(pl.{type_}{strict})"


# --- Deviner le format d'une date ---------------------------------------------

_MORCEAUX = {"AAAA": r"(?P<a>\d{4})", "AA": r"(?P<c>\d{2})", "MM": r"(?P<m>\d{1,2})", "JJ": r"(?P<j>\d{1,2})"}


def _motif(modele_: str) -> re.Pattern:
    compact = modele_.isalpha()
    texte = re.sub(r"AAAA|AA|MM|JJ|\W", lambda m: _MORCEAUX.get(m[0]) or re.escape(m[0]), modele_)
    return re.compile(texte.replace("{1,2}", "{2}") if compact else texte)


_MOTIFS = [(m, _motif(m)) for m in MODELES_DATE]
_HEURES = {"": "", " hh:mm": r" \d{1,2}:\d{2}", " hh:mm:ss": r" \d{1,2}:\d{2}:\d{2}", "Thh:mm": r"T\d{2}:\d{2}", "Thh:mm:ss": r"T\d{2}:\d{2}:\d{2}"}


def _valide(m) -> bool:
    if not m:
        return False
    g = m.groupdict()
    annee = int(g["a"]) if g.get("a") else 2000 + int(g["c"])
    try:
        dt.date(annee, int(g["m"]), int(g.get("j") or 1))
    except ValueError:
        return False
    return 1900 <= annee <= 2100


def deviner(valeurs: list[str]) -> str:
    """Le format qui lit le plus de valeurs, ou "" si moins d'une sur deux se lit comme une date."""
    valeurs = [v.strip() for v in valeurs if v and v.strip()]
    meilleur, note = "", len(valeurs) / 2
    for h, motif_heure in _HEURES.items():
        fin = re.compile(motif_heure + "$")
        dates = [v[: f.start()] for v in valeurs if (f := fin.search(v))]
        for nom, motif in _MOTIFS:
            n = sum(_valide(motif.fullmatch(d)) for d in dates)
            if n > note:
                meilleur, note = nom + h, n
    if not meilleur and valeurs and all(re.fullmatch(r"\d{4,5}([.,]\d+)?", v) and 3000 < float(v.replace(",", ".")) < 80000 for v in valeurs):
        return NUMERO_EXCEL
    return meilleur


# --- Deviner ce qui gêne la lecture d'un nombre ---------------------------------


def deviner_remplacements(valeurs: list[str]) -> list[list[str]]:
    """Remplacements qui font lire ces textes comme des nombres : pourcentage, séparateur de milliers, unité."""
    valeurs = [re.sub(r"[\s€$£]", "", v) for v in valeurs if v and v.strip()]
    if not valeurs:
        return []
    paires, moitie = [], len(valeurs) / 2
    if any(re.fullmatch(r"[-+−–]?[\d.,'’]+%", v) for v in valeurs):
        paires.append(POURCENT)
    nus = [v.removesuffix("%") for v in valeurs]
    unites = Counter(m[1] for v in nus if (m := re.fullmatch(r"[-+−–]?\d[\d.,'’]*([^\d.,'’]{1,12})", v)))
    if unites:
        unite, n = unites.most_common(1)[0]
        if n > moitie:
            paires.append([unite, ""])
            nus = [v.removesuffix(unite) for v in nus]
    for tiret in "−–":
        if any(re.match(tiret + r"\d", v) for v in nus):
            paires.append([tiret, "-"])
    for sep, decimale in ((".", ","), (",", "."), ("'", ".,"), ("’", ".,")):
        milliers = rf"[-+−–]?\d{{1,3}}({re.escape(sep)}\d{{3}})+"
        # « 1.234 » seul peut être un décimal : il faut une valeur où le doute n'existe pas.
        sur = milliers + (rf"([{decimale}]\d+)?" if sep in "'’" else rf"([{decimale}]\d+|{re.escape(sep)}\d{{3}})")
        if any(re.fullmatch(sur, v) for v in nus):
            paires.append([sep, ""])
    return paires
