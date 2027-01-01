"""Valeurs et tailles écrites à la française."""

from __future__ import annotations

import math
import unicodedata


def cellule(v, dtype: str) -> str:
    if v is None:
        return "vide"
    if isinstance(v, bool):
        return "vrai" if v else "faux"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v):
            return "NaN"
        if math.isinf(v):
            return "∞" if v > 0 else "-∞"
        v += 0.0  # « -0 », laissé par un arrondi, s'écrit « 0 »
        texte = f"{v:.15g}"
        if "e" not in texte and "." in texte and len(texte.split(".")[1]) > 6 and abs(v) >= 0.001:
            texte = f"{v:.6f}".rstrip("0").rstrip(".")
        return texte.replace(".", ",")
    if dtype == "Date" and len(v) == 10:
        return f"{v[8:]}/{v[5:7]}/{v[:4]}"
    if dtype.startswith("Datetime"):
        return f"{v[8:10]}/{v[5:7]}/{v[:4]} {v[11:]}"
    return str(v).replace("\n", " ⏎ ")


def numerique(dtype: str) -> bool:
    return dtype.startswith(("Int", "UInt", "Float", "Decimal"))


def nombre(n: int) -> str:
    return f"{n:,}".replace(",", "\u202f")


def taille(octets: float) -> str:
    for unite in ("octets", "ko", "Mo", "Go"):
        if octets < 1000:
            return f"{octets:.0f} {unite}" if octets >= 10 or unite == "octets" else f"{octets:.1f} {unite}".replace(".", ",")
        octets /= 1000
    return f"{octets:.1f} To".replace(".", ",")


def duree(s: float) -> str:
    return f"{s * 1000:.0f} ms" if s < 1 else f"{s:.1f} s".replace(".", ",")


def tsv(colonnes: list, lignes: list) -> str:
    """Texte à coller dans un tableur français."""

    def ecrire(v, dtype):
        texte = "" if v is None else str(v) if isinstance(v, str) and not dtype.startswith("Date") else cellule(v, dtype)
        if dtype.startswith("Decimal"):
            texte = texte.replace(".", ",")
        return '"' + texte.replace('"', '""') + '"' if any(x in texte for x in '\t\n\r"') else texte

    sortie = ["\t".join(ecrire(c, "String") for c, _ in colonnes)]
    sortie += ["\t".join(ecrire(v, t) for v, (_, t) in zip(x, colonnes, strict=True)) for x in lignes]
    return "\n".join(sortie) + "\n"


def _plat(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.casefold()) if not unicodedata.combining(c))


def correspond(nom: str, recherche: str) -> bool:
    """Un nom de colonne contient-il ce mot, sans tenir compte des accents ni des majuscules ?

    Plusieurs mots doivent tous s'y trouver ; une virgule ou un point-virgule sépare deux recherches.
    """
    choix = [x.split() for x in _plat(recherche).replace(";", ",").split(",") if x.strip()]
    return not choix or any(all(mot in _plat(nom) for mot in mots) for mots in choix)
