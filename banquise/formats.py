"""Formats d'affichage écrits comme dans Excel en français : « # ##0,00 € », « jj/mm/aaaa ».

Un format ne change que l'affichage. Les données et les calculs gardent la
valeur exacte.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

ESPACE = "\u202f"  # espace fine insécable, pour les milliers
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


class FormatErreur(ValueError):
    pass


@dataclass
class Section:
    avant: str
    milliers: bool
    zeros: int  # chiffres minimaux avant la virgule
    decimales: int
    exposant: bool
    apres: str
    rouge: bool
    pourcent: bool


def _decouper(code: str, separateur: str) -> list[str]:
    """Découpe hors des guillemets."""
    morceaux, texte = [""], False
    for c in code:
        if c == '"':
            texte = not texte
        if c == separateur and not texte:
            morceaux.append("")
        else:
            morceaux[-1] += c
    if texte:
        raise FormatErreur("Un guillemet n'est pas refermé")
    return morceaux


_NOMBRE = re.compile(r"(?P<entier>#[ \u202f\u00a0]##0|#*0+)(?P<dec>,0+)?(?P<exp>E\+00)?")


def _section(code: str) -> Section:
    rouge = bool(m := re.match(r"\s*\[rouge\]", code, re.I))
    if m:
        code = code[m.end():]
    cache: list[str] = []

    def cacher(m):
        cache.append(m.group(1))
        return chr(0xE000 + len(cache) - 1)

    masque = re.sub(r'"([^"]*)"', cacher, code)
    m = _NOMBRE.search(masque)
    if not m:
        raise FormatErreur("Il manque la partie chiffrée, par exemple 0 ou # ##0,00")
    avant, apres = masque[: m.start()], masque[m.end():]
    if re.search(r"[#0]", avant + apres):
        raise FormatErreur("Écrivez la partie chiffrée d'un seul bloc, par exemple # ##0,00")

    def montrer(s):
        return re.sub(r"[\ue000-\uf8ff]", lambda x: cache[ord(x.group()) - 0xE000], s).replace(" ", "\u00a0")

    entier = m["entier"]
    milliers = " " in entier or ESPACE in entier or "\u00a0" in entier
    return Section(
        montrer(avant), milliers, 1 if milliers else entier.count("0"), len(m["dec"] or ",") - 1, bool(m["exp"]), montrer(apres), rouge, "%" in avant + apres
    )


def _chiffres(v: Decimal, s: Section) -> str:
    v = abs(v)
    if s.pourcent:
        v *= 100
    if s.exposant:
        return f"{v:.{s.decimales}E}".replace(".", ",") if v else f"0{',' + '0' * s.decimales if s.decimales else ''}E+0"
    with localcontext() as c:
        c.prec = 400
        texte = f"{v.quantize(Decimal(1).scaleb(-s.decimales), ROUND_HALF_UP):f}"
    entier, _, dec = texte.partition(".")
    entier = entier.zfill(s.zeros)
    if s.milliers:
        entier = f"{int(entier):,}".replace(",", ESPACE)
    return entier + ("," + dec if dec else "")


def nombre(code: str):
    """Fonction `valeur -> (texte, en rouge)` pour un format numérique."""
    parties = _decouper(code, ";")
    if len(parties) > 3:
        raise FormatErreur("Un format a trois parties au plus : positif ; négatif ; zéro")
    sections = [_section(p) for p in parties]

    def formater(v):
        if isinstance(v, float) and not math.isfinite(v):
            return ("NaN" if v != v else "∞" if v > 0 else "-∞"), False
        d = Decimal(str(v))
        if d < 0 and len(sections) > 1:
            s, signe = sections[1], ""
        elif d == 0 and len(sections) > 2:
            s, signe = sections[2], ""
        else:
            s, signe = sections[0], "-" if d < 0 else ""
        chiffres = _chiffres(d, s)
        if signe and not re.search(r"[1-9]", chiffres):
            signe = ""  # -0,001 arrondi à 0,00
        return signe + s.avant + chiffres + s.apres, s.rouge

    return formater


_DATE = re.compile(r'"[^"]*"|j{1,4}|m{1,4}|a{4}|a{2}|h{1,2}|s{1,2}', re.I)


def date(code: str):
    """Fonction `texte ISO -> (texte, False)` pour un format de date."""
    if code.count('"') % 2:
        raise FormatErreur("Un guillemet n'est pas refermé")
    morceaux, position, heure = [], 0, False
    for m in _DATE.finditer(code):
        morceaux.append(("texte", code[position : m.start()]))
        position, t = m.end(), m.group()
        if t[0] == '"':
            morceaux.append(("texte", t[1:-1]))
            continue
        t = t.lower()
        if t[0] == "m" and len(t) <= 2 and heure:
            t = "min"
        if t[0] in "jah" or t[0] == "s" or t[0] == "m":
            heure = t[0] == "h"
        morceaux.append(("champ", t))
    morceaux.append(("texte", code[position:]))
    if not any(g == "champ" for g, _ in morceaux):
        raise FormatErreur("Il manque une partie de date, par exemple jj/mm/aaaa")
    champs = {
        "jjjj": lambda d: JOURS[d.weekday()], "jjj": lambda d: JOURS[d.weekday()][:3] + ".", "jj": lambda d: f"{d.day:02}", "j": lambda d: str(d.day),
        "mmmm": lambda d: MOIS[d.month - 1], "mmm": lambda d: MOIS_COURTS[d.month - 1], "mm": lambda d: f"{d.month:02}", "m": lambda d: str(d.month),
        "aaaa": lambda d: f"{d.year:04}", "aa": lambda d: f"{d.year % 100:02}", "hh": lambda d: f"{d.hour:02}", "h": lambda d: str(d.hour),
        "min": lambda d: f"{d.minute:02}", "ss": lambda d: f"{d.second:02}", "s": lambda d: str(d.second),
    }

    def formater(v):
        try:
            d = dt.datetime.fromisoformat(v)
        except ValueError:
            return str(v), False  # année hors du calendrier de Python
        return "".join(t if g == "texte" else champs[t](d) for g, t in morceaux), False

    return formater


def genre(dtype: str) -> str | None:
    if dtype.startswith(("Int", "UInt", "Float", "Decimal")):
        return "nombre"
    return "date" if dtype.startswith("Date") else None


def compiler(code: str, dtype: str):
    """Formateur pour ce type de colonne, ou None si le format ne s'y applique pas."""
    g = genre(dtype)
    if g is None:
        return None
    try:
        return (nombre if g == "nombre" else date)(code)
    except FormatErreur:
        return None


# --- Vers Excel ------------------------------------------------------------


def vers_excel(code: str, dtype: str) -> str | None:
    """Le même format dans la notation interne des fichiers .xlsx, qui est anglaise."""
    if compiler(code, dtype) is None:
        return None
    if genre(dtype) == "date":
        lettres = str.maketrans("jJaA", "ddyy")
        sortie = "".join(
            m.group() if m.group().startswith('"') else m.group().translate(lettres).lower() if _DATE.fullmatch(m.group()) else f'"{m.group()}"'
            for m in re.finditer(r'"[^"]*"|j{1,4}|m{1,4}|a{4}|a{2}|h{1,2}|s{1,2}|.', code, re.I)
        )
        return "[$-40C]" + sortie
    sections = [_section(p) for p in _decouper(code, ";")]

    def ecrire(s: Section) -> str:
        def entourer(t):
            return "".join(x if x == "%" else f'"{x}"' for x in re.split(r"(%)", t) if x)

        entier = "#,##0" if s.milliers else "0" * s.zeros
        dec = "." + "0" * s.decimales if s.decimales else ""
        return f"{'[Red]' if s.rouge else ''}{entourer(s.avant)}{entier}{dec}{'E+00' if s.exposant else ''}{entourer(s.apres)}"

    return ";".join(map(ecrire, sections))


# --- Choix proposés dans le dialogue ---------------------------------------

SYMBOLES = [("", "Aucun"), ("€", "€"), ("$", "$"), ("£", "£"), ("CHF", "CHF"), ("%", "% (valeur × 100)"), ("k€", "k€"), ("kg", "kg"), ("h", "h")]
NEGATIFS = [("simple", "-1 000"), ("espace", "- 1 000"), ("rouge", "-1 000 en rouge"), ("parentheses", "(1 000)")]
DATES = ["jj/mm/aaaa", "jj/mm/aa", "j mmmm aaaa", "jjjj j mmmm aaaa", "jj mmm aaaa", "mmmm aaaa", "mm/aaaa", "aaaa", "aaaa-mm-jj"]
DATES_HEURES = ["jj/mm/aaaa hh:mm", "jj/mm/aaaa hh:mm:ss", *DATES]


def composer(decimales: int, milliers: bool, symbole: str, negatifs: str) -> str:
    base = ("# ##0" if milliers else "0") + ("," + "0" * decimales if decimales else "")
    if symbole:
        base += " " + (symbole if symbole in "€$£%" else f'"{symbole}"')
    return base + {"simple": "", "espace": f";- {base}", "rouge": f";[Rouge]-{base}", "parentheses": f";({base})"}[negatifs]


def decomposer(code: str) -> tuple | None:
    """Inverse de `composer`, ou None pour un format personnalisé."""
    for decimales in range(11):
        for milliers in (True, False):
            for symbole, _ in SYMBOLES:
                for negatifs, _ in NEGATIFS:
                    if composer(decimales, milliers, symbole, negatifs) == code:
                        return decimales, milliers, symbole, negatifs
    return None
