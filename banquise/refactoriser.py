"""Simplifie les étapes d'une table sans changer son résultat.

Seules les étapes reconnues sont touchées, et seulement par des règles dont le
résultat est toujours le même. Le code libre, et toute étape d'une autre table
qui lit celle-ci, sont des frontières que rien ne traverse.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import script
from .extraits import blocs
from .formule import traduire
from .operations import OPERATIONS

# Une formule qui regarde d'autres lignes dépend de l'ordre et des filtres.
_AUTRES_LIGNES = re.compile(r"\.(over|sum|mean|median|min|max|std|var|count|n_unique|rank|cum_\w+|shift)\(|int_range|pl\.len\(")
# Une conversion peut échouer sur une ligne qu'une étape précédente écartait.
_RISQUE = re.compile(r"\.(cast|to_date|to_datetime|to_integer|to_decimal|strptime)\(")
TOUTES = "*"  # l'étape regarde toutes les colonnes


@dataclass
class Pas:
    """Une étape reconnue de la table : colonnes lues et écrites, ou une frontière."""

    etape: script.Etape
    op: str = ""  # vide : frontière
    p: dict = field(default_factory=dict)
    lit: set[str] = field(default_factory=set)
    ecrit: set[str] = field(default_factory=set)
    libre: bool = False  # la formule ne dépend que de sa ligne
    sur: bool = False  # et ne peut pas échouer


def _pas(e: script.Etape, table: str, texte: str) -> Pas:
    if e.genre != "operation" or e.operation.startswith("module:") or e.table != table or e.cible != table:
        return Pas(e)
    p, op = e.params, e.operation
    if " ".join(texte.split()) != " ".join(OPERATIONS[op].ecrire(table, p).split()):
        return Pas(e)  # un commentaire personnel serait perdu
    x = Pas(e, op, p)
    if op in ("filtrer", "colonne"):
        code = traduire(p["formule"])
        x.lit, x.libre, x.sur = script.colonnes_citees(p["formule"]), not _AUTRES_LIGNES.search(code), not _RISQUE.search(code)
        if op == "colonne":
            x.ecrit = {p["nom"].strip()}
    elif op == "trier":
        x.lit = {c["colonne"] for c in p["cles"]}
    elif op == "convertir":
        x.lit = x.ecrit = {t["colonne"] for t in p["types"]}
    elif op == "supprimer":
        x.ecrit = set(p["colonnes"])
    elif op in ("retirer_vides", "dedoublonner"):
        x.lit = set(p["colonnes"]) or {TOUTES}
    elif op == "correspondance":
        x.lit, x.ecrit = {p["cle"]}, {p["nom"].strip()}
    elif op == "renommer":
        x.lit = x.ecrit = {v for n in p["noms"] for v in n.values()}
    elif op in ("garder", "limiter"):
        x.lit = {TOUTES}
    else:
        return Pas(e)
    return x


def _separes(a: Pas, b: Pas) -> bool:
    """Aucune des deux étapes ne change ce que l'autre lit ou écrit."""
    if TOUTES in a.lit and b.ecrit or TOUTES in b.lit and a.ecrit:
        return False
    return not (a.ecrit & (b.lit | b.ecrit) or b.ecrit & a.lit)


def _traverse(a: Pas, entre: list[Pas], sauf=()) -> bool:
    """L'étape peut changer de place avec toutes celles-ci."""
    for b in entre:
        if b.op not in ("filtrer", "colonne", "trier", "convertir", "supprimer", "retirer_vides", "correspondance") or b.op in sauf:
            return False
        if b.op in ("filtrer", "colonne") and not b.libre or not _separes(a, b):
            return False
    return True


def _reunir(a: Pas, b: Pas, entre: list[Pas]) -> tuple[str, dict, bool] | None:
    """(opération, paramètres, à la place de la première étape) pour deux étapes qui n'en font qu'une."""
    p, q = a.p, b.p
    if a.op != b.op:
        if entre:
            return None
        if (a.op, b.op) == ("supprimer", "garder"):
            return "garder", q, False
        if (a.op, b.op) == ("garder", "supprimer") and (reste := [c for c in p["colonnes"] if c not in q["colonnes"]]):
            return "garder", {"colonnes": reste}, False
        return None
    if a.op == "filtrer":
        if not (a.libre and b.libre and _traverse(b, entre)) or p.get("detail") or q.get("detail"):
            return None
        if traduire(p["formule"]) == traduire(q["formule"]):
            return "filtrer", p, True
        if a.lit != b.lit or not (a.sur and b.sur):
            return None
        return "filtrer", {"formule": f"ET({'; '.join([*parties(p['formule']), *parties(q['formule'])])})"}, True
    if a.op == "trier":
        noms = {c["colonne"] for c in q["cles"]}
        return ("trier", {"cles": q["cles"] + [c for c in p["cles"] if c["colonne"] not in noms]}, False) if _traverse(a, entre) else None
    if a.op == "supprimer":
        return ("supprimer", {"colonnes": p["colonnes"] + q["colonnes"]}, False) if _traverse(a, entre) else None
    if a.op == "convertir":
        if a.lit & b.lit or not _traverse(a, entre):
            return None
        ecrire = OPERATIONS["convertir"].appel
        ensemble = ecrire("x", p)[:-1] + ", " + ecrire("x", q).removeprefix("x.with_columns(")
        for tolerer in {p["tolerer"], q["tolerer"]}:
            if ecrire("x", r := {"types": p["types"] + q["types"], "tolerer": tolerer}) == ensemble:
                return "convertir", r, False
        return None
    if a.op == "retirer_vides":
        if TOUTES in a.lit | b.lit:
            return None if entre else ("retirer_vides", {"colonnes": []}, True)
        return ("retirer_vides", {"colonnes": list(dict.fromkeys(p["colonnes"] + q["colonnes"]))}, True) if _traverse(b, entre) else None
    if a.op == "colonne" and p["nom"].strip() == q["nom"].strip():
        if p == q and a.libre and not a.lit & a.ecrit and not any(not x.op or TOUTES in x.lit or x.ecrit & (a.lit | a.ecrit) for x in entre):
            return "colonne", p, True
        return ("colonne", q, False) if not entre and not b.lit & a.ecrit else None
    if entre:
        return None
    if a.op == "renommer":
        suite = {n["colonne"]: n["nouveau"].strip() for n in q["noms"]}
        noms = [{"colonne": n["colonne"], "nouveau": suite.pop(n["nouveau"].strip(), n["nouveau"].strip())} for n in p["noms"]]
        return "renommer", {"noms": noms + [{"colonne": c, "nouveau": n} for c, n in suite.items()]}, False
    if a.op == "limiter":
        return ("limiter", {"n": min(int(p["n"]), int(q["n"]))}, True) if int(p["n"]) >= 0 and int(q["n"]) >= 0 else None
    if a.op == "garder":
        return "garder", q, False
    if a.op == "dedoublonner" and set(p["colonnes"]) == set(q["colonnes"]):
        return "dedoublonner", p, True
    return None


def parties(formule: str) -> list[str]:
    """Conditions d'un `ET(…)` qui prend toute la formule, sinon la formule elle-même."""
    f = formule.strip()
    if not re.match(r"ET\(", f, re.I) or not f.endswith(")"):
        return [f]
    parties, niveau, debut, texte = [], 0, 3, ""
    for i, c in enumerate(f[3:-1], 3):
        if texte:
            texte = "" if c == texte else texte
        elif c == '"':
            texte = c
        elif c == "[":
            texte = "]"
        elif c in "()":
            niveau += 1 if c == "(" else -1
            if niveau < 0:
                return [f]
        elif c == ";" and not niveau:
            parties.append(f[debut:i].strip())
            debut = i + 1
    return [*parties, f[debut:-1].strip()]


def _changer(source: str, retraits: list[script.Etape], garde: script.Etape | None = None, code: str = "") -> str:
    for e in sorted([*retraits, *([garde] if garde else [])], key=lambda e: -e.debut):
        source = script.remplacer(source, e, code if e is garde else "")
    return source


def _une(source: str, table: str) -> str | None:
    """Applique une règle, ou rend None s'il n'y a plus rien à simplifier."""
    lignes = source.splitlines()
    pas: list[Pas] = []
    for b in blocs(source):
        e = b.etape
        if not e.active or table not in b.lus | b.ecrits:
            continue
        if table not in b.lus and b.ecrits == {table} and e.genre in ("source", "operation"):
            # La table repart de zéro : ce qui précède ne sert plus, si personne ne l'a lu.
            if pas and all(x.op or x.etape.genre in ("source", "operation") and x.etape.cible == table for x in pas):
                return _changer(source, [x.etape for x in pas])
        pas.append(_pas(e, table, "\n".join(lignes[e.debut - 1 : e.fin])))
    for j, b in enumerate(pas):
        if b.op == "renommer":
            utiles = [n for n in b.p["noms"] if n["colonne"] != n["nouveau"].strip()]
            if len(utiles) < len(b.p["noms"]):
                return _changer(source, [] if utiles else [b.etape], b.etape if utiles else None, OPERATIONS["renommer"].ecrire(table, {"noms": utiles}) if utiles else "")
        for i in range(j - 1, -1, -1):
            a = pas[i]
            if not a.op or not b.op:
                break
            if r := _reunir(a, b, pas[i + 1 : j]):
                op, p, premiere = r
                garde, retrait = (a, b) if premiere else (b, a)
                return _changer(source, [retrait.etape], garde.etape, OPERATIONS[op].ecrire(table, p))
    return None


def _sans_repetitions(source: str, table: str) -> str:
    """Un seul import de Polars, et un seul réglage d'affichage de chaque sorte : le dernier."""
    lignes, vus, garder = source.splitlines(keepends=True), set(), []
    for x in reversed(lignes):
        m = re.match(rf"^#: {re.escape(table)}(\[.+?\])? = ", x)
        if not m or m[0] not in vus:
            garder.append(x)
        if m:
            vus.add(m[0])
    source, importe = "".join(reversed(garder)), False
    for e in script.etapes(source):
        if source.splitlines()[e.debut - 1].strip() == script.ENTETE.strip():
            if importe:
                return _sans_repetitions(script.supprimer(source, e), table)
            importe = True
    return source


def simplifier(source: str, table: str) -> str:
    source = _sans_repetitions(source, table)
    while (nouveau := _une(source, table)) is not None:
        source = nouveau
    return source


def compter(source: str, table: str) -> int:
    """Étapes actives qui changent cette table."""
    return sum(b.etape.active and table in b.ecrits for b in blocs(source))
