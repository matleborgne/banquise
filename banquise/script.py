"""Le script Python est la seule description du travail.

Ce module le découpe en étapes sans l'exécuter, et modifie une étape sans
toucher au reste du texte.
"""

from __future__ import annotations

import ast
import io
import json
import os
import re
import tokenize
from dataclasses import dataclass, field

from . import modules, sources
from .operations import decomposer, reconnaitre
from .reperage import REPERER

ENTETE = "import polars as pl\n"
DESACTIVE = "#~ "

EN_UTF8 = '''def en_utf8(chemin, encodage):
    """Copie un fichier texte en UTF-8, le seul encodage que Polars lit au fil de l'eau."""
    copie = chemin + ".utf8"
    with open(chemin, encoding=encodage, newline="") as entree, open(copie, "w", encoding="utf-8", newline="") as sortie:
        while bloc := entree.read(1 << 24):
            sortie.write(bloc)
    return copie
'''
AIDES = {"en_utf8": EN_UTF8, "reperer": REPERER, **sources.AIDES}  # fonctions que l'application écrit dans le script quand il en a besoin


@dataclass
class Etape:
    genre: str  # preparation, source, operation, libre
    titre: str
    detail: str
    debut: int  # lignes, à partir de 1, bornes incluses
    fin: int
    active: bool = True
    cible: str = ""
    table: str = ""
    operation: str = ""
    params: dict = field(default_factory=dict)
    icone: str = "utilities-terminal-symbolic"


class ScriptErreur(ValueError):
    def __init__(self, message, ligne):
        super().__init__(message)
        self.ligne = ligne


def _commentaires(source: str) -> dict[int, str]:
    sortie = {}
    try:
        for j in tokenize.generate_tokens(io.StringIO(source).readline):
            if j.type == tokenize.COMMENT:
                sortie[j.start[0]] = j.string.lstrip("#").strip()
    except (tokenize.TokenError, SyntaxError, IndentationError):
        pass
    return sortie


def analyser_python(source: str) -> ast.Module:
    try:
        return ast.parse(source)
    except SyntaxError as e:
        raise ScriptErreur(f"Python ne comprend pas cette ligne : {e.msg}", e.lineno or 1) from None
    except ValueError as e:
        raise ScriptErreur(str(e), 1) from None


def _etape(noeud: ast.stmt, commentaire: str, texte: str, recopies=()) -> Etape:
    pos = (noeud.lineno, noeud.end_lineno)
    if isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and noeud.decorator_list:
        pos = (min(d.lineno for d in noeud.decorator_list), noeud.end_lineno)
    if isinstance(noeud, (ast.Import, ast.ImportFrom)) or (isinstance(noeud, ast.FunctionDef) and (noeud.name in AIDES or noeud.name in recopies)):
        return Etape("preparation", "Préparation", "", *pos)
    trouve = reconnaitre(noeud, commentaire) or recopies and modules.reconnaitre(noeud, recopies)
    if trouve:
        op, table, cible, p = trouve
        return Etape("operation", op.titre, op.resume(p), *pos, cible=cible, table=table, operation=op.id, params=p, icone=op.icone)
    ins = decomposer(noeud)
    chemin = chemin_source(noeud)
    if ins and chemin:
        return Etape("source", "Ouvrir", os.path.basename(chemin), *pos, cible=ins.cible, icone="document-open-symbolic")
    premiere = texte.splitlines()[noeud.lineno - 1].strip()
    return Etape("libre", "Code libre", premiere, *pos, cible=ins.cible if ins else "")


def chemin_source(noeud: ast.AST) -> str | None:
    """Chemin du fichier lu par `pl.scan_xxx("…")`, `pl.read_xxx("…")` ou `lire_xxx("…")`."""
    for n in ast.walk(noeud):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in sources.AIDES and n.args:
            if isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                return n.args[0].value
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "pl"
            and re.match(r"(scan|read)_(csv|excel|parquet|ipc|lines|json|ndjson|avro)$", n.func.attr)
            and n.args
        ):
            a = n.args[0]
            if isinstance(a, ast.Call) and isinstance(a.func, ast.Name) and a.func.id == "en_utf8" and a.args:
                a = a.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                return a.value
    return None


def etapes(source: str) -> list[Etape]:
    """Étapes du script, dans l'ordre. Lève ScriptErreur si la syntaxe est fausse."""
    arbre = analyser_python(source)
    commentaires = _commentaires(source)
    recopies = modules.definitions(arbre)
    sortie = [_etape(n, commentaires.get(n.end_lineno, ""), source, recopies) for n in arbre.body]
    lignes = source.splitlines()
    i = 0
    while i < len(lignes):
        if lignes[i].startswith(DESACTIVE):
            debut = i
            # Un bloc désactivé s'arrête à la fin de la première instruction complète.
            bloc = ""
            while i < len(lignes) and lignes[i].startswith(DESACTIVE):
                bloc += lignes[i][len(DESACTIVE):] + "\n"
                i += 1
                try:
                    corps = ast.parse(bloc).body
                except SyntaxError:
                    continue
                if corps:
                    break
            try:
                noeud = ast.parse(bloc).body[0]
                e = _etape(noeud, _commentaires(bloc).get(noeud.end_lineno, ""), bloc, recopies)
            except (SyntaxError, IndexError):
                e = Etape("libre", "Code libre", bloc.strip(), 1, 1)
            e.debut, e.fin, e.active = debut + 1, i, False
            sortie.append(e)
        else:
            i += 1
    return sorted(sortie, key=lambda e: e.debut)


# --- Modifications ---------------------------------------------------------


def _avec_fin(texte: str) -> str:
    return texte if not texte or texte.endswith("\n") else texte + "\n"


def ajouter(source: str, code: str, apres: int | None = None) -> str:
    """Ajoute une instruction à la fin, ou après la ligne indiquée."""
    source = _avec_fin(source)
    if not re.search(r"^import polars as pl\b", source, re.M):
        source = ENTETE + ("\n" if source else "") + source
        if apres is not None:
            apres += source.count("\n", 0, len(ENTETE) + 1)
    aidee = avec_aides(source, code)
    if aidee != source:
        source, apres = aidee, None
    if apres is None:
        return source + _avec_fin(code)
    lignes = source.splitlines(keepends=True)
    return "".join(lignes[:apres]) + _avec_fin(code) + "".join(lignes[apres:])


def avec_aides(source: str, code: str) -> str:
    """Le script, avec les fonctions d'aide dont ce code a besoin."""
    for nom, texte in (AIDES | modules.A_RECOPIER).items():
        if re.search(rf"\b{nom}[(,]", code) and f"def {nom}(" not in source:
            source = source.replace(ENTETE, ENTETE + "\n\n" + texte + "\n\n", 1)
    return source


def remplacer(source: str, etape: Etape, code: str) -> str:
    lignes = _avec_fin(source).splitlines(keepends=True)
    if not etape.active:
        code = _desactiver(code)
    return "".join(lignes[: etape.debut - 1]) + (_avec_fin(code) if code else "") + "".join(lignes[etape.fin:])


def supprimer(source: str, etape: Etape) -> str:
    return modules.nettoyer(remplacer(source, etape, ""))


def fermer(source: str, table: str) -> tuple[str, list[str]]:
    """Retire une table du script, avec ses étapes et ses réglages.

    Si d'autres étapes s'en servent, le script reste tel quel et leurs tables sont rendues.
    """
    propres, dependants = [], []
    lignes = _avec_fin(source).splitlines(keepends=True)
    for e in etapes(source):
        if e.genre == "preparation":
            continue
        texte = "".join(lignes[e.debut - 1 : e.fin])
        if not e.active:
            texte = re.sub(rf"(?m)^{re.escape(DESACTIVE)}", "", texte)
        try:
            noms = [n for n in ast.walk(ast.parse(texte)) if isinstance(n, ast.Name)]
        except SyntaxError:
            noms = []
        ecrits = {n.id for n in noms if isinstance(n.ctx, ast.Store)}
        if ecrits == {table} and e.cible == table:
            propres.append(e)
        elif table in ecrits | {n.id for n in noms}:
            dependants.append(e.cible or "du code libre")
    if dependants or not propres:
        return source, list(dict.fromkeys(dependants)) or ["du code libre"]
    retirees = {n for e in propres for n in range(e.debut - 1, e.fin)}
    garder = [x for i, x in enumerate(lignes) if i not in retirees]
    garder = [x for x in garder if not any((m := r.match(x)) and m[1] == table for r in (_LIGNE_FORMAT, _LIGNE_VUE))]
    source = modules.nettoyer("".join(garder))
    rangs = ordre(source)
    return (changer_ordre(source, [x for x in rangs if x != table]) if table in rangs else source), []


_LIGNE_ORDRE = re.compile(r"^#: onglets = (\[.*\])\s*$", re.M)


def ordre(source: str) -> list[str]:
    """Ordre des onglets choisi par l'utilisateur."""
    m = _LIGNE_ORDRE.search(source)
    try:
        return [x for x in json.loads(m[1]) if isinstance(x, str)] if m else []
    except ValueError:
        return []


def changer_ordre(source: str, noms: list[str]) -> str:
    lignes = [x for x in _avec_fin(source).splitlines(keepends=True) if not _LIGNE_ORDRE.match(x)]
    if noms:
        _inserer_reglages(lignes, [f"{FORMAT}onglets = {json.dumps(noms)}\n"])
    return "".join(lignes)


def noms_pris(source: str) -> set[str]:
    """Tous les noms utilisés par le script, y compris dans les étapes désactivées."""
    texte = "\n".join(x.removeprefix(DESACTIVE) for x in source.splitlines())
    try:
        arbre = ast.parse(texte)
    except SyntaxError:
        arbre = analyser_python(source)
    pris = {n.id for n in ast.walk(arbre) if isinstance(n, ast.Name)} | {n.arg for n in ast.walk(arbre) if isinstance(n, ast.arg)}
    return pris | {n.name for n in ast.walk(arbre) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}


_PORTEES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _locaux(noeud: ast.AST) -> set[str]:
    """Noms propres à une fonction ou à une boucle entre crochets : ce ne sont pas des tables du script."""
    prives = {n.arg for n in ast.walk(noeud) if isinstance(n, ast.arg)} | {n.id for n in ast.walk(noeud) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    prives |= {n.name for n in ast.walk(noeud) if n is not noeud and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    return prives | {(a.asname or a.name).split(".")[0] for n in ast.walk(noeud) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}


def noms(noeud: ast.AST) -> tuple[set[str], set[str]]:
    """(noms lus, noms écrits) au niveau du script."""
    lus, ecrits = set(), set()
    if isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        ecrits.add(noeud.name)
    elif isinstance(noeud, ast.alias):
        ecrits.add((noeud.asname or noeud.name).split(".")[0])
    elif isinstance(noeud, ast.Name):
        (lus if isinstance(noeud.ctx, ast.Load) else ecrits).add(noeud.id)
    elif isinstance(noeud, ast.AugAssign) and isinstance(noeud.target, ast.Name):
        lus.add(noeud.target.id)
    dedans = [noms(n) for n in ast.iter_child_nodes(noeud)]
    if isinstance(noeud, _PORTEES):
        prives = _locaux(noeud)
        return lus | (set().union(*(a for a, _ in dedans)) - prives), ecrits
    if isinstance(noeud, ast.ClassDef):
        return lus | set().union(*(a for a, _ in dedans)), ecrits
    return lus.union(*(a for a, _ in dedans)), ecrits.union(*(b for _, b in dedans))


def _places(noeud: ast.AST, ancien: str, nouveau: str) -> set[tuple[int, int]]:
    """Où la table `ancien` est écrite, sauf là où l'un des deux noms désigne autre chose."""
    if isinstance(noeud, _PORTEES) and _locaux(noeud) & {ancien, nouveau}:
        return set()
    ici = {(noeud.lineno, noeud.col_offset)} if isinstance(noeud, ast.Name) and noeud.id == ancien else set()
    return ici.union(*(_places(n, ancien, nouveau) for n in ast.iter_child_nodes(noeud)))


def renommer_table(source: str, ancien: str, nouveau: str) -> str:
    """Change le nom d'une table partout : étapes, étapes désactivées, réglages et commentaires."""
    lignes = _avec_fin(source).splitlines(keepends=True)
    for e in etapes(source):
        if e.genre == "preparation":
            continue
        prefixe = "" if e.active else DESACTIVE
        bloc = [x.removeprefix(prefixe).encode() for x in lignes[e.debut - 1 : e.fin]]
        # Les colonnes de l'arbre se comptent en octets.
        noms = _places(ast.parse(b"".join(bloc)), ancien, nouveau)
        for ligne, col in sorted(noms, reverse=True):
            x = bloc[ligne - 1]
            bloc[ligne - 1] = x[:col] + nouveau.encode() + x[col + len(ancien.encode()):]
        lignes[e.debut - 1 : e.fin] = [prefixe + x.decode() for x in bloc]
        if e.operation in ("correspondance", "reperer") and e.params["autre"] == ancien:
            lignes[e.fin - 1] = lignes[e.fin - 1].replace(f" = {ancien}[", f" = {nouveau}[")
    for i, x in enumerate(lignes):
        if x.startswith((f"{FORMAT}{ancien}[", f"{FORMAT}{ancien} = {{")):
            lignes[i] = FORMAT + nouveau + x[len(FORMAT) + len(ancien):]
    source = "".join(lignes)
    rangs = ordre(source)
    return changer_ordre(source, [nouveau if x == ancien else x for x in rangs]) if ancien in rangs else source


def _desactiver(code: str) -> str:
    return "".join(DESACTIVE + ligne for ligne in _avec_fin(code).splitlines(keepends=True))


def basculer(source: str, etape: Etape) -> str:
    """Active ou désactive une étape, en la mettant en commentaire."""
    lignes = _avec_fin(source).splitlines(keepends=True)
    bloc = lignes[etape.debut - 1 : etape.fin]
    if etape.active:
        nouveau = [DESACTIVE + x for x in bloc]
    else:
        nouveau = [x[len(DESACTIVE):] for x in bloc]
    return "".join(lignes[: etape.debut - 1] + nouveau + lignes[etape.fin:])


def nom_libre(nom: str, pris) -> str:
    if nom not in pris:
        return nom
    i = 2
    while f"{nom}_{i}" in pris:
        i += 1
    return f"{nom}_{i}"


def _avec_commentaires(lignes: list[str], debut: int) -> int:
    """Première ligne d'une étape, avec les commentaires collés au-dessus."""
    while debut > 1 and lignes[debut - 2].startswith("#") and not lignes[debut - 2].startswith((DESACTIVE, FORMAT)):
        debut -= 1
    return debut


def deplacer(source: str, etape: Etape, repere: Etape, apres: bool) -> str:
    """Place une étape juste avant ou juste après une autre."""
    lignes = _avec_fin(source).splitlines(keepends=True)
    if etape.debut <= repere.fin and repere.debut <= etape.fin:
        return source  # même étape, ou deux instructions sur une même ligne
    debut = _avec_commentaires(lignes, etape.debut)
    bloc = lignes[debut - 1 : etape.fin]
    position = repere.fin if apres else _avec_commentaires(lignes, repere.debut) - 1
    if position > debut - 1:
        position -= len(bloc)
    reste = lignes[: debut - 1] + lignes[etape.fin :]
    return "".join(reste[:position] + bloc + reste[position:])


# --- Formats d'affichage, en commentaires -----------------------------------

FORMAT = "#: "
_LIGNE_FORMAT = re.compile(r"^#: (\w+)\[(.+?)\] = (.+?)\s*$", re.M)


def formats(source: str) -> dict[tuple[str, str], str]:
    """{(table, colonne): format} d'après les lignes « #: ventes[montant] = # ##0,00 € »."""
    return {(m[1], m[2]): m[3] for m in _LIGNE_FORMAT.finditer(source)}


def _inserer_reglages(lignes: list[str], nouvelles: list[str]):
    """Les réglages d'affichage restent groupés en tête, sous l'import de Polars."""
    i = max((n + 1 for n, x in enumerate(lignes) if x.startswith(FORMAT)), default=None)
    if i is None:
        i = next((n + 1 for n, x in enumerate(lignes) if x.startswith("import polars as pl")), 0)
    lignes[i:i] = nouvelles


def changer_formats(source: str, table: str, colonnes: list[str], code: str) -> str:
    """Pose, remplace ou retire (code vide) le format de colonnes."""
    lignes = _avec_fin(source).splitlines(keepends=True)
    garder = []
    for ligne in lignes:
        m = _LIGNE_FORMAT.match(ligne)
        if not (m and m[1] == table and m[2] in colonnes):
            garder.append(ligne)
    if code:
        nouvelles = [f"{FORMAT}{table}[{c}] = {code}\n" for c in colonnes]
        _inserer_reglages(garder, nouvelles)
    return "".join(garder)


_LIGNE_VUE = re.compile(r"^#: (\w+) = (\{.*\})\s*$", re.M)


def vues(source: str) -> dict[str, dict]:
    """Réglages d'affichage de chaque table : colonnes masquées, colonnes et lignes figées."""
    sortie = {}
    for m in _LIGNE_VUE.finditer(source):
        try:
            v = json.loads(m[2])
            sortie[m[1]] = {"masquer": list(map(str, v.get("masquer", []))), "figer": list(map(str, v.get("figer", []))), "lignes": int(v.get("lignes", 0))}
            if v.get("ferme") is True:
                sortie[m[1]]["ferme"] = True  # onglet fermé, table toujours calculée
        except (ValueError, TypeError, AttributeError):
            continue  # ligne abîmée à la main : la table s'affiche normalement
    return sortie


def changer_vue(source: str, table: str, **reglages) -> str:
    """Change les réglages d'affichage d'une table, gardés dans une ligne « #: table = {…} »."""
    vue = vues(source).get(table, {}) | reglages
    lignes = _avec_fin(source).splitlines(keepends=True)
    garder = [x for x in lignes if not ((m := _LIGNE_VUE.match(x)) and m[1] == table)]
    vue = {k: v for k, v in vue.items() if v}
    if vue:
        _inserer_reglages(garder, [f"{FORMAT}{table} = {json.dumps(vue, ensure_ascii=False)}\n"])
    return "".join(garder)


STANDARD = "Standard"  # affichage automatique, malgré un format posé dans une autre table


def format_de(connus: dict, table: str, colonne: str) -> str:
    """Format de la colonne ; à défaut, celui de la même colonne dans une autre table."""
    code = connus.get((table, colonne)) or next((f for (_, c), f in reversed(connus.items()) if c == colonne and f != STANDARD), "")
    return "" if code == STANDARD else code


# --- Ce que les étapes disent de la table affichée ----------------------------


def colonnes_citees(formule: str) -> set[str]:
    """Colonnes entre crochets d'une formule, hors des textes entre guillemets."""
    return set(re.findall(r"\[([^\[\]]+)\]", re.sub(r'"[^"]*"', "", formule)))


def etat_colonnes(liste: list[Etape], table: str) -> tuple[dict[int, set[str]], dict[str, int]]:
    """Filtres et calculs encore visibles dans une table.

    Rend {étape de filtre: colonnes concernées} et {colonne calculée: étape}.
    """
    filtres, calculs = {}, {}
    for i, e in enumerate(liste):
        if not e.active or e.cible != table:
            continue
        if e.genre == "source" or (e.genre == "operation" and e.table != table):
            filtres, calculs = {}, {}
        if e.operation == "filtrer":
            filtres[i] = colonnes_citees(e.params["formule"])
        elif e.operation == "retirer_vides":
            filtres[i] = set(e.params["colonnes"])
        elif e.operation == "colonne":
            calculs[e.params["nom"]] = i
        elif e.operation == "renommer":
            noms = {x["colonne"]: x["nouveau"] for x in e.params["noms"]}
            filtres = {k: {noms.get(c, c) for c in v} for k, v in filtres.items()}
            calculs = {noms.get(c, c): k for c, k in calculs.items()}
        elif e.operation in ("regrouper", "vers_large", "vers_long", "croise"):
            filtres, calculs = {}, {}
        elif e.operation == "supprimer":
            for c in e.params["colonnes"]:
                calculs.pop(c, None)
    return filtres, calculs
