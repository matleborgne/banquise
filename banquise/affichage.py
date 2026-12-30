"""Valeurs et tailles écrites à la française."""

from __future__ import annotations

import math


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
