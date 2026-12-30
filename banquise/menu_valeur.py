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


def totaux(colonne: str, colonnes: list) -> Gio.Menu:
    """Sous-menu « Totaliser par … » : chaque colonne de nombres, toutes, ou un choix libre."""
    nombres = [c for c, t in colonnes if numerique(t) and c != colonne]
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


def construire(colonne: str, dtype: str, v, colonnes: list, menu_colonne: Gio.Menu) -> Gio.Menu:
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
    s.append_submenu(f"Totaliser par {nom}", totaux(colonne, colonnes))
    menu.append_section(None, s)
    s = Gio.Menu()
    if filtres(colonne, dtype, v):
        _item(s, "Remplacer cette valeur…" if v is not None else "Remplir les vides…", "remplacer", "")
    _item(s, "Copier la valeur", "copier", "")
    menu.append_section(None, s)
    s = Gio.Menu()
    s.append_submenu(f"Colonne {nom}", menu_colonne)
    menu.append_section(None, s)
    return menu
