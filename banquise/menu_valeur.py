"""Actions proposées par un clic droit sur une valeur."""

from __future__ import annotations

import datetime as dt

from gi.repository import Gio, GLib

from . import formats
from .affichage import cellule, numerique
from .formule import FormuleErreur, crochets, valeur
from .operations import libelle_type

COLONNES_MAX = 12  # dans le sous-menu des totaux


def filtres(colonne: str, dtype: str, v) -> list[list[tuple[str, str, str]]]:
    """Filtres possibles à partir d'une valeur : (clé, libellé, formule), par sections.

    La clé « ouvrir » ouvre la fenêtre de filtre au lieu d'appliquer.
    """
    c, genre = crochets(colonne), libelle_type(dtype)
    if v is None:
        return [[("filtre", "Garder seulement les vides", f"ESTVIDE({c})"), ("filtre", "Retirer les vides", f"NON(ESTVIDE({c}))")]]
    if v != v or genre not in ("texte", "entier", "décimal", "vrai/faux", "date", "date et heure", "catégorie") or (isinstance(v, str) and len(v) > 2000):
        return []
    try:
        f = valeur(float(v) if dtype.startswith("Decimal") else v, dtype)
    except (FormuleErreur, ValueError):
        return []
    t = libelle(v, dtype)
    # Une comparaison avec un vide n'est jamais vraie : les vides sont gardés à part.
    sections = [[("filtre", f"Garder seulement {t}", f"{c} = {f}"), ("filtre", f"Retirer {t}", f"OU(ESTVIDE({c}); {c} <> {f})")]]
    if genre in ("entier", "décimal"):
        sections.append([
            ("filtre", f"Plus grand que {t}", f"{c} > {f}"), ("filtre", f"Au moins {t}", f"{c} >= {f}"),
            ("filtre", f"Plus petit que {t}", f"{c} < {f}"), ("filtre", f"Au plus {t}", f"{c} <= {f}"),
            ("ouvrir", "Entre deux valeurs…", f"ET({c} >= {f}; {c} <= {f})"),
        ])
    elif genre.startswith("date"):
        d = dt.date.fromisoformat(v[:10])
        jour = [("filtre", "Le même jour", _periode(c, d, d + dt.timedelta(1)))] if genre == "date et heure" else []
        suivant = dt.date(d.year + d.month // 12, d.month % 12 + 1, 1)
        sections.append([
            ("filtre", f"Après {t}", f"{c} > {f}"), ("filtre", f"À partir de {t}", f"{c} >= {f}"),
            ("filtre", f"Avant {t}", f"{c} < {f}"), ("filtre", f"Jusqu'à {t}", f"{c} <= {f}"),
            ("ouvrir", "Entre deux dates…", f"ET({c} >= {f}; {c} <= {f})"),
        ])
        sections.append([
            *jour, ("filtre", f"Le même mois ({formats.MOIS[d.month - 1]} {d.year})", _periode(c, d.replace(day=1), suivant)),
            ("filtre", f"La même année ({d.year})", _periode(c, dt.date(d.year, 1, 1), dt.date(d.year + 1, 1, 1))),
        ])
    elif genre == "texte":
        sections.append([("ouvrir", "Contient…", f"CONTIENT({c}; {f})"), ("ouvrir", "Commence par…", f"COMMENCE.PAR({c}; {f})")])
    return sections


def formule_choix(colonne: str, dtype: str, valeurs: list, exclure: bool, vides: bool | None) -> str:
    """Filtre d'une liste de cases : ne garder que `valeurs`, ou tout sauf elles. `vides` : garder les cases vides, ou None s'il n'y en a pas."""
    c = crochets(colonne)
    textes = [valeur(float(v) if dtype.startswith("Decimal") else v, dtype) for v in valeurs]
    if not textes:
        return f"NON(ESTVIDE({c}))" if exclure else f"ESTVIDE({c})"
    if len(textes) == 1:
        f = f"{c} {'<>' if exclure else '='} {textes[0]}"
    elif dtype.startswith("Decimal"):  # Polars ne cherche pas un décimal exact dans une liste
        if len(textes) > 200:
            raise FormuleErreur("Trop de valeurs pour cette colonne de décimaux exacts : choisissez-en 200 au plus")
        f = f"{'ET' if exclure else 'OU'}({'; '.join(f'{c} {'<>' if exclure else '='} {t}' for t in textes)})"
    else:
        f = f"DANS({c}; {'; '.join(textes)})"
        f = f"NON({f})" if exclure else f
    if vides is None or (vides and exclure and len(textes) == 1):  # « <> » garde déjà les vides
        return f
    if vides:
        return f"OU(ESTVIDE({c}); {f})"
    return f"ET(NON(ESTVIDE({c})); {f})" if exclure else f


def _periode(c, debut: dt.date, fin: dt.date) -> str:
    a, b = (f"DATE({x.year}; {x.month}; {x.day})" for x in (debut, fin))
    return f"ET({c} >= {a}; {c} < {b})"


def libelle(v, dtype: str) -> str:
    texte = "vide" if v is None else cellule(v, dtype)
    texte = texte if len(texte) <= 28 else texte[:27] + "…"
    return texte if v is None or numerique(dtype) or dtype.startswith("Date") else f"« {texte} »"


def _item(menu, texte, cle, argument):
    item = Gio.MenuItem.new(texte.replace("_", "__"), None)
    item.set_action_and_target_value("win.valeur", GLib.Variant("(ss)", (cle, argument)))
    menu.append_item(item)


def totaux(cles: list[str], colonnes: list) -> Gio.Menu:
    """Sous-menu « Totaliser par … » : chaque colonne de nombres, toutes, ou un choix libre."""
    nombres = [c for c, t in colonnes if numerique(t) and c not in cles]
    menu, s = Gio.Menu(), Gio.Menu()
    for c in nombres[:COLONNES_MAX]:
        _item(s, f"Somme de {c}", "somme", c)
    menu.append_section(None, s)
    s = Gio.Menu()
    if len(nombres) > 1:
        _item(s, "Toutes les colonnes de nombres", "sommes", "")
    _item(s, "Nombre de lignes", "nombre", "")
    _item(s, "Choisir les calculs…", "regrouper", "")
    menu.append_section(None, s)
    return menu


def construire(colonne: str, dtype: str, v, colonnes: list, menu_colonne: Gio.Menu, figee: bool = False) -> Gio.Menu:
    menu = Gio.Menu()
    for section in filtres(colonne, dtype, v):
        s = Gio.Menu()
        for cle, texte, formule in section:
            _item(s, texte, cle, formule)
        menu.append_section(None, s)
    s = Gio.Menu()
    nom = colonne.replace("_", "__")
    if filtres(colonne, dtype, v):
        _item(s, f"Totaux des lignes où {colonne} = {libelle(v, dtype)}" if v is not None else f"Totaux des lignes où {colonne} est vide", "stats", "")
    s.append_submenu(f"Totaliser par {nom}", totaux([colonne], colonnes))
    menu.append_section(None, s)
    s = Gio.Menu()
    if filtres(colonne, dtype, v):
        _item(s, "Remplacer cette valeur…" if v is not None else "Remplir les vides…", "remplacer", "")
    _item(s, "Copier la valeur", "copier", "")
    menu.append_section(None, s)
    figer(menu, True, figee)
    s = Gio.Menu()
    s.append_submenu(f"Colonne {nom}", menu_colonne)
    menu.append_section(None, s)
    return menu


# --- Titres : une ou plusieurs colonnes --------------------------------------


def _section(menu, action, choix, argument):
    s = Gio.Menu()
    for cle, texte in choix:
        item = Gio.MenuItem.new(texte.replace("_", "__"), None)
        item.set_action_and_target_value(action, GLib.Variant("(ss)", (cle, argument)))
        s.append_item(item)
    if choix:
        menu.append_section(None, s)


def colonne(nom: str, dtype: str, filtree: bool, figee: bool, masquees: bool) -> Gio.Menu:
    menu = Gio.Menu()
    for choix in (
        [("asc", "Trier par ordre croissant"), ("desc", "Trier par ordre décroissant")],
        [("filtrer", "Filtrer…"), *([("defiltrer", "Retirer le filtre de cette colonne")] if filtree else []),
         ("pleines", "Retirer les lignes où elle est vide"), ("doublons", "Supprimer les doublons sur cette colonne")],
        [("formule", "Nouvelle colonne à partir d'elle"), ("renommer", "Renommer…"), ("convertir", "Changer le type…"), ("remplir", "Remplir les vides…"),
         ("correspondance", "Ramener une valeur d'une autre table…")],
        [("regrouper", "Totaliser par cette colonne…"), ("stats", "Statistiques"), *([("format", "Format d'affichage…")] if formats.genre(dtype) else [])],
        [("masquer", "Masquer"), *([("demasquer", "Afficher les colonnes masquées")] if masquees else []),
         ("liberer", "Ne plus figer") if figee else ("figer", "Figer cette colonne"), ("figer-jusqu", "Figer jusqu'à cette colonne")],
        [("supprimer", "Supprimer la colonne")],
    ):
        _section(menu, "win.entete", choix, nom)
    return menu


def selection(noms: list[str], colonnes: list, figees: list[str]) -> Gio.Menu:
    """Actions sur plusieurs colonnes, dans l'ordre où elles ont été choisies."""
    types = dict(colonnes)
    nombres = [c for c in noms if numerique(types[c])]
    n = len(noms)
    menu = Gio.Menu()
    s = Gio.Menu()
    s.append_submenu(f"Totaliser par ces {n} colonnes", totaux(noms, colonnes))
    menu.append_section(f"{n} colonnes choisies", s)
    _section(menu, "win.selection", [
        *([("croise", "Tableau croisé…")] if n >= 2 else []), ("long", "Mettre ces colonnes en lignes…"), ("stats", "Statistiques de ces colonnes"),
    ], "")
    calculs = [("somme", "Additionner dans une nouvelle colonne"), ("moyenne", "Moyenne dans une nouvelle colonne")] if len(nombres) > 1 else []
    _section(menu, "win.selection", [*calculs, ("assembler", "Assembler les textes dans une nouvelle colonne")], "")
    _section(menu, "win.selection", [
        ("asc", "Trier par ordre croissant"), ("desc", "Trier par ordre décroissant"), ("doublons", "Supprimer les doublons sur ces colonnes"),
        ("pleines", "Retirer les lignes où l'une est vide"),
    ], "")
    _section(menu, "win.selection", [
        ("masquer", "Masquer"), ("isoler", "Masquer les autres"), ("liberer", "Ne plus figer") if set(noms) <= set(figees) else ("figer", "Figer ces colonnes"),
        *([("format", "Format d'affichage…")] if len({formats.genre(types[c]) for c in noms}) == 1 and formats.genre(types[noms[0]]) else []),
    ], "")
    _section(menu, "win.selection", [("renommer", "Renommer…"), ("convertir", "Changer le type…"), ("copier", "Copier, pour coller dans un tableur"), ("excel", "Exporter en Excel…")], "")
    _section(menu, "win.selection", [("garder", "Garder seulement ces colonnes"), ("supprimer", "Supprimer ces colonnes")], "")
    return menu


def figer(menu, avec_colonnes: bool, figee: bool):
    """Sous-menu « Figer », comme les volets d'Excel."""
    choix = [("figer-lignes", "Les lignes jusqu'à celle-ci")]
    if avec_colonnes:
        choix += [("figer-colonnes", "Les colonnes jusqu'à celle-ci"), ("figer-deux", "Lignes et colonnes jusqu'ici")]
    if figee:
        choix.append(("liberer", "Tout libérer"))
    sous = Gio.Menu()
    _section(sous, "win.valeur", choix, "")
    s = Gio.Menu()
    s.append_submenu("Figer", sous)
    menu.append_section(None, s)
