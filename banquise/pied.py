"""Textes sous la table : nombre de lignes, et mesures des colonnes choisies."""

from __future__ import annotations

from .affichage import nombre
from .formats import genre
from .statistiques import ecrire_mesure


def pluriel(n: int, mot: str) -> str:
    """« 1 ligne filtrée », « 3 lignes filtrées »."""
    s = "s" if n > 1 else ""
    return f"{nombre(n)} " + " ".join(m + s for m in mot.split())


def dire_lignes(total: int, avant: int | None, filtre: bool) -> str:
    if not filtre:
        return pluriel(total, "ligne")
    texte = pluriel(total, "ligne filtrée")
    # Une étape a pu ajouter des lignes depuis le filtre : la comparaison n'aurait plus de sens.
    return texte + f" sur {nombre(avant)}" if avant is not None and avant >= total else texte


def dire_colonnes(noms: list[str], types: dict, codes: dict, r: dict) -> str:
    """Résumé d'une ou plusieurs colonnes, à la façon de la barre d'état d'Excel."""
    n, mesures = r["lignes"], r["colonnes"]
    vides = sum(m["vides"] for m in mesures)
    titre = noms[0] if len(noms) == 1 else f"{len(noms)} colonnes"
    textes = ["aucune case vide" if not vides else pluriel(vides, "case vide")]
    genres = {genre(types[c]) for c in noms}
    remplies = n * len(noms) - vides
    # Un même format pour toutes les colonnes choisies, sinon l'écriture ordinaire.
    code = codes.get(noms[0], "") if len({codes.get(c, "") for c in noms}) == 1 else ""
    if genres == {"nombre"} and remplies:
        if len(noms) == 1:
            somme, moyenne = mesures[0]["somme"], mesures[0]["moyenne"]
            dtype = types[noms[0]]
        else:
            valeurs = [float(m["somme"] or 0) for m in mesures]
            somme, dtype = sum(valeurs), "Float64"
            moyenne = somme / remplies
            if all(types[c].startswith(("Int", "UInt")) for c in noms):
                somme = sum(m["somme"] or 0 for m in mesures)
        if isinstance(somme, str):  # décimal exact, transmis en texte
            somme = float(somme)
        if isinstance(moyenne, str):
            moyenne = float(moyenne)
        textes += [f"somme {ecrire_mesure(somme, dtype, code)}", f"moyenne {ecrire_mesure(moyenne, 'Float64', code)}"]
    elif genres == {"date"} and remplies:
        bornes = [(m["premiere"], m["derniere"]) for m in mesures if m["premiere"] is not None]
        dtype = types[noms[0]] if len({types[c] for c in noms}) == 1 else "Date"
        a, b = min(x[0] for x in bornes), max(x[1] for x in bornes)
        if dtype == "Date":
            a, b = a[:10], b[:10]
        textes += [f"du {ecrire_mesure(a, dtype, code)} au {ecrire_mesure(b, dtype, code)}"]
    return f"{titre} : " + "  ·  ".join(textes)
