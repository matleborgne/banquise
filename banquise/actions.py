"""Catalogue des menus « Fichiers », « Table » et « Champ » : chaque action à un seul endroit.

Une couleur et un intitulé disent le type de chaque action. La liste des étapes reprend la même couleur.
"""

from __future__ import annotations

from dataclasses import dataclass

from .operations import OPERATIONS

# Type d'action : intitulé du groupe dans les menus. La couleur est dans la feuille de style, sous « famille-… ».
FAMILLES = {
    "lignes": "Trier et filtrer",
    "nettoyer": "Nettoyer",
    "calculer": "Calculer et résumer",
    "combiner": "Combiner des tables",
    "organiser": "Organiser les champs",
    "voir": "Consulter, sans rien changer",
    "donnees": "Données",
    "travail": "Travail en cours",
}


@dataclass(frozen=True)
class Action:
    id: str
    titre: str
    icone: str
    aide: str
    touche: str = ""
    choix: bool = False  # demande une colonne déjà choisie


def _op(ident, aide, titre="", touche=""):
    o = OPERATIONS[ident]
    return Action(ident, titre or f"{o.titre}…", o.icone, aide, touche)


# Un menu : des colonnes de groupes (type d'action, actions).
FICHIERS = [[
    ("donnees", [
        Action("win.ouvrir", "Ouvrir…", "document-open-symbolic", "Un fichier de données devient une table. Un script enregistré se rouvre ici aussi.", "Ctrl+O"),
        Action("win.assembler", "Assembler des fichiers…", "view-continuous-symbolic", "Réunir de nombreux fichiers des mêmes données, même présentés différemment, en une seule table"),
    ]),
    ("travail", [
        Action("win.nouveau", "Nouveau", "document-new-symbolic", "Repartir de zéro. Les fichiers ne sont pas touchés.", "Ctrl+N"),
        Action("win.enregistrer", "Enregistrer le script…", "document-save-symbolic", "Garder toutes les étapes, pour les refaire plus tard", "Ctrl+S"),
    ]),
]]
TABLE = [
    [
        ("lignes", [
            _op("filtrer", "Ne garder que les lignes qui remplissent une condition", touche="Ctrl+F"),
            _op("trier", "Ranger les lignes selon un ou plusieurs champs"),
            _op("limiter", "Ne garder que le début de la table"),
        ]),
        ("nettoyer", [
            _op("dedoublonner", "Ne garder qu'une ligne parmi celles qui se répètent"),
            _op("retirer_vides", "Retirer les lignes où des valeurs manquent"),
        ]),
    ],
    [
        ("calculer", [
            _op("regrouper", "Une ligne par groupe, avec des sommes, des moyennes ou des nombres de lignes"),
            _op("croise", "Croiser des lignes et des colonnes, comme un tableau croisé dynamique", titre="Tableau croisé"),
        ]),
        ("combiner", [
            _op("joindre", "Réunir côte à côte les champs de deux tables, d'après une clé commune", titre="Joindre une table…"),
            _op("empiler", "Mettre les lignes de plusieurs tables les unes sous les autres"),
        ]),
        ("organiser", [
            _op("garder", "Garder certains champs, dans l'ordre voulu"),
            _op("vers_long", "Passer de plusieurs colonnes à deux : le nom et la valeur"),
        ]),
    ],
]
CHAMP = [
    [
        ("calculer", [_op("colonne", "Un nouveau champ, calculé par une formule comme dans Excel")]),
        ("combiner", [_op("correspondance", "Chercher dans une autre table, comme RECHERCHEV")]),
        ("nettoyer", [
            _op("convertir", "Passer en texte, en nombre, en date…"),
            Action("remplir", "Remplir les vides…", "insert-text-symbolic", "Mettre une valeur là où il n'y en a pas"),
        ]),
    ],
    [
        ("organiser", [
            _op("renommer", "Changer le nom d'un ou de plusieurs champs", titre="Renommer…"),
            _op("supprimer", "Retirer des champs de la table. Le fichier n'est pas touché.", titre="Supprimer…"),
        ]),
        ("voir", [
            Action("stats", "Statistiques", "view-list-ordered-symbolic", "Vides, valeurs distinctes, minimum, maximum, moyenne…", choix=True),
            Action("format", "Format d'affichage…", "font-x-generic-symbolic", "Euros, pourcentages, dates… Les valeurs restent les mêmes.", choix=True),
            Action("figer", "Figer", "view-pin-symbolic", "Garder le champ à l'écran, à gauche", choix=True),
            Action("masquer", "Masquer", "view-conceal-symbolic", "Cacher le champ. Il reste dans la table et dans les calculs.", choix=True),
        ]),
    ],
]


def _famille_des_etapes() -> dict[str, str]:
    return {a.id: famille for menu in (TABLE, CHAMP) for colonne in menu for famille, actions in colonne for a in actions if a.id in OPERATIONS}


# Un ancien tableau croisé s'écrit encore « vers_large ».
FAMILLE_DE = _famille_des_etapes() | {"vers_large": "calculer"}


def trouver(ident: str) -> tuple[str, Action | None]:
    """Type et fiche d'une action, pour que sa fenêtre ressemble à son entrée de menu."""
    for menu in (TABLE, CHAMP):
        for colonne in menu:
            for famille, actions in colonne:
                for a in actions:
                    if a.id == ident:
                        return famille, a
    return FAMILLE_DE.get(ident, "voir"), None
