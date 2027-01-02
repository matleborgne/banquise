"""Actions proposées par un clic droit : sur une valeur, sur un titre, sur plusieurs champs choisis.

Mêmes groupes, mêmes noms et mêmes couleurs que les menus du haut. `menus.MenuContextuel` les affiche.
"""

from __future__ import annotations

import datetime as dt

from . import formats
from .actions import Entree, Menu, entree, trouver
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
            raise FormuleErreur("Trop de valeurs pour ce champ de décimaux exacts : choisissez-en 200 au plus")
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


def totaux(cles: list[str], colonnes: list) -> Menu:
    """Menu « Regrouper par … » : la somme d'un champ, de tous, ou un choix libre."""
    nombres = [c for c, t in colonnes if numerique(t) and c not in cles]
    calculs = [Entree("Nombre de lignes", "view-list-ordered-symbolic", "win.valeur", ("nombre", ""))]
    if len(nombres) > 1:
        calculs.append(Entree("Somme de tous les nombres", "accessories-calculator-symbolic", "win.valeur", ("sommes", "")))
    calculs += [Entree(f"Somme de {c}", "accessories-calculator-symbolic", "win.valeur", ("somme", c)) for c in nombres[:COLONNES_MAX]]
    calculs.append(Entree("Choisir les calculs…", trouver("regrouper")[1].icone, "win.valeur", ("regrouper", "")))
    return Menu(f"Regrouper par {cles[0]}" if len(cles) == 1 else f"Regrouper par ces {len(cles)} champs", [[("calculer", calculs)]])


ICONES_FILTRES = {"Garder": "object-select-symbolic", "Retirer": "list-remove-symbolic"}


def construire(colonne: str, dtype: str, v, colonnes: list, menu_colonne: Menu, figee: bool = False) -> Menu:
    """Clic droit sur une valeur : les filtres à gauche, le reste à droite, puis tout ce que l'on peut faire du champ."""
    sections = filtres(colonne, dtype, v)
    lignes = [
        Entree(texte, ICONES_FILTRES.get(texte.split()[0], "funnel-symbolic"), "win.valeur", (cle, formule))
        for section in sections for cle, texte, formule in section
    ]
    nettoyer = [entree("remplacer", titre="Remplacer cette valeur…" if v is not None else "Remplir les vides…", action="win.valeur")] if sections else []
    regrouper = totaux([colonne], colonnes)
    voir = [entree("stats", titre="Statistiques de ces lignes", action="win.valeur")] if sections else []
    voir += [entree("copier", titre="Copier la valeur", action="win.valeur"), entree("figer", titre="Figer jusqu'ici", sous=figer(True, figee))]
    return Menu(
        f"{colonne} : {libelle(v, dtype)}",
        _utiles([[("lignes", lignes)], [("nettoyer", nettoyer), ("calculer", [entree("regrouper", titre=regrouper.titre, sous=regrouper)]), ("voir", voir)]]),
        [Entree(f"Autres actions sur le champ {colonne}", "view-column-symbolic", sous=menu_colonne)],
    )


def _utiles(groupes):
    """Sans les groupes vides."""
    return [g for g in ([bloc for bloc in groupe if bloc[1]] for groupe in groupes) if g]


# --- Titres : un ou plusieurs champs -----------------------------------------


def colonne(nom: str, dtype: str, filtree: bool, figee: bool, masquees: bool, colonnes: list) -> Menu:
    def e(ident, titre=""):
        return entree(ident, nom, titre)

    regrouper = totaux([nom], colonnes)
    return Menu(f"Champ {nom}", [
        [
            ("lignes", [
                e("asc", "Trier par ordre croissant"), e("desc", "Trier par ordre décroissant"), e("filtrer"), e("filtre"), *([e("defiltrer", "Retirer le filtre")] if filtree else []),
            ]),
            ("nettoyer", [
                e("convertir"), e("remplir"), e("doublons", "Supprimer les doublons sur ce champ"), e("pleines", "Supprimer les lignes où il est vide"),
            ]),
            ("calculer", [entree("regrouper", titre="Regrouper par ce champ", sous=regrouper), e("formule", "Ajouter un champ à partir de lui…")]),
        ],
        [
            ("combiner", [e("correspondance"), e("reperer")]),
            ("organiser", [e("renommer"), e("supprimer", "Supprimer")]),
            ("voir", [
                e("stats"), *([e("format")] if formats.genre(dtype) else []), e("liberer", "Ne plus figer") if figee else e("figer"), e("figer-jusqu", "Figer jusqu'à ce champ"),
                e("masquer"), *([e("demasquer", "Afficher les champs masqués")] if masquees else []),
            ]),
        ],
    ])


def selection(noms: list[str], colonnes: list, figees: list[str]) -> Menu:
    """Actions sur plusieurs champs, dans l'ordre où ils ont été choisis."""
    types = dict(colonnes)
    nombres = [c for c in noms if numerique(types[c])]
    n = len(noms)
    genres = {formats.genre(types[c]) for c in noms}

    def e(ident, titre=""):
        return entree(ident, titre=titre, action="win.selection")

    regrouper = totaux(noms, colonnes)
    return Menu(f"{n} champs choisis", [
        [
            ("lignes", [e("asc", "Trier par ordre croissant"), e("desc", "Trier par ordre décroissant")]),
            ("nettoyer", [e("convertir"), e("doublons", "Supprimer les doublons sur ces champs"), e("pleines", "Supprimer les lignes où l'un est vide")]),
            ("calculer", [
                entree("regrouper", titre=regrouper.titre, sous=regrouper), *([e("croise", "Tableau croisé…")] if n >= 2 else []),
                *([e("somme", "Additionner dans un nouveau champ"), e("moyenne", "Moyenne dans un nouveau champ")] if len(nombres) > 1 else []),
                e("assembler", "Réunir les textes dans un nouveau champ"),
            ]),
        ],
        [
            ("combiner", [e("reperer")]),
            ("organiser", [e("renommer"), e("garder", "Garder seulement ces champs"), e("supprimer", "Supprimer ces champs"), e("long", "Mettre ces champs en lignes…")]),
            ("voir", [
                e("stats"), *([e("format")] if len(genres) == 1 and None not in genres else []), e("liberer", "Ne plus figer") if set(noms) <= set(figees) else e("figer"),
                e("masquer"), e("isoler", "Masquer les autres"),
            ]),
            ("donnees", [e("copier", "Copier, pour coller dans un tableur"), e("excel", "Exporter en Excel…")], "Copier et exporter"),
        ],
    ])


def figer(avec_colonnes: bool, figee: bool) -> Menu:
    """Comme les volets d'Excel."""
    choix = [("figer-lignes", "Les lignes jusqu'à celle-ci")]
    if avec_colonnes:
        choix += [("figer-colonnes", "Les colonnes jusqu'à celle-ci"), ("figer-deux", "Lignes et colonnes jusqu'ici")]
    if figee:
        choix.append(("liberer", "Tout libérer"))
    return Menu("Figer", [[("voir", [Entree(texte, trouver("figer")[1].icone, "win.valeur", (cle, "")) for cle, texte in choix])]])
