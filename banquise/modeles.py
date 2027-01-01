"""Modèles : les étapes d'une table, gardées dans un fichier et posées ensuite sur une autre.

Contrairement à un script, un modèle n'est pas une étape à part : il ajoute des étapes ordinaires, que l'on
voit dans la liste et que l'on peut modifier ou supprimer une à une. Sa table s'y appelle « lf ».
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field

from . import extraits, modules, script
from .extraits import GENERIQUE
from .modules import ModuleErreur
from .operations import OPERATIONS


@dataclass
class Matiere:
    """Ce qu'un onglet peut donner à un modèle."""

    etapes: list[script.Etape] = field(default_factory=list)  # dans l'extrait, où la table s'appelle « lf »
    texte: str = ""
    avant: int = 0  # dernière ligne du script entier avant la première étape : la table y a ses champs d'origine


def matiere(source: str, table: str, tables) -> Matiere:
    """Étapes de l'onglet qu'un modèle peut reprendre : sans l'ouverture du fichier ni ce qui fait d'autres tables."""
    extrait = extraits.extraire(source, table, tables)
    liste = extraits.blocs(extrait.texte)
    departs = {id(b) for b in extraits._departs(liste)}
    prises = [b.etape for b in liste if b.etape.active and id(b) not in departs and b.etape.genre in ("operation", "libre") and b.ecrits == {GENERIQUE}]
    dernier = max((b.etape.fin for b in liste if id(b) in departs), default=0)
    prises = [e for e in prises if e.debut > dernier]
    avant = extrait.places[prises[0].debut - 1] if prises else 0
    return Matiere(prises, extrait.texte, avant)


def _reglages(texte: str) -> list[str]:
    return [x for x in texte.splitlines() if x.startswith((f"{script.FORMAT}{GENERIQUE}[", f"{script.FORMAT}{GENERIQUE} = {{"))]


def ecrire(m: Matiere, choisies: list[int], affichage: bool, colonnes: list, titre: str, aide: str = "", auteur: str = "") -> str:
    """Texte du modèle. `colonnes` : champs de la table avant la première étape, pour savoir lesquels seront demandés."""
    lignes = m.texte.splitlines()
    etapes = [m.etapes[i] for i in sorted(choisies)]
    blocs = ["\n".join(lignes[script._avec_commentaires(lignes, e.debut) - 1 : e.fin]) for e in etapes]
    reglages = _reglages(m.texte) if affichage else []
    if not blocs and not reglages:
        raise ModuleErreur("Choisissez au moins une étape")
    code = "\n".join(blocs) + "\n" if blocs else ""
    arbre = ast.parse(code)
    cites = {n.value for n in ast.walk(arbre) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    cites |= {c for x in reglages if (r := script._LIGNE_FORMAT.match(x)) for c in [r[2]]}
    for v in script.vues("\n".join(reglages)).values():
        cites |= {*v["masquer"], *v["figer"]}
    appeles = {n.func.id for n in ast.walk(arbre) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id.startswith(modules.PREFIXE)}
    recopies = [
        "\n".join(lignes[n.lineno - 1 : n.end_lineno]) for n in ast.parse(m.texte).body if isinstance(n, ast.FunctionDef) and n.name in appeles
    ]
    lus = set().union(*(script.noms(n)[0] for n in arbre.body), set()) - {GENERIQUE, "pl"} - appeles - set(dir(__builtins__) if not isinstance(__builtins__, dict) else __builtins__)
    fiche = {"genre": modules.MODELE, "titre": titre, "aide": aide, "auteur": auteur, "version": "1.0", "champs": {c: t for c, t in colonnes if c in cites}, "tables": sorted(lus)}
    morceaux = ["import polars as pl\n", modules.ecrire_fiche(fiche)]
    morceaux += [r + "\n" for r in recopies]
    if reglages:
        morceaux.append("\n".join(reglages) + "\n")
    return "\n".join([*morceaux, code]) if code else "\n".join(morceaux)


def a_choisir(fiche: modules.Fiche, colonnes: list) -> dict[str, str | None]:
    """Champs attendus par le modèle et absents de la table, avec le champ le plus proche de la table."""
    noms = [c for c, _ in colonnes]
    libres = [c for c in noms if c not in fiche.champs]
    sortie = {}
    for c in fiche.champs:
        if c not in noms:
            trouve = modules.ressemblant([c], libres)
            sortie[c] = trouve
            if trouve:
                libres.remove(trouve)
    return sortie


def appliquer(source: str, table: str, texte: str, noms: dict[str, str]) -> str:
    """Le script, avec les étapes du modèle à la fin. `noms` : champ de la table -> nom attendu par le modèle."""
    arbre = modules.analyser(texte)
    lignes = texte.splitlines()
    pris = script.noms_pris(source)
    # Des noms propres au modèle peuvent déjà servir dans le travail.
    fonctions = {n.name: n for n in arbre.body if isinstance(n, ast.FunctionDef)}
    existantes = {n.name: ast.dump(n) for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}
    changes = {}
    for nom, n in fonctions.items():
        if existantes.get(nom) == ast.dump(n):
            continue
        nouveau = script.nom_libre(nom, pris)
        if nouveau != nom:
            changes[nom] = nouveau
        bloc = "\n".join(lignes[n.lineno - 1 : n.end_lineno])
        modules.A_RECOPIER[nouveau] = re.sub(rf"^def {nom}\(", f"def {nouveau}(", bloc, count=1, flags=re.M)
    garder = [n for n in arbre.body if not isinstance(n, (ast.FunctionDef, ast.Import, ast.ImportFrom)) and not _fiche(n) and not (n is arbre.body[0] and isinstance(n, ast.Expr))]
    for n in garder:
        ecrits = script.noms(n)[1]
        if ecrits != {GENERIQUE}:
            raise ModuleErreur(f"Ce modèle n'est pas correct : ligne {n.lineno}, chaque étape doit s'écrire « {GENERIQUE} = … »")
    brut = lignes
    blocs = ["\n".join(brut[script._avec_commentaires(brut, n.lineno) - 1 : n.end_lineno]) for n in garder]
    code = "\n".join(blocs) + "\n" if blocs else ""
    for ancien, nouveau in changes.items():
        code = re.sub(rf"\b{ancien}\(", f"{nouveau}(", code)
    reglages = "".join(x + "\n" for x in _reglages(texte))
    adapte = script.renommer_table(reglages + code, GENERIQUE, table)
    poses = [x for x in adapte.splitlines(keepends=True) if x.startswith(script.FORMAT)]
    code = "".join(x for x in adapte.splitlines(keepends=True) if not x.startswith(script.FORMAT))
    if noms:
        code = OPERATIONS["renommer"].ecrire(table, {"noms": [{"colonne": a, "nouveau": b} for a, b in noms.items()]}) + "\n" + code
    source = script.ajouter(source, code)
    return _poser(source, table, poses)


def _poser(source: str, table: str, poses: list[str]) -> str:
    """Formats et champs masqués ou figés du modèle, à la place de ceux de la table."""
    for (_, colonne), code in script.formats("".join(poses)).items():
        source = script.changer_formats(source, table, [colonne], code)
    for v in script.vues("".join(poses)).values():
        source = script.changer_vue(source, table, masquer=v["masquer"], figer=v["figer"])
    return source


def _fiche(n: ast.stmt) -> bool:
    return isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id == modules.FICHE
