"""Modules ajoutés par l'utilisateur : scripts, modèles et modules complets.

Un module reste un fichier Python ordinaire, qui fonctionne sans l'application. Sa fiche (titre, réglages…)
tient dans un dictionnaire `BANQUISE`, lu sans jamais exécuter le fichier.

Un script utilisé par une table est recopié dans le script de travail, dans une fonction `mod_…`. Le travail
se rejoue donc ailleurs, même sans le module, et une nouvelle version du module ne change pas un ancien travail.
"""

from __future__ import annotations

import ast
import hashlib
import io
import os
import re
import shutil
import stat
import tempfile
import tokenize
import zipfile
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from importlib import util

from . import config
from .formule import chaine
from .operations import Champ, Operation, exiger, identifiant
from .plateforme import WINDOWS

SCRIPT, MODELE, COMPLET = "script", "modele", "complet"
GENRES = {COMPLET: "Modules complets", SCRIPT: "Scripts", MODELE: "Modèles"}
UN_GENRE = {COMPLET: "Module complet", SCRIPT: "Script", MODELE: "Modèle"}
EXPLICATIONS = {
    COMPLET: "Une fonction en plus, avec sa propre vue",
    SCRIPT: "Un traitement en une étape, avec ses réglages",
    MODELE: "Des étapes prêtes à l'emploi, à poser sur une table",
}
PREFIXE = "mod_"
FICHE = "BANQUISE"
PRINCIPAL = "module.py"  # fichier principal d'un module complet
CALCULS = "calculs.py"  # ses calculs, faits à part de l'interface
NOUVELLE = "nouvelle table"
TAILLE_MAX, FICHIERS_MAX = 20_000_000, 300

GENRES_REGLAGES = [
    ("champ", "Un champ de la table"), ("champs", "Plusieurs champs"), ("nombre", "Un nombre"), ("nombres", "Une liste de nombres"),
    ("texte", "Un texte"), ("textes", "Une liste de textes"), ("oui_non", "Oui ou non"), ("choix", "Un choix dans une liste"), ("table", "Une autre table"),
]


class ModuleErreur(ValueError):
    """Ce qui empêche d'utiliser un module, en français."""


@dataclass
class Reglage:
    nom: str
    titre: str
    genre: str
    defaut: object = None
    optionnel: bool = False
    choix: list = field(default_factory=list)
    aide: str = ""
    dans: str = ""  # réglage « table » dont viennent les champs


@dataclass
class Fiche:
    ident: str
    genre: str = SCRIPT
    titre: str = ""
    aide: str = ""
    auteur: str = ""
    version: str = ""
    fonction: str = ""
    nouvelle: bool = False
    memoire: bool = False  # la fonction attend une table entière (DataFrame)
    reglages: list[Reglage] = field(default_factory=list)
    champs: dict[str, str] = field(default_factory=dict)  # modèle : champs attendus, et leur type
    tables: list[str] = field(default_factory=list)  # modèle : autres tables attendues
    chemin: str = ""
    erreur: str = ""


# --- Lire la fiche, sans exécuter le module ------------------------------------


def analyser(texte: str) -> ast.Module:
    try:
        return ast.parse(texte)
    except SyntaxError as e:
        raise ModuleErreur(f"Python ne comprend pas la ligne {e.lineno} : {e.msg}") from None
    except (ValueError, RecursionError) as e:
        raise ModuleErreur(f"Ce fichier n'est pas du Python lisible : {e}") from None


def _affectation(corps: list[ast.stmt], nom: str) -> ast.Assign | None:
    return next((n for n in corps if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id == nom), None)


def _declaration(corps: list[ast.stmt]) -> dict | None:
    n = _affectation(corps, FICHE)
    if n is None:
        return None
    try:
        d = ast.literal_eval(n.value)
    except (ValueError, TypeError, SyntaxError, RecursionError):
        raise ModuleErreur(f"La fiche {FICHE} ne doit contenir que des textes, des nombres et des listes") from None
    if not isinstance(d, dict):
        raise ModuleErreur(f"La fiche {FICHE} doit être un dictionnaire")
    return d


def est_module(chemin: str) -> bool:
    """Vrai si un fichier .py porte une fiche : il s'ajoute au menu au lieu de s'ouvrir comme un travail."""
    try:
        with open(chemin, encoding="utf-8-sig") as f:
            return _affectation(ast.parse(f.read()).body, FICHE) is not None
    except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
        return False


def fonctions(corps: list[ast.stmt]) -> list[ast.FunctionDef]:
    """Fonctions qui peuvent recevoir une table."""
    return [n for n in corps if isinstance(n, ast.FunctionDef) and not n.name.startswith("_") and (n.args.posonlyargs or n.args.args)]


def _texte(d: dict, cle: str, defaut="") -> str:
    v = d.get(cle, defaut)
    return " ".join(str(v).split()) if isinstance(v, (str, int, float)) else defaut


def _joli(nom: str) -> str:
    return nom.replace("_", " ").strip().capitalize()


def deviner_genre(nom: str, annotation: str, defaut, connu: bool) -> str:
    """Genre d'un réglage d'après la signature de la fonction ; `connu` : il a une valeur par défaut."""
    if "Frame" in annotation:
        return "table"
    if isinstance(defaut, bool) or annotation == "bool":
        return "oui_non"
    if isinstance(defaut, (int, float)) or annotation in ("int", "float"):
        return "nombre"
    if isinstance(defaut, (list, tuple)):
        if defaut and all(isinstance(x, (int, float)) for x in defaut):
            return "nombres"
        return "champs" if nom.startswith(("champs", "colonnes", "cols")) else "textes"
    if annotation.startswith("list"):
        return "nombres" if "int" in annotation or "float" in annotation else "champs"
    if not connu or nom.startswith(("champ", "colonne", "col_")):
        return "champ"
    return "texte"


def parametres(f: ast.FunctionDef) -> list[tuple[str, str, object, bool]]:
    """(nom, annotation, valeur par défaut, a une valeur) de chaque réglage ; le premier paramètre, la table, est à part."""
    a = f.args
    noms = [*a.posonlyargs, *a.args]
    defauts = [None] * (len(noms) - len(a.defaults)) + list(a.defaults)
    sortie = []
    for p, d in [*list(zip(noms, defauts, strict=True))[1:], *zip(a.kwonlyargs, a.kw_defaults, strict=True)]:
        try:
            v = ast.literal_eval(d) if d is not None else None
        except (ValueError, TypeError, SyntaxError):
            raise ModuleErreur(f"La valeur par défaut de « {p.arg} » doit être un texte, un nombre ou une liste") from None
        sortie.append((p.arg, ast.unparse(p.annotation).replace("polars.", "pl.") if p.annotation else "", v, d is not None))
    return sortie


def _reglages(f: ast.FunctionDef, declares: dict) -> list[Reglage]:
    sortie = []
    connus = dict(GENRES_REGLAGES)
    for nom, annotation, defaut, connu in parametres(f):
        d = declares.get(nom, {})
        d = d if isinstance(d, dict) else {"titre": d}
        genre = _texte(d, "genre") or deviner_genre(nom, annotation, defaut, connu)
        if genre not in connus:
            raise ModuleErreur(f"Le réglage « {nom} » a un genre inconnu : {genre}. Genres possibles : {', '.join(connus)}")
        choix = d.get("choix", [])
        if genre == "choix" and not (isinstance(choix, list) and choix and all(isinstance(x, str) for x in choix)):
            raise ModuleErreur(f"Le réglage « {nom} » doit donner la liste de ses choix")
        vide = connu and defaut in (None, "", [], ())
        sortie.append(Reglage(nom, _texte(d, "titre") or _joli(nom), genre, defaut, bool(d.get("optionnel", vide)), list(choix), _texte(d, "aide"), _texte(d, "dans")))
    tables = {r.nom for r in sortie if r.genre == "table"}
    for r in sortie:
        if r.dans and r.dans not in tables:
            raise ModuleErreur(f"Le réglage « {r.nom} » prend ses champs dans « {r.dans} », qui n'est pas une table")
    return sortie


def lire_fiche(corps: list[ast.stmt], ident: str, doc: str = "", fonction: str = "") -> Fiche:
    """Fiche d'un module, complétée par ce que dit le code quand elle est incomplète."""
    d = _declaration(corps) or {}
    lignes = [x.strip() for x in (doc or "").strip().splitlines()]
    genre = _texte(d, "genre", SCRIPT).lower().replace("è", "e") or SCRIPT
    if genre not in GENRES:
        raise ModuleErreur(f"Genre de module inconnu : {genre}. Genres possibles : {', '.join(GENRES)}")
    f = Fiche(
        ident, genre, _texte(d, "titre") or (lignes[0].rstrip(".") if lignes and lignes[0] else _joli(ident)),
        _texte(d, "aide") or " ".join(x for x in lignes[1:] if x), _texte(d, "auteur"), _texte(d, "version"),
    )
    if genre == SCRIPT:
        possibles = fonctions(corps)
        voulue = fonction or _texte(d, "fonction")
        trouvee = next((n for n in possibles if n.name == voulue), None) if voulue else next(iter(possibles), None)
        if trouvee is None:
            raise ModuleErreur(f"La fonction « {voulue} » est introuvable" if voulue else "Ce fichier n'a pas de fonction qui reçoit une table : transformez-le d'abord en module")
        if trouvee.args.posonlyargs[1:]:
            raise ModuleErreur("Les réglages d'un module doivent pouvoir être donnés par leur nom : retirez « / » de la fonction")
        declares = d.get("reglages", {})
        f.fonction, f.reglages = trouvee.name, _reglages(trouvee, declares if isinstance(declares, dict) else {})
        f.nouvelle = _texte(d, "resultat").lower() == NOUVELLE
        premier = (trouvee.args.posonlyargs or trouvee.args.args)[0].annotation
        f.memoire = bool(d.get("memoire", premier is not None and "DataFrame" in ast.unparse(premier)))
    elif genre == MODELE:
        champs, tables = d.get("champs", {}), d.get("tables", [])
        f.champs = {str(k): str(v) for k, v in champs.items()} if isinstance(champs, dict) else {str(x): "" for x in champs}
        f.tables = [str(x) for x in tables] if isinstance(tables, list) else []
    elif not any(isinstance(n, ast.FunctionDef) and n.name == "vue" for n in corps):
        raise ModuleErreur(f"Un module complet doit avoir une fonction « vue » dans {PRINCIPAL}")
    return f


def lire_texte(texte: str, ident: str, fonction: str = "") -> Fiche:
    arbre = analyser(texte)
    return lire_fiche(arbre.body, ident, ast.get_docstring(arbre) or "", fonction)


# --- Écrire la fiche -----------------------------------------------------------


def _joliment(v, marge=0) -> str:
    dedans = " " * (marge + 4)
    if isinstance(v, str):
        return chaine(v)
    if isinstance(v, dict):
        court = "{" + ", ".join(f"{_joliment(k)}: {_joliment(x)}" for k, x in v.items()) + "}"
        if marge and len(court) < 110 and not any(isinstance(x, dict) for x in v.values()):
            return court
        return "{\n" + "".join(f"{dedans}{_joliment(k)}: {_joliment(x, marge + 4)},\n" for k, x in v.items()) + " " * marge + "}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(map(_joliment, v)) + "]"
    return repr(v)


def ecrire_fiche(d: dict) -> str:
    return f"{FICHE} = {_joliment({k: v for k, v in d.items() if v not in ('', None, [], {})})}\n"


def changer_fiche(texte: str, d: dict) -> str:
    """Pose ou remplace la fiche d'un fichier, sans toucher au reste."""
    texte = texte if texte.endswith("\n") or not texte else texte + "\n"
    arbre, lignes = analyser(texte), texte.splitlines(keepends=True)
    if n := _affectation(arbre.body, FICHE):
        return "".join(lignes[: n.lineno - 1]) + ecrire_fiche(d) + "".join(lignes[n.end_lineno :])
    place = 0
    for n in arbre.body:
        if not (isinstance(n, (ast.Import, ast.ImportFrom)) or n is arbre.body[0] and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)):
            break
        place = n.end_lineno
    avant, apres = "".join(lignes[:place]), "".join(lignes[place:]).lstrip("\n")
    return avant + ("\n" if avant else "") + ecrire_fiche(d) + ("\n\n" + apres if apres else "")


def declaration(texte: str) -> dict:
    return _declaration(analyser(texte).body) or {}


# --- Recopier un script dans le travail ------------------------------------------


def lignes_de_texte(source: str) -> set[int]:
    """Lignes, à partir de 1, qui commencent au milieu d'un texte entre guillemets : les décaler changerait ce texte."""
    dedans, ouverts = set(), []
    for j in tokenize.generate_tokens(io.StringIO(source).readline):
        nom = tokenize.tok_name[j.type]
        if nom == "STRING":
            dedans.update(range(j.start[0] + 1, j.end[0] + 1))
        elif nom.endswith("STRING_START"):
            ouverts.append(j.start[0])
        elif nom.endswith("STRING_END") and ouverts:
            dedans.update(range(ouverts.pop() + 1, j.end[0] + 1))
    return dedans


def decaler(source: str, marge: str = "    ") -> str:
    fixes = lignes_de_texte(source)
    return "".join(x if i in fixes or not x.strip() else marge + x for i, x in enumerate(source.splitlines(keepends=True), 1))


def _verifier_emballable(arbre: ast.Module):
    for n in ast.walk(arbre):
        if isinstance(n, ast.ImportFrom) and n.level:
            raise ModuleErreur("Un script partagé doit tenir dans un seul fichier : il ne peut pas lire un fichier voisin")
        if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
            raise ModuleErreur(f"Remplacez « from {n.module} import * » par les noms utiles")
        if isinstance(n, ast.Global):
            raise ModuleErreur(f"Retirez « global {', '.join(n.names)} » : une fonction de module rend son résultat avec return")
        if isinstance(n, (ast.AsyncFunctionDef, ast.Await)):
            raise ModuleErreur("Les fonctions « async » ne sont pas acceptées dans un script")


def _principal(n: ast.stmt) -> bool:
    """`if __name__ == "__main__":`"""
    return isinstance(n, ast.If) and any(isinstance(x, ast.Name) and x.id == "__name__" for x in ast.walk(n.test))


def emballer(texte: str, fiche: Fiche, nom: str) -> str:
    """Le fichier entier dans une seule fonction : ses noms ne rencontrent ni ceux du travail, ni ceux d'un autre module."""
    texte = texte.lstrip("\ufeff").replace("\r\n", "\n")
    texte = texte if texte.endswith("\n") else texte + "\n"
    arbre = analyser(texte)
    _verifier_emballable(arbre)
    lignes = texte.splitlines(keepends=True)
    for n in arbre.body:
        if _principal(n) or isinstance(n, ast.ImportFrom) and n.module == "__future__":
            lignes[n.lineno - 1 : n.end_lineno] = [""] * (n.end_lineno - n.lineno + 1)
    corps = re.sub(r"\n{3,}(?=\S)", "\n\n", "".join(lignes).strip("\n")) + "\n" if not lignes_de_texte(texte) else "".join(lignes).strip("\n") + "\n"
    entree = "_table.lazy().collect()" if fiche.memoire else "_table.lazy()"
    autres = "".join(
        f"    _reglages[{chaine(r.nom)}] = _reglages[{chaine(r.nom)}].lazy(){'.collect()' if fiche.memoire else ''}\n" for r in fiche.reglages if r.genre == "table" and not r.optionnel
    )
    code = f"def {nom}(_table, **_reglages):\n{decaler(corps)}\n{autres}    return {fiche.fonction}({entree}, **_reglages).lazy()\n"
    analyser(code)
    return code


def definitions(arbre: ast.Module) -> dict[str, Fiche]:
    """Fiches des modules recopiés dans un script de travail."""
    sortie = {}
    for n in arbre.body:
        if not (isinstance(n, ast.FunctionDef) and n.name.startswith(PREFIXE) and n.args.kwarg and n.args.kwarg.arg == "_reglages"):
            continue
        fin = n.body[-1]
        try:
            fonction = fin.value.func.value.func.id  # return fonction(_table…).lazy()
            sortie[n.name] = lire_fiche(n.body, n.name.removeprefix(PREFIXE), ast.get_docstring(n) or "", fonction)
        except (AttributeError, ModuleErreur):
            continue
    return sortie


# Textes des fonctions de modules, que `script.ajouter` recopie dans le travail quand une étape s'en sert.
A_RECOPIER: dict[str, str] = {}


def preparer(texte: str, fiche: Fiche, source: str) -> OperationModule:
    """Opération prête à servir dans ce script : reprend la fonction déjà recopiée si c'est la même, sinon prend un autre nom."""
    base = PREFIXE + re.sub(r"\W", "_", fiche.ident)
    try:
        ecrites = {n.name: ast.dump(n) for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}
    except SyntaxError:
        ecrites = {}
    nom, i = base, 2
    while True:
        code = emballer(texte, fiche, nom)
        if nom not in ecrites or ecrites[nom] == ast.dump(ast.parse(code).body[0]):
            break
        nom, i = f"{base}_{i}", i + 1
    A_RECOPIER[nom] = code
    return OperationModule(nom, fiche)


def nettoyer(source: str) -> str:
    """Retire les modules recopiés dont plus aucune étape ne se sert, même désactivée."""
    if f"def {PREFIXE}" not in source:
        return source
    try:
        arbre = ast.parse(source)
    except SyntaxError:
        return source
    for nom in definitions(arbre):
        n = next((n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == nom), None)
        if n is None or len(re.findall(rf"\b{nom}\(", source)) > 1:
            continue
        lignes = source.splitlines(keepends=True)
        fin = n.end_lineno
        while fin < len(lignes) and not lignes[fin].strip():
            fin += 1
        debut = n.lineno - 1
        while debut > 1 and not lignes[debut - 1].strip() and not lignes[debut - 2].strip():
            debut -= 1
        source = "".join(lignes[:debut] + lignes[fin:])
    return source


# --- Une étape de module ----------------------------------------------------------


def _nombre(texte: str, titre: str):
    t = re.sub(r"[\s%]", "", texte).replace(",", ".")
    exiger(re.fullmatch(r"[-+]?\d+(\.\d+)?|[-+]?\.\d+", t), f"{titre} : « {texte.strip()} » n'est pas un nombre")
    return float(t) if "." in t else int(t)


def _dire_nombre(v) -> str:
    return (repr(v) if isinstance(v, int) else format(v, "f").rstrip("0").rstrip(".") if abs(v) >= 1e-6 or v == 0 else repr(v)).replace(".", ",")


def en_texte(genre: str, v):
    """Valeur d'un réglage telle qu'on la saisit."""
    if genre == "nombre":
        return "" if v is None else _dire_nombre(v)
    if genre == "nombres":
        return " ; ".join(map(_dire_nombre, v or []))
    if genre == "textes":
        return " ; ".join(map(str, v or []))
    return v


def en_valeur(r: Reglage, v):
    """Valeur saisie telle que la fonction la reçoit."""
    vide = v in (None, "", []) or isinstance(v, str) and not v.strip()
    if r.genre == "oui_non":
        return bool(v)
    if vide:
        exiger(r.optionnel, f"{r.titre} : ce réglage est à remplir")
        return r.defaut if r.defaut in (None, "", []) else None
    if r.genre == "nombre":
        return _nombre(v, r.titre)
    if r.genre == "nombres":
        return [_nombre(x, r.titre) for x in v.split(";") if x.strip()]
    if r.genre == "textes":
        return [x.strip() for x in v.split(";") if x.strip()]
    return v


class OperationModule(Operation):
    """Un script du menu « Modules », réglé dans la même fenêtre que les autres actions."""

    icone = "application-x-addon-symbolic"

    def __init__(self, nom: str, fiche: Fiche):
        self.nom, self.fiche = nom, fiche
        self.id, self.titre, self.nouvelle_table = f"module:{nom}", fiche.titre, fiche.nouvelle
        genres = {"champ": "colonne", "champs": "colonnes", "table": "table", "oui_non": "bool", "choix": "choix"}
        self.champs = []
        for r in fiche.reglages:
            titre = r.titre + (" (séparés par ;)" if r.genre in ("nombres", "textes") else "")
            defaut = en_texte(r.genre, r.defaut) if r.genre not in ("champ", "champs") else None
            self.champs.append(Champ(r.nom, titre, genres.get(r.genre, "texte"), defaut, [(x, x) for x in r.choix], aide=r.aide, optionnel=r.optionnel, source=r.dans))

    def proposer(self, champ: Champ, colonnes: list):
        """Champ proposé d'office : celui dont le nom est attendu, ou lui ressemble."""
        r = next(r for r in self.fiche.reglages if r.nom == champ.nom)
        noms = [c for c, _ in colonnes]
        voulus = r.defaut if isinstance(r.defaut, (list, tuple)) else [r.defaut] if r.defaut else []
        if r.genre == "champs":
            return [c for c in voulus if c in noms]
        if voulus and voulus[0] in noms:
            return voulus[0]
        trouve = ressemblant([*voulus, r.nom, r.titre], noms)
        return trouve or ("" if r.optionnel else None)

    def valeurs(self, p: dict) -> dict:
        return {r.nom: en_valeur(r, p.get(r.nom)) for r in self.fiche.reglages}

    def appel(self, table, p):
        tables = {r.nom for r in self.fiche.reglages if r.genre == "table"}
        morceaux = [table]
        for nom, v in self.valeurs(p).items():
            morceaux.append(f"{nom}={v if nom in tables and v else _joliment(v)}")
        return f"{self.nom}({', '.join(morceaux)})"

    def resume(self, p):
        dits = []
        for r in self.fiche.reglages:
            v = p.get(r.nom)
            if r.genre in ("champ", "champs", "table") and v:
                dits.append(", ".join(v) if isinstance(v, list) else v)
        return " · ".join(dits) or self.fiche.aide

    def nom_propose(self, table, p):
        return f"{table}_{identifiant(self.fiche.ident)}" if self.nouvelle_table else table


def operation_de(source: str, ident: str) -> OperationModule:
    """Opération d'une étape déjà dans le script, même si son module n'est pas installé ici."""
    nom = ident.removeprefix("module:")
    return OperationModule(nom, definitions(ast.parse(source))[nom])


def _mots(nom: str) -> str:
    return " ".join(x for x in re.split(r"[\W_]+", identifiant(str(nom))) if x not in ("champ", "colonne", "de", "du", "la", "le", "t"))


def ressemblant(voulus: list[str], noms: list[str]) -> str | None:
    """Le nom le plus proche d'un de ceux attendus, s'il l'est assez."""
    notes = []
    for rang, voulu in enumerate(voulus):
        a = _mots(voulu)
        for n in noms:
            b = _mots(n)
            if a and b:
                contenu = set(a.split()) <= set(b.split()) or set(b.split()) <= set(a.split())
                notes.append((max(SequenceMatcher(None, a, b).ratio(), 0.8 if contenu else 0) - rang * 0.02, n))
    note, nom = max(notes, key=lambda x: x[0], default=(0, None))
    return nom if note >= 0.7 else None


def reconnaitre(noeud: ast.stmt, defs: dict[str, Fiche]):
    """(opération, table lue, table écrite, paramètres) pour une étape `table = mod_…(table, réglage=…)`, ou None."""
    if not (isinstance(noeud, ast.Assign) and len(noeud.targets) == 1 and isinstance(noeud.targets[0], ast.Name) and isinstance(noeud.value, ast.Call)):
        return None
    appel = noeud.value
    if not (isinstance(appel.func, ast.Name) and appel.func.id in defs and len(appel.args) == 1 and isinstance(appel.args[0], ast.Name)):
        return None
    op, p = OperationModule(appel.func.id, defs[appel.func.id]), {}
    genres = {r.nom: r.genre for r in op.fiche.reglages}
    try:
        for k in appel.keywords:
            p[k.arg] = k.value.id if isinstance(k.value, ast.Name) else en_texte(genres[k.arg], ast.literal_eval(k.value))
        table, cible = appel.args[0].id, noeud.targets[0].id
        if ast.dump(ast.parse(op.ecrire(table, p, cible)).body[0]) == ast.dump(noeud):
            return op, table, cible, p
    except (KeyError, ValueError, TypeError, AttributeError, SyntaxError):
        pass
    return None


# --- Ce que le code peut faire -----------------------------------------------------

_SIGNES = [
    ("programmes", "Peut lancer d'autres programmes", {"subprocess", "ctypes", "multiprocessing", "pty", "winreg", "signal"}),
    ("internet", "Peut communiquer sur internet", {"socket", "urllib", "http", "requests", "httpx", "aiohttp", "ftplib", "smtplib", "ssl", "webbrowser", "websockets", "paramiko"}),
    ("fichiers", "Peut lire, écrire ou supprimer des fichiers", {"os", "shutil", "pathlib", "glob", "tempfile", "sqlite3", "zipfile", "io", "fileinput"}),
    ("cache", "Peut exécuter du code qui ne se voit pas ici", {"importlib", "pickle", "marshal", "base64", "codecs", "runpy", "builtins", "sys", "inspect", "gc", "zlib"}),
]
_APPELS = {"open": "fichiers", "eval": "cache", "exec": "cache", "compile": "cache", "__import__": "cache", "getattr": "cache", "globals": "cache", "vars": "cache"}
_ACCES = {"system": "programmes", "popen": "programmes", "launch_default_for_uri": "programmes", "Subprocess": "programmes", "SubprocessLauncher": "programmes"}


def signes(texte: str) -> list[tuple[str, int]]:
    """(ce que le code peut faire, première ligne) d'après ses imports et ses appels. Un code qui se cache peut y échapper."""
    try:
        arbre = ast.parse(texte)
    except (SyntaxError, ValueError, RecursionError):
        return [("Illisible : ce fichier n'est pas du Python correct", 1)]
    phrases, vus = {cle: p for cle, p, _ in _SIGNES}, {}
    for n in ast.walk(arbre):
        cles = set()
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            noms = {(a.name if isinstance(n, ast.Import) else n.module or "").split(".")[0] for a in n.names}
            cles = {cle for cle, _, paquets in _SIGNES if noms & paquets}
        elif isinstance(n, ast.Name) and n.id in _APPELS:
            cles = {_APPELS[n.id]}
        elif isinstance(n, ast.Attribute):
            if n.attr in _ACCES:
                cles = {_ACCES[n.attr]}
            elif n.attr.startswith("__") and n.attr != "__init__":
                cles = {"cache"}
            elif n.attr.startswith(("read_", "scan_", "write_", "sink_")):
                cles = {"fichiers"}
        for cle in cles:
            vus[cle] = min(vus.get(cle, n.lineno), n.lineno)
    return [(phrases[cle], vus[cle]) for cle in phrases if cle in vus]


def manquants(texte: str) -> list[str]:
    """Paquets Python dont le module a besoin, et qui ne sont pas installés."""
    noms = set()
    for n in ast.walk(analyser(texte)):
        if isinstance(n, ast.Import):
            noms |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            noms.add(n.module.split(".")[0])
    absents = []
    for x in sorted(noms):
        try:
            if util.find_spec(x) is None:
                absents.append(x)
        except (ImportError, ValueError):
            absents.append(x)
    return absents


# --- Dossier des modules ---------------------------------------------------------------


def dossier() -> str:
    """Un fichier ou un dossier déposé ici apparaît dans le menu."""
    if WINDOWS:  # à côté des réglages, pour que la version portable garde tout dans son dossier
        base = os.path.join(os.path.dirname(config._chemin()), "modules")
    else:
        base = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "banquise", "modules")
    os.makedirs(base, exist_ok=True)
    return base


def fichiers(chemin: str) -> list[str]:
    """Fichiers d'un module, par chemins relatifs ; un lien est refusé, car il sortirait du module."""
    if os.path.isfile(chemin):
        return [os.path.basename(chemin)]
    sortie, total = [], 0
    for racine, dossiers, noms in os.walk(chemin):
        dossiers[:] = sorted(d for d in dossiers if d != "__pycache__" and not d.startswith("."))
        for nom in [*dossiers, *sorted(noms)]:
            c = os.path.join(racine, nom)
            if os.path.islink(c):
                raise ModuleErreur(f"Ce module contient un lien vers un autre dossier ({nom}) : il est refusé")
            if nom in noms and not nom.startswith("."):
                total += os.path.getsize(c)
                sortie.append(os.path.relpath(c, chemin).replace(os.sep, "/"))
        if len(sortie) > FICHIERS_MAX or total > TAILLE_MAX:
            raise ModuleErreur("Ce dossier est trop gros pour un module : 300 fichiers et 20 Mo au plus")
    return sortie


def _dans(chemin: str, relatif: str) -> str:
    return chemin if os.path.isfile(chemin) else os.path.join(chemin, relatif)


def lire_fichier(chemin: str) -> str:
    try:
        with open(chemin, encoding="utf-8-sig", newline=None) as f:
            return f.read()
    except UnicodeError:
        raise ModuleErreur(f"{os.path.basename(chemin)} n'est pas un texte en UTF-8") from None
    except OSError as e:
        raise ModuleErreur(f"Impossible de lire {os.path.basename(chemin)} : {e.strerror}") from None


def empreinte(chemin: str) -> str:
    """Change dès qu'un octet du module change : l'accord donné ne vaut que pour ce contenu."""
    h = hashlib.sha256()
    for r in fichiers(chemin):
        with open(_dans(chemin, r), "rb") as f:
            contenu = f.read()
        h.update(f"{r if os.path.isdir(chemin) else ''}|{len(contenu)}|".encode() + contenu)
    return h.hexdigest()


def principal(chemin: str) -> str:
    return os.path.join(chemin, PRINCIPAL) if os.path.isdir(chemin) else chemin


def ident_de(chemin: str) -> str:
    nom = os.path.basename(os.path.normpath(chemin))
    return identifiant(nom if os.path.isdir(chemin) else os.path.splitext(nom)[0])


def lire(chemin: str) -> Fiche:
    """Fiche d'un module sur le disque ; lève ModuleErreur s'il ne peut pas servir."""
    f = lire_texte(lire_fichier(principal(chemin)), ident_de(chemin))
    f.chemin = chemin
    if f.genre == COMPLET and not os.path.isdir(chemin):
        raise ModuleErreur(f"Un module complet est un dossier qui contient {PRINCIPAL}")
    if f.genre != COMPLET and os.path.isdir(chemin):
        raise ModuleErreur("Un script ou un modèle est un simple fichier .py, pas un dossier")
    return f


def _candidats(base: str) -> list[str]:
    noms = sorted(n for n in os.listdir(base) if not n.startswith((".", "_")))
    chemins = [os.path.join(base, n) for n in noms]
    return [c for c in chemins if not os.path.islink(c) and (os.path.isfile(c) and c.endswith(".py") or os.path.isfile(os.path.join(c, PRINCIPAL)))]


def installes(retires: bool = False) -> list[Fiche]:
    """Modules du dossier, rangés par titre ; ceux qui ne peuvent pas servir portent une erreur. `retires` : ceux que l'on a retirés."""
    sortie, absents = [], config.lire("modules_retires")
    for c in _candidats(dossier()):
        if (os.path.basename(c) in absents) != retires:
            continue
        try:
            sortie.append(lire(c))
        except ModuleErreur as e:
            sortie.append(Fiche(ident_de(c), COMPLET if os.path.isdir(c) else SCRIPT, _joli(ident_de(c)), chemin=c, erreur=str(e)))
    return sorted(sortie, key=lambda f: f.titre.lower())


def autorise(f: Fiche) -> bool:
    if f.erreur:
        return False
    try:
        return config.lire("modules_autorises").get(os.path.basename(f.chemin)) == empreinte(f.chemin)
    except (ModuleErreur, OSError):
        return False


def autoriser(chemin: str):
    config.ecrire("modules_autorises", config.lire("modules_autorises") | {os.path.basename(chemin): empreinte(chemin)})
    remettre(chemin)


def retirer(chemin: str):
    """Le module quitte l'application. Son fichier reste à sa place, intact."""
    nom = os.path.basename(chemin)
    config.ecrire("modules_retires", [n for n in config.lire("modules_retires") if n != nom] + [nom])


def remettre(chemin: str):
    nom, absents = os.path.basename(chemin), config.lire("modules_retires")
    if nom in absents:
        config.ecrire("modules_retires", [n for n in absents if n != nom])


def chercher(chemin: str) -> list[str]:
    """Modules contenus dans ce que l'on reçoit : un fichier, un dossier de module, ou un dossier qui en contient plusieurs."""
    if os.path.isfile(chemin) or os.path.isfile(os.path.join(chemin, PRINCIPAL)):
        return [chemin]
    trouves = _candidats(chemin) if os.path.isdir(chemin) else []
    if not trouves and os.path.isdir(chemin):  # une archive contient souvent un seul dossier
        for d in sorted(os.listdir(chemin)):
            c = os.path.join(chemin, d)
            if os.path.isdir(c) and not os.path.islink(c) and not d.startswith((".", "__")):
                trouves += _candidats(c)
    return trouves


def decompresser(archive: str) -> str:
    """Contenu d'un .zip reçu, dans un dossier provisoire. Rien ne peut s'écrire ailleurs."""
    provisoire = tempfile.mkdtemp(prefix="banquise-module-")
    try:
        with zipfile.ZipFile(archive) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if len(infos) > FICHIERS_MAX or sum(i.file_size for i in infos) > TAILLE_MAX:
                raise ModuleErreur("Cette archive est trop grosse pour un module : 300 fichiers et 20 Mo au plus")
            for i in infos:
                morceaux = i.filename.replace("\\", "/").split("/")
                if any(m in ("", "..") or ":" in m or "\0" in m for m in morceaux) or stat.S_ISLNK(i.external_attr >> 16):
                    raise ModuleErreur("Cette archive contient un chemin anormal : elle est refusée")
                cible = os.path.join(provisoire, *morceaux)
                os.makedirs(os.path.dirname(cible), exist_ok=True)
                with z.open(i) as e, open(cible, "wb") as s:
                    contenu = e.read(TAILLE_MAX + 1)
                    if len(contenu) > i.file_size:
                        raise ModuleErreur("Cette archive est abîmée")
                    s.write(contenu)
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
        shutil.rmtree(provisoire, ignore_errors=True)
        raise ModuleErreur(f"Cette archive est illisible : {e}") from None
    except ModuleErreur:
        shutil.rmtree(provisoire, ignore_errors=True)
        raise
    return provisoire


def place(chemin: str) -> str:
    """Où un module reçu sera rangé."""
    return os.path.join(dossier(), ident_de(chemin) + ("" if os.path.isdir(chemin) else ".py"))


def installer(chemin: str, attendue: str) -> str:
    """Copie un module dans le dossier et l'autorise, si son contenu est toujours celui qui a été montré."""
    cible = place(chemin)
    os.makedirs(dossier(), exist_ok=True)
    provisoire = tempfile.mkdtemp(prefix=".ajout-", dir=dossier())
    try:
        copie = os.path.join(provisoire, os.path.basename(cible))
        for r in fichiers(chemin):
            c = copie if os.path.isfile(chemin) else os.path.join(copie, *r.split("/"))
            os.makedirs(os.path.dirname(c), exist_ok=True)
            shutil.copyfile(_dans(chemin, r), c)
        if empreinte(copie) != attendue:
            raise ModuleErreur("Ce module a changé pendant que vous le lisiez : ajoutez-le de nouveau")
        _remplacer(copie, cible, provisoire)
    except OSError as e:
        raise ModuleErreur(f"Impossible d'ajouter ce module : {e.strerror or e}") from None
    finally:
        shutil.rmtree(provisoire, ignore_errors=True)
    autoriser(cible)
    return cible


def _remplacer(neuf: str, cible: str, provisoire: str):
    if os.path.exists(cible):
        os.rename(cible, os.path.join(provisoire, "ancien"))
    os.rename(neuf, cible)


def enregistrer(texte: str, ident: str) -> str:
    """Écrit un script ou un modèle fait dans l'application : son auteur vient de le voir, il est donc autorisé."""
    lire_texte(texte, ident)
    cible = os.path.join(dossier(), ident + ".py")
    with open(cible + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(texte)
    os.replace(cible + ".tmp", cible)
    autoriser(cible)
    return cible


def partager(f: Fiche, cible: str):
    """Un fichier à envoyer : le .py lui-même, ou un .zip pour un module complet."""
    provisoire = cible + ".tmp"
    if os.path.isfile(f.chemin):
        shutil.copyfile(f.chemin, provisoire)
    else:
        nom = os.path.basename(f.chemin)
        with zipfile.ZipFile(provisoire, "w", zipfile.ZIP_DEFLATED) as z:
            for r in fichiers(f.chemin):
                z.write(os.path.join(f.chemin, r), f"{nom}/{r}")
    os.replace(provisoire, cible)
