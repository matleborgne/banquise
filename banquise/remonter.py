"""Du double clic au filtre : poser ou retirer une condition, et remonter d'un total aux lignes qui l'ont produit."""

from __future__ import annotations

from datetime import date, datetime

from . import extraits, script
from .formule import FormuleErreur, crochets, traduire, valeur
from .operations import OPERATIONS
from .refactoriser import parties


def condition(colonne: str, dtype: str, v) -> str:
    """Formule qui garde les lignes ayant cette valeur."""
    if v is None:
        return f"ESTVIDE({crochets(colonne)})"
    if dtype.startswith("Decimal"):
        v = float(v)
    simple = not isinstance(v, str) or len(v) <= 2000 and dtype.startswith(("String", "Date", "Categorical", "Enum"))
    if v != v or isinstance(v, (list, dict)) or not simple:
        raise FormuleErreur("Le filtre par double clic n'existe pas pour ce type de valeur")
    return f"{crochets(colonne)} = {valeur(v, dtype)}"


def condition_titre(colonne: str, v) -> str:
    """La même, pour une valeur que le tableau croisé a mise en titre."""
    if isinstance(v, bool):
        return condition(colonne, "Boolean", v)
    if isinstance(v, date):
        return condition(colonne, "Datetime" if isinstance(v, datetime) else "Date", str(v))
    return condition(colonne, "String" if isinstance(v, str) else "Float64", v)


def conditions(op: str, p: dict, colonnes: list, ligne: list | None, colonne: str) -> list[str]:
    """Filtres à poser sur les données de départ pour retrouver ce que montre une case, ou un titre si `ligne` est None.

    Une étiquette ne filtre que sur elle-même ; un résultat, sur toute sa ligne et sur le titre de sa colonne.
    """
    cles = p["cles"] if op == "regrouper" else p["index"]
    types = dict(colonnes)
    sortie = parties(p["filtre"]) if p.get("filtre") else []
    if ligne is not None:
        valeurs = dict(zip(types, ligne, strict=True))
        choisies = [colonne] if colonne in cles else cles
        if absente := next((c for c in choisies if c not in types), None):
            raise FormuleErreur(f"La colonne « {absente} » n'est plus dans ce tableau : impossible de retrouver les données de départ")
        sortie += [condition(c, types[c], valeurs[c]) for c in choisies]
    if colonne not in cles and op != "regrouper":
        sortie += [condition_titre(c, v) for c, v in OPERATIONS[op].origine(p).get(colonne, [])]
    return list(dict.fromkeys(sortie))


def _siennes(source: str, table: str) -> list[script.Etape]:
    """Filtres actifs de la table, depuis la dernière étape qui l'a créée."""
    sortie = []
    for b in reversed(extraits.blocs(source)):
        e = b.etape
        if not e.active or table not in b.ecrits:
            continue
        if e.operation == "filtrer" and e.table == table:
            sortie.append(e)
        elif e.table != table:
            break
    return sortie


def retirer(source: str, table: str, formule: str) -> str | None:
    """Le script sans cette condition, si un filtre de la table la pose déjà ; sinon None."""
    voulu, trouve = traduire(formule), False
    for e in _siennes(source, table):  # de la fin vers le début : les places restent justes
        morceaux = parties(e.params["formule"])
        reste = [m for m in morceaux if traduire(m) != voulu]
        if len(reste) == len(morceaux):
            continue
        trouve = True
        if reste:
            p = e.params | {"formule": reste[0] if len(reste) == 1 else f"ET({'; '.join(reste)})"}
            source = script.remplacer(source, e, OPERATIONS["filtrer"].ecrire(table, p))
        else:
            source = script.supprimer(source, e)
    return source if trouve else None


def montrer(source: str, table: str, formules: list[str]) -> str:
    """Remplace le détail demandé auparavant sur cette table par celui-ci."""
    for e in _siennes(source, table):
        if e.params.get("detail"):
            source = script.supprimer(source, e)
    poses = {traduire(e.params["formule"]) for e in _siennes(source, table)}
    for f in formules:
        if traduire(f) not in poses:
            source = script.ajouter(source, OPERATIONS["filtrer"].ecrire(table, {"formule": f, "detail": True}))
    return source
