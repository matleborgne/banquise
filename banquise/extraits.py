"""Le script vu depuis un onglet.

Le script entier reste la seule vérité : ses étapes gardent leur ordre, et une
table peut en lire une autre. Un onglet n'en montre que ses propres lignes, où
sa table s'appelle toujours `lf` : elles se copient donc d'un onglet à l'autre.
"""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import modules, script
from .operations import identifiant

GENERIQUE = "lf"
_REGLAGE = re.compile(r"^#: (\w+)(?:\[.+?\])? = ")


@dataclass
class Bloc:
    """Une étape, et les noms qu'elle lit et écrit."""

    etape: script.Etape
    lus: set[str]
    ecrits: set[str]


@dataclass
class Extrait:
    texte: str = ""
    places: list[int] = field(default_factory=list)  # ligne du script entier, à partir de 0, pour chaque ligne montrée


def blocs(source: str) -> list[Bloc]:
    lignes, sortie = source.splitlines(), []
    for e in script.etapes(source):
        texte = "\n".join(x if e.active else x.removeprefix(script.DESACTIVE) for x in lignes[e.debut - 1 : e.fin])
        try:
            lus, ecrits = script.noms(ast.parse(texte))
        except SyntaxError:
            lus, ecrits = set(), set()
        sortie.append(Bloc(e, lus, ecrits))
    return sortie


def tables_ecrites(etapes: list[script.Etape]) -> list[str]:
    """Tables que le script crée d'après sa seule lecture, même si le calcul échoue ou si l'étape est désactivée."""
    return list(dict.fromkeys(e.cible for e in etapes if e.genre in ("source", "operation") and e.cible))


def _proprietaires(liste: list[Bloc], tables) -> list[set[str] | None]:
    """Onglets où montrer chaque étape ; None : partout."""
    tables = set(tables)
    siens = []
    for b in liste:
        siens.append((b.ecrits & tables or b.lus & tables) if b.etape.genre != "preparation" or b.ecrits and (b.ecrits <= set(script.AIDES) or next(iter(b.ecrits)).startswith(modules.PREFIXE)) else None)
    # Une fonction ou une valeur utile à plusieurs tables se montre avec chacune.
    for _ in liste:
        change = False
        for i, b in enumerate(liste):
            aides = b.ecrits - tables
            if siens[i] is None or not aides or b.ecrits & tables:
                continue
            ajout = set().union(*(s for c, s in zip(liste, siens, strict=True) if s and c is not b and c.lus & aides)) - siens[i]
            if ajout:
                siens[i], change = siens[i] | ajout, True
        if not change:
            break
    return [s or None for s in siens]


def etapes_de(source: str, table: str | None, tables) -> list[tuple[int, bool]]:
    """(indice, étape de cet onglet) : les siennes, et celles des autres tables qui se servent de la sienne."""
    liste = blocs(source)
    sortie = []
    for i, (b, siens) in enumerate(zip(liste, _proprietaires(liste, tables), strict=True)):
        if b.etape.genre == "preparation":
            continue
        propre = table is None or siens is None or table in siens
        if propre or table in b.lus:
            sortie.append((i, propre))
    return sortie


def _montrees(source: str, table: str, tables) -> list[int]:
    lignes, liste = source.splitlines(), blocs(source)
    siens = _proprietaires(liste, tables)
    a_qui: list = [Ellipsis] * len(lignes)
    for b, s in zip(liste, siens, strict=True):
        for n in range(b.etape.debut - 1, b.etape.fin):
            a_qui[n] = s
    precedent = None
    for n, x in enumerate(lignes):
        if a_qui[n] is not Ellipsis:
            precedent = a_qui[n]
        elif x.startswith(script.FORMAT):
            m = _REGLAGE.match(x)
            a_qui[n] = {m[1]} if m else set()
        else:
            # Un commentaire collé au-dessus d'une étape va avec elle, le reste avec l'étape d'avant.
            k = n
            while k < len(lignes) and lignes[k].startswith("#") and a_qui[k] is Ellipsis and not lignes[k].startswith(script.FORMAT):
                k += 1
            a_qui[n] = a_qui[k] if n < k < len(lignes) and a_qui[k] is not Ellipsis else precedent
    return [n for n, s in enumerate(a_qui) if s is None or table in s]


def extraire(source: str, table: str | None, tables) -> Extrait:
    """Les lignes d'une table, sous son nom générique."""
    lignes = source.splitlines()
    places = list(range(len(lignes))) if table is None else _montrees(source, table, tables)
    texte = "".join(lignes[n] + "\n" for n in places)
    return Extrait(script.renommer_table(texte, table, GENERIQUE) if table else texte, places)


def nom_de_depart(source: str) -> str:
    """Nom de la table d'un script écrit avec `lf` : celui de son fichier."""
    for n in script.analyser_python(source).body:
        if (chemin := script.chemin_source(n)) and GENERIQUE in script.noms(n)[1]:
            return identifiant(os.path.splitext(os.path.basename(chemin))[0])
    return "table"


def sans_generique(source: str) -> str:
    """Un script qui a lui-même une table `lf` lui donne un vrai nom, pour ne pas la confondre avec celle de l'onglet."""
    if not any(GENERIQUE in b.ecrits for b in blocs(source)):
        return source
    return script.renommer_table(source, GENERIQUE, script.nom_libre(nom_de_depart(source), script.noms_pris(source)))


def _seule(ligne: str) -> bool:
    try:
        ast.parse(ligne)
        return True
    except SyntaxError:
        return False


def _code(ligne: str) -> bool:
    return bool(ligne.strip()) and (not ligne.startswith("#") or ligne.startswith(script.DESACTIVE))


def recoller(source: str, table: str | None, ancien: Extrait, texte: str) -> str:
    """Reporte dans le script entier ce qui a été changé dans un onglet.

    Les lignes inchangées gardent leur place, donc leur ordre avec celles des autres tables.
    Lève ScriptErreur si le texte n'est pas du Python correct.
    """
    script.etapes(texte)
    if table is None:
        return sans_generique(texte)
    complet = script.renommer_table(texte, GENERIQUE, table).splitlines()
    avant, apres = ancien.texte.splitlines(), texte.splitlines()
    lignes, places = source.splitlines(), ancien.places
    change: dict[int, str | None] = {}
    ajouts: dict[int, list[str]] = {}

    def ajouter(position, bloc):
        ajouts.setdefault(position, []).extend(bloc)

    def coller_apres(place, bloc):
        """Des commentaires restent avec la ligne d'avant : une ligne vide les sépare de l'étape d'une autre table."""
        suivante = place + 1
        if suivante < len(lignes) and suivante not in places and lignes[suivante].strip() and bloc[-1].strip() and not bloc[-1].startswith(script.FORMAT):
            bloc = [*bloc, ""]
        ajouter(suivante, bloc)

    for quoi, i1, i2, j1, j2 in SequenceMatcher(None, avant, apres, autojunk=False).get_opcodes():
        if quoi == "equal":
            continue
        bloc = complet[j1:j2]
        if quoi == "insert":
            if not places:
                ajouter(len(lignes), bloc)
            elif i1 == len(avant):
                # Tout ce qui précède la première étape reste avec la ligne d'avant, le code va à la fin.
                n = next((k for k, x in enumerate(bloc) if _code(x)), len(bloc))
                while n < len(bloc) and n and bloc[n - 1].startswith("#"):
                    n -= 1
                if n:
                    coller_apres(places[-1], bloc[:n])
                if bloc[n:]:
                    ajouter(len(lignes), bloc[n:])
            elif bloc[-1].startswith("#") and _code(avant[i1]):
                ajouter(places[i1], bloc)  # collé au-dessus d'une étape
            elif i1 and not any(map(_code, bloc)):
                coller_apres(places[i1 - 1], bloc)
            else:
                ajouter(places[i1], bloc)
            continue
        for n in places[i1:i2]:
            change[n] = None
        if bloc and i1 and any(_code(x) or x.startswith(script.FORMAT) for x in avant[i1:i2]) and not any(_code(x) or x.startswith(script.FORMAT) for x in bloc):
            coller_apres(places[i1 - 1], bloc)
        elif i2 - i1 == j2 - j1 and all(map(_seule, bloc)):
            change |= dict(zip(places[i1:i2], bloc, strict=True))
        else:
            ajouter(places[i1], bloc)
    sortie = []
    for n in range(len(lignes) + 1):
        sortie += ajouts.get(n, [])
        if n < len(lignes) and (x := change.get(n, lignes[n])) is not None:
            sortie.append(x)
    return ordonner("".join(x + "\n" for x in sortie))


def ordonner(source: str) -> str:
    """Repousse une étape qui lit une table ouverte plus bas, avec celles qui dépendent d'elle.

    C'est ce qui permet de coller une jointure dans un onglet ouvert avant la table qu'elle utilise.
    """
    for _ in range(50):
        liste = [b for b in blocs(source) if b.etape.active]
        connus: set[str] = set()
        trouve = None
        for i, b in enumerate(liste):
            # La première étape qui écrit ce nom doit le créer, pas le relire.
            manque = next((n for n in sorted(b.lus - connus) if (c := next((c for c in liste[i + 1 :] if n in c.ecrits), None)) and n not in c.lus), None)
            if manque and manque not in b.ecrits:
                trouve = i, manque
                break
            connus |= b.ecrits
        if not trouve:
            return source
        i, manque = trouve
        fin = max(k for k, b in enumerate(liste) if manque in b.ecrits)
        suite, touches = [liste[i]], set(liste[i].ecrits)
        for b in liste[i + 1 : fin + 1]:
            if (b.lus | b.ecrits) & touches:
                if manque in b.ecrits:
                    return source  # les deux tables dépendent l'une de l'autre : le calcul dira l'erreur
                suite.append(b)
                touches |= b.ecrits
        lignes = script._avec_fin(source).splitlines(keepends=True)
        prises = [range(script._avec_commentaires(lignes, b.etape.debut) - 1, b.etape.fin) for b in suite]
        retirees = {n for r in prises for n in r}
        deplacees = [lignes[n] for r in prises for n in r]
        repere = liste[fin].etape.fin
        source = "".join([x for n, x in enumerate(lignes[:repere]) if n not in retirees] + deplacees + lignes[repere:])
    return source


# --- Coller le travail d'une autre table ---------------------------------------


def _departs(liste: list[Bloc]) -> list[Bloc]:
    """Étapes qui créent la table de l'onglet sans la lire : ouvrir un fichier, partir d'une autre table."""
    return [b for b in liste if b.etape.active and GENERIQUE in b.ecrits and GENERIQUE not in b.lus]


def coller(texte: str, debut: int, fin: int, colle: str) -> tuple[str, str] | None:
    """Texte à mettre à la place de `texte[debut:fin]`, et étape de départ laissée de côté.

    Coller tout le script d'une table dans une autre y refait le même travail : chaque table garde
    son propre fichier. Rend None quand il n'y a rien à adapter.
    """
    try:
        siens, colles = blocs(texte), blocs(colle)
    except script.ScriptErreur:
        return None
    ouvertures = _departs(colles)
    if not ouvertures or not _departs(siens):
        return None
    # Un module recopié vient avec les étapes collées, sauf si l'onglet l'a déjà.
    connus = set().union(*(b.ecrits for b in siens))
    inutiles = [b for b in colles if b.etape.genre == "preparation" and not (b.etape.fin > b.etape.debut and any(n.startswith(modules.PREFIXE) for n in b.ecrits - connus))]
    retirees = {n for b in (*ouvertures, *inutiles) for n in range(b.etape.debut - 1, b.etape.fin)}
    reste = "".join(x for n, x in enumerate(script._avec_fin(colle).splitlines(keepends=True)) if n not in retirees)
    # Le début de l'onglet, s'il était dans la sélection, est gardé.
    lignes = texte.splitlines(keepends=True)
    position, garde = 0, ""
    tete = {n for b in (*_departs(siens), *(b for b in siens if b.etape.genre == "preparation")) for n in range(b.etape.debut - 1, b.etape.fin)}
    for n, x in enumerate(lignes):
        if n in tete and position < fin and position + len(x.rstrip("\n")) > debut:
            garde += x
        position += len(x)
    if garde and debut and texte[debut - 1] != "\n":
        return None  # la sélection coupe une ligne : coller tel quel
    if not garde and debut and texte[debut - 1] != "\n":
        garde = "\n"
    # Les réglages d'affichage restent en tête, sous l'import.
    reglages = "".join(x + "\n" for x in reste.splitlines() if x.startswith(script.FORMAT))
    if script.ENTETE in garde and reglages:
        garde = garde.replace(script.ENTETE, script.ENTETE + reglages, 1)
        reste = "\n".join(x for x in reste.splitlines() if not x.startswith(script.FORMAT))
    return garde + reste.strip("\n") + "\n", ouvertures[0].etape.detail


def rafraichir(source: str, table: str) -> str:
    """Place une table calculée, et ce qui en dépend, après les dernières étapes de sa table de départ.

    Rend le script inchangé si elle les voit déjà toutes, ou si sa table de départ dépend d'elle.
    Les filtres du détail, posés en remontant d'un total à ses lignes, restent après elle.
    """
    liste = blocs(source)
    i = next((n for n in range(len(liste) - 1, -1, -1) if (e := liste[n].etape).active and e.cible == table and e.genre == "operation" and e.table != table), None)
    if i is None:
        return source
    depart, noms_, rangs = liste[i].etape.table, {table}, [i]
    for n in range(i + 1, len(liste)):
        if (liste[n].lus | liste[n].ecrits) & noms_:
            noms_ |= liste[n].ecrits
            rangs.append(n)
    suite = [n for n in range(i + 1, len(liste)) if n not in rangs and liste[n].etape.active]
    details = [n for n in suite if liste[n].etape.table == liste[n].etape.cible == depart and (liste[n].etape.params or {}).get("detail")]
    if depart in noms_ or not any(depart in liste[n].ecrits for n in suite if n not in details):
        return source
    if details and not any(n > details[0] and depart in liste[n].lus and depart not in liste[n].ecrits for n in suite):
        rangs += details  # une autre table calculée avec ce filtre l'aurait gardé à sa place
    lignes = source.splitlines(keepends=True)
    if lignes and not lignes[-1].endswith("\n"):
        lignes[-1] += "\n"
    places = [k for n in rangs for k in range(script._avec_commentaires(lignes, liste[n].etape.debut) - 1, liste[n].etape.fin)]
    return "".join([x for k, x in enumerate(lignes) if k not in set(places)] + [lignes[k] for k in places])
