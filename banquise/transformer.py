"""Faire d'un script Python ordinaire un module réglable, sans l'exécuter.

Un script qui ouvre un fichier, le travaille et enregistre le résultat devient une fonction : la lecture est
remplacée par la table ouverte, l'enregistrement est retiré, et ce qui change d'un fichier à l'autre (champs,
seuils, listes) devient un réglage.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field

from . import modules
from .modules import ModuleErreur, analyser
from .operations import identifiant

_LIRE = re.compile(r"(read|scan)_\w+$")
_ECRIRE = re.compile(r"(write|sink)_\w+$")
# Fonctions de Polars dont un argument texte est un nom de champ.
_CITENT = {"col", "group_by", "sort", "select", "drop", "over", "unique", "drop_nulls", "join", "partition_by", "sum", "mean", "min", "max", "explode", "unpivot", "pivot", "get_column", "sort_by", "n_unique", "count"}
_PAS_CHAMP = {"how", "keep", "suffix", "variable_name", "value_name", "maintain_order", "validate", "aggregate_function", "coalesce"}
FONCTION = "transformer"


@dataclass
class Proposition:
    """Ce qui peut devenir un réglage : une constante du script ou un champ cité."""

    nom: str
    titre: str
    genre: str
    valeur: object
    garder: bool = True
    origine: str = "constante"  # constante, citation


@dataclass
class Analyse:
    texte: str
    mode: str = "script"  # fonction : le fichier a déjà une fonction qui reçoit une table
    fonctions: list[str] = field(default_factory=list)
    resultats: list[str] = field(default_factory=list)
    resultat: str = ""
    nouvelle: bool = False
    propositions: list[Proposition] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    titre: str = ""
    aide: str = ""


# --- Petites retouches du texte ---------------------------------------------------


class _Retouches:
    """Remplacements d'après les places de l'arbre, comptées en octets."""

    def __init__(self, texte: str):
        self.lignes = texte.encode().splitlines(keepends=True)
        self.debuts = [0]
        for x in self.lignes:
            self.debuts.append(self.debuts[-1] + len(x))
        self.liste: list[tuple[int, int, bytes]] = []

    def remplacer(self, n: ast.AST, texte: str):
        self.liste.append((self.debuts[n.lineno - 1] + n.col_offset, self.debuts[n.end_lineno - 1] + n.end_col_offset, texte.encode()))

    def retirer(self, n: ast.stmt):
        """Les lignes entières d'une instruction, si elle y est seule."""
        self.liste.append((self.debuts[n.lineno - 1], self.debuts[n.end_lineno], b""))

    def texte(self) -> str:
        brut = b"".join(self.lignes)
        seules = [r for r in self.liste if not any(r is not s and s[0] <= r[0] and r[1] <= s[1] and s[:2] != r[:2] for s in self.liste)]
        for a, b, x in sorted(seules, key=lambda r: -r[0]):
            brut = brut[:a] + x + brut[b:]
        return brut.decode()

    def affecter(self, n: ast.stmt, source: ast.AST, nom: str):
        """`source.write_csv(…)` devient `nom = source`, sans perdre les autres retouches de la source."""
        debut, fin = (self.debuts[x.lineno - 1] + x.col_offset for x in (n, source)), self.debuts[source.end_lineno - 1] + source.end_col_offset
        a, b = debut
        entoure = source.end_lineno > source.lineno  # la parenthèse d'origine est retirée avec le reste
        self.liste.append((a, b, f"{nom} = {'(' if entoure else ''}".encode()))
        self.liste.append((fin, self.debuts[n.end_lineno - 1] + n.end_col_offset, b")" if entoure else b""))


def _segment(texte: str, n: ast.AST) -> str:
    return ast.get_source_segment(texte, n) or ast.unparse(n)


def _dedans(texte: str, corps: list[ast.stmt]) -> str:
    """Corps d'une fonction ou d'un `if`, ramené au niveau du script."""
    lignes = texte.splitlines(keepends=True)
    debut, fin, marge = corps[0].lineno, corps[-1].end_lineno, corps[0].col_offset
    if lignes[debut - 1][:marge].strip():
        raise ModuleErreur("Mettez chaque instruction sur sa propre ligne")
    fixes = modules.lignes_de_texte(texte)
    return "".join(x if i in fixes else x[marge:] if not x[:marge].strip() else x.lstrip() for i, x in enumerate(lignes[debut - 1 : fin], debut))


# --- Lire le script ----------------------------------------------------------------


def _lectures(n: ast.AST) -> list[ast.Call]:
    """Appels `pl.read_…` et `pl.scan_…`."""
    return [
        x for x in ast.walk(n)
        if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and _LIRE.match(x.func.attr) and isinstance(x.func.value, ast.Name) and x.func.value.id in ("pl", "polars")
    ]


def _racine(n: ast.AST) -> str:
    while isinstance(n, (ast.Call, ast.Attribute, ast.Subscript)):
        n = n.func if isinstance(n, ast.Call) else n.value
    return n.id if isinstance(n, ast.Name) else ""


def _parle_de(n: ast.AST, tables: list[str]) -> bool:
    return any(isinstance(x, ast.Name) and x.id in tables for x in ast.walk(n))


def deplier(texte: str) -> str:
    """Un script rangé dans `main()` ou sous `if __name__ == "__main__":` revient à plat."""
    for _ in range(3):
        arbre = analyser(texte)
        corps = [n for n in arbre.body if not isinstance(n, (ast.FunctionDef, ast.ClassDef))]
        si = next((n for n in corps if modules._principal(n)), None)
        if any(_lectures(n) for n in corps if n is not si):
            return texte
        if si is not None and not si.orelse:
            lignes = texte.splitlines(keepends=True)
            texte = "".join(lignes[: si.lineno - 1]) + _dedans(texte, si.body) + "".join(lignes[si.end_lineno :])
            continue
        appel = next((n for n in corps if isinstance(n, (ast.Expr, ast.Assign)) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) and not n.value.args and not n.value.keywords), None)
        f = appel and next((n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name == appel.value.func.id and not (n.args.args or n.args.kwonlyargs) and _lectures(n)), None)
        if not f:
            return texte
        contenu, retour = [n for n in f.body if not (n is f.body[0] and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))], ""
        if contenu and isinstance(contenu[-1], ast.Return):
            fin = contenu.pop()
            nom = appel.targets[0].id if isinstance(appel, ast.Assign) and isinstance(appel.targets[0], ast.Name) else "resultat"
            retour = f"{nom} = {_segment(texte, fin.value)}\n" if fin.value is not None else ""
        if not contenu or any(isinstance(n, ast.Return) for c in contenu for n in ast.walk(c)):
            return texte
        lignes, neuf = texte.splitlines(keepends=True), _dedans(texte, contenu)
        neuf = (neuf if neuf.endswith("\n") else neuf + "\n") + retour
        a, b = sorted([(f.lineno - 1, f.end_lineno, ""), (appel.lineno - 1, appel.end_lineno, neuf)])
        texte = "".join(lignes[: a[0]]) + a[2] + "".join(lignes[a[1] : b[0]]) + b[2] + "".join(lignes[b[1] :])
    return texte


def _litteral(n: ast.AST):
    try:
        v = ast.literal_eval(n)
    except (ValueError, TypeError, SyntaxError):
        return None
    if isinstance(v, (bool, int, float)) or isinstance(v, str) and v:
        return v
    if isinstance(v, (list, tuple)) and v and (all(isinstance(x, str) for x in v) or all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)):
        return list(v)
    return None


def _citations(corps: list[ast.stmt]) -> dict[str, list[ast.Constant]]:
    """Champs cités par le script, avec la place de chaque texte ; sans ceux que le script crée lui-même avant de les lire."""
    cites, crees, dans_f = {}, {}, set()
    for c in corps:
        for n in ast.walk(c):
            if isinstance(n, ast.JoinedStr):
                dans_f |= {id(x) for x in ast.walk(n)}
    tous: dict[str, list[ast.Constant]] = {}
    for c in corps:
        for n in ast.walk(c):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in dans_f:
                tous.setdefault(n.value, []).append(n)
            textes = []
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
                if n.func.attr in _CITENT:
                    textes = [*n.args, *(k.value for k in n.keywords if k.arg not in _PAS_CHAMP)]
                elif n.func.attr == "alias" and n.args and isinstance(n.args[0], ast.Constant):
                    crees.setdefault(n.args[0].value, (n.end_lineno, n.end_col_offset))
                elif n.func.attr == "rename":
                    for d in n.args:
                        for v in d.values if isinstance(d, ast.Dict) else ():
                            if isinstance(v, ast.Constant):
                                crees.setdefault(v.value, (v.lineno, v.col_offset))
                if n.func.attr in ("with_columns", "agg", "select"):
                    for k in n.keywords:
                        crees.setdefault(k.arg, (k.lineno, k.col_offset))
            elif isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load):
                textes = [n.slice]
            for t in textes:
                for x in t.elts if isinstance(t, (ast.List, ast.Tuple)) else [t]:
                    if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value and id(x) not in dans_f:
                        cites.setdefault(x.value, []).append(x)
    sortie = {}
    for nom, places in cites.items():
        premiere = min((x.lineno, x.col_offset) for x in places)
        if nom not in crees or premiere < crees[nom]:
            sortie[nom] = tous[nom]
    return sortie


def _noms_ecrits(n: ast.stmt) -> list[str]:
    cibles = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else []
    return [x.id for c in cibles for x in ast.walk(c) if isinstance(x, ast.Name)]


def _verifier_paquets(texte: str):
    absents = modules.manquants(texte)
    if "pandas" in {n.split(".")[0] for x in ast.walk(analyser(texte)) for n in ([a.name for a in x.names] if isinstance(x, ast.Import) else [x.module or ""] if isinstance(x, ast.ImportFrom) else [])}:
        raise ModuleErreur("Ce script utilise pandas. Banquise travaille avec Polars : le script est à réécrire avec Polars avant d'en faire un module")
    if absents:
        raise ModuleErreur(f"Ce script a besoin de {', '.join(absents)}, qui n'est pas installé avec Banquise")


def analyser_script(texte: str) -> Analyse:
    """Ce que l'on peut faire de ce fichier. Lève ModuleErreur s'il ne peut pas devenir un module."""
    texte = texte.lstrip("\ufeff").replace("\r\n", "\n")
    texte = texte if texte.endswith("\n") else texte + "\n"
    arbre = analyser(texte)
    _verifier_paquets(texte)
    doc = (ast.get_docstring(arbre) or "").strip().splitlines()
    titre, aide = (doc[0].rstrip(".") if doc else ""), " ".join(x.strip() for x in doc[1:] if x.strip())
    d = modules._declaration(arbre.body)
    possibles = modules.fonctions(arbre.body)
    plat = deplier(texte)
    corps = [n for n in analyser(plat).body if not isinstance(n, (ast.FunctionDef, ast.ClassDef))]
    lit = any(_lectures(n) for n in corps)
    if d is not None or possibles and not lit:
        a = Analyse(texte, "fonction", [f.name for f in possibles], titre=titre, aide=aide)
        if d is None and not titre and possibles and (x := ast.get_docstring(possibles[0])):
            a.titre = x.strip().splitlines()[0].rstrip(".")
        choisir_fonction(a, (d or {}).get("fonction") or next(iter(a.fonctions), ""))
        return a
    if not lit:
        raise ModuleErreur("Ce script n'ouvre aucun fichier avec Polars et n'a pas de fonction qui reçoit une table : il n'y a pas de table à remplacer par la vôtre")
    return _analyser_plat(plat, titre, aide)


def choisir_fonction(a: Analyse, nom: str):
    """Réglages de la fonction retenue, tels que la fiche ou sa signature les donnent."""
    f = modules.lire_texte(a.texte, "module", nom)
    a.resultat, a.nouvelle = f.fonction, f.nouvelle
    a.titre, a.aide = f.titre if modules.declaration(a.texte) or not a.titre else a.titre, f.aide or a.aide
    a.propositions = [Proposition(r.nom, r.titre, r.genre, r.defaut, origine="parametre") for r in f.reglages]


def _analyser_plat(texte: str, titre: str, aide: str) -> Analyse:
    arbre = analyser(texte)
    a = Analyse(texte, titre=titre, aide=aide)
    corps = [n for n in arbre.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    chemins, tables = set(), []
    for n in corps:
        for lecture in _lectures(n):
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                raise ModuleErreur(f"La fonction « {n.name} » ouvre un fichier : faites-lui plutôt recevoir la table")
            chemins |= {x.id for v in (*lecture.args, *(k.value for k in lecture.keywords)) for x in ast.walk(v) if isinstance(x, ast.Name)}
            tables.append(next(iter(_noms_ecrits(n)), "table"))
        for x in ast.walk(n):
            if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and _ECRIRE.match(x.func.attr):
                chemins |= {y.id for v in x.args for y in ast.walk(v) if isinstance(y, ast.Name)}
    a.notes.append("L'ouverture du fichier est remplacée par la table choisie")
    if len(tables) > 1:
        a.notes.append(f"Les autres fichiers ouverts deviennent des tables à choisir : {', '.join(tables[1:])}")

    montres = [n for n in corps if _a_retirer(n)]
    if montres:
        a.notes.append("Les affichages et les enregistrements sont retirés : le résultat s'affiche dans l'application")
    constantes = {}
    for n in corps:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and (v := _litteral(n.value)) is not None:
            constantes[n.targets[0].id] = v
    changees = [x for n in corps for x in _noms_ecrits(n)]
    for nom in chemins:
        constantes.pop(nom, None)
    a.resultats = list(dict.fromkeys(x for n in corps for x in _noms_ecrits(n) if x not in constantes and x not in chemins))
    for n in reversed(montres):
        source = _montre(n)
        if source is not None and _parle_de(source, a.resultats):
            a.resultat = source.id if isinstance(source, ast.Name) else "resultat"
            break
    if not a.resultats:
        raise ModuleErreur("Ce script ne garde son résultat dans aucune variable : écrivez par exemple « resultat = … »")
    if a.resultat and a.resultat not in a.resultats:
        a.resultats.append(a.resultat)
    a.resultat = a.resultat or a.resultats[-1]
    a.nouvelle = any(isinstance(x, ast.Attribute) and x.attr in ("group_by", "pivot", "unpivot") for n in corps for x in ast.walk(n))

    comme_champ = {
        x.id for n in corps for c in ast.walk(n) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in _CITENT
        for v in (*c.args, *(k.value for k in c.keywords)) for x in ([v] if isinstance(v, ast.Name) else v.elts if isinstance(v, (ast.List, ast.Tuple)) else []) if isinstance(x, ast.Name)
    }
    pris = {x.id for x in ast.walk(arbre) if isinstance(x, ast.Name)} | {x.arg for x in ast.walk(arbre) if isinstance(x, ast.arg)}
    pris |= {x.name for x in ast.walk(arbre) if isinstance(x, (ast.FunctionDef, ast.ClassDef))} | {"table"}
    for nom, v in constantes.items():
        if changees.count(nom) > 1:
            continue  # recalculée ensuite : ce n'est pas un réglage
        genre = modules.deviner_genre(nom.lower(), "", v, True)
        if nom in comme_champ:
            genre = "champs" if isinstance(v, list) else "champ"
        a.propositions.append(Proposition(nom, modules._joli(nom), genre, v))
    utile = [n for n in corps if not isinstance(n, ast.Assign) or next(iter(_noms_ecrits(n)), "") not in constantes]
    for champ in _citations(utile):
        nom = identifiant(champ)
        while nom in pris:
            nom += "_champ"
        pris.add(nom)
        a.propositions.append(Proposition(nom, modules._joli(champ), "champ", champ, origine="citation"))
    return a


def _a_retirer(n: ast.stmt) -> bool:
    """Afficher, enregistrer ou régler l'affichage : l'application s'en charge."""
    if not isinstance(n, ast.Expr):
        return False
    v = n.value
    if isinstance(v, ast.Name):
        return True
    if not isinstance(v, ast.Call):
        return False
    if isinstance(v.func, ast.Name):
        return v.func.id in ("print", "display")
    return isinstance(v.func, ast.Attribute) and (bool(_ECRIRE.match(v.func.attr)) or v.func.attr in ("show", "glimpse") or _racine(v) == "pl" and ".Config." in ast.unparse(v) + ".")


def _montre(n: ast.stmt) -> ast.AST | None:
    """La table qu'une instruction retirée affichait ou enregistrait."""
    v = n.value
    if isinstance(v, ast.Name):
        return v
    if isinstance(v.func, ast.Name):
        return v.args[-1] if v.args and not isinstance(v.args[-1], ast.Constant) else None
    return v.func.value if _ECRIRE.match(v.func.attr) else None


# --- Écrire le module ------------------------------------------------------------------


def fiche(titre: str, aide: str, auteur: str, fonction: str, nouvelle: bool, reglages: dict, version="1.0") -> dict:
    return {
        "genre": modules.SCRIPT, "titre": titre, "aide": aide, "auteur": auteur, "version": version, "fonction": fonction,
        "resultat": modules.NOUVELLE if nouvelle else "même table", "reglages": reglages,
    }


def _declarer(p: Proposition) -> dict:
    return {"titre": p.titre.strip() or modules._joli(p.nom), "genre": p.genre}


def construire(a: Analyse, titre: str, aide: str = "", auteur: str = "", resultat: str = "", nouvelle: bool | None = None, fonction: str = "") -> str:
    """Texte du module, avec les propositions gardées comme réglages."""
    nouvelle = a.nouvelle if nouvelle is None else nouvelle
    if a.mode == "fonction":
        ancienne = modules.declaration(a.texte)
        nom, connus = fonction or a.resultat or a.fonctions[0], ancienne.get("reglages", {})
        reglages = {p.nom: (connus[p.nom] if isinstance(connus.get(p.nom), dict) else {}) | _declarer(p) for p in a.propositions}
        d = fiche(titre, aide, auteur or ancienne.get("auteur", ""), nom, nouvelle, reglages, ancienne.get("version", "1.0"))
        d |= {k: v for k, v in ancienne.items() if k not in d}
        return modules.changer_fiche(a.texte, d)

    arbre = analyser(a.texte)
    resultat = resultat or a.resultat
    gardees = [p for p in a.propositions if p.garder]
    constantes = {p.nom for p in gardees if p.origine == "constante"}
    citees = {p.valeur: p.nom for p in gardees if p.origine == "citation"}
    tete = [n for n in arbre.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    corps = [n for n in arbre.body if n not in tete and not (n is arbre.body[0] and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    r, tables, noms = _Retouches(a.texte), [], {x.id for x in ast.walk(arbre) if isinstance(x, ast.Name)}
    montres = [n for n in corps if _a_retirer(n)]
    derniere = next((n for n in reversed(montres) if (s := _montre(n)) is not None and _parle_de(s, a.resultats) and not isinstance(s, ast.Name)), None)
    autres = []
    for n in corps:
        ecrits = _noms_ecrits(n)
        if isinstance(n, ast.Assign) and len(ecrits) == 1 and ecrits[0] in constantes:
            r.retirer(n)
            continue
        if n in montres:
            source = _montre(n)
            if n is derniere and resultat == "resultat":
                r.affecter(n, source, "resultat")
            else:
                r.retirer(n)
            continue
        for lecture in _lectures(n):
            if not tables:
                nom = "table"
            else:
                nom, i = f"table_{next(iter(ecrits), 'lue')}", 2
                while nom in noms or nom in tables:
                    nom, i = f"{nom}_{i}", i + 1
                autres.append(nom)
            tables.append(nom)
            r.remplacer(lecture, f"{nom}.collect()" if lecture.func.attr.startswith("read") else nom)
    utile = [n for n in corps if n not in montres or n is derniere]
    for champ, places in _citations([n for n in utile if not (isinstance(n, ast.Assign) and next(iter(_noms_ecrits(n)), "") in constantes)]).items():
        if champ in citees:
            for x in places:
                r.remplacer(x, citees[champ])
    for n in tete:
        r.retirer(n)
    if arbre.body and arbre.body[0] not in corps and arbre.body[0] not in tete:
        r.retirer(arbre.body[0])
    texte = _sans_chemins(r.texte(), {n.targets[0].id for n in corps if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and _litteral(n.value) is not None}).strip("\n") + "\n"
    texte = re.sub(r"\n{3,}", "\n\n", texte) if not modules.lignes_de_texte(texte) else texte
    signature = ["table", *autres, *(f"{p.nom}={modules._joliment(p.valeur)}" for p in gardees)]
    reglages = {n: {"titre": modules._joli(n.removeprefix("table_")), "genre": "table"} for n in autres} | {p.nom: _declarer(p) for p in gardees}
    imports = "".join(_segment(a.texte, n) + "\n" for n in tete)
    doc = '"""' + titre.replace("\\", "").replace('"', "'") + '"""\n\n'
    code = doc + imports + "\n" + modules.ecrire_fiche(fiche(titre, aide, auteur, FONCTION, nouvelle, reglages)) + f"\n\ndef {FONCTION}({', '.join(signature)}):\n"
    code += modules.decaler(texte) + f"    return {resultat}\n"
    analyser(code)
    return code


def _sans_chemins(texte: str, constantes: set[str]) -> str:
    """Retire les constantes qui ne servent plus, comme le chemin du fichier que le script ouvrait."""
    arbre, r = analyser(texte), _Retouches(texte)
    lus = {x.id for x in ast.walk(arbre) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)}
    for n in arbre.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id in constantes - lus:
            r.retirer(n)
    return r.texte()


def resume(a: Analyse) -> str:
    return " · ".join(a.notes)


__all__ = ["Analyse", "Proposition", "analyser_script", "construire", "deplier", "resume"]
