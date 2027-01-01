"""Chaque action est dans un seul menu."""

from collections import Counter

from banquise import actions
from banquise.operations import OPERATIONS


def _actions(*lesquels):
    return [a.id for menu in lesquels for colonne in menu for _famille, liste in colonne for a in liste]


def test_aucun_doublon():
    assert [a for a, n in Counter(_actions(actions.FICHIERS, actions.TABLE, actions.CHAMP)).items() if n > 1] == []


def test_toutes_les_operations_ont_une_place():
    # « vers_large » est l'ancienne écriture du tableau croisé, que l'on sait seulement relire.
    assert set(OPERATIONS) - {"vers_large"} <= set(_actions(actions.TABLE, actions.CHAMP))
    assert set(actions.FAMILLE_DE) == set(OPERATIONS)


def test_familles_connues():
    familles = {famille for menu in (actions.FICHIERS, actions.TABLE, actions.CHAMP) for colonne in menu for famille, _ in colonne}
    assert familles | {"modules"} == set(actions.FAMILLES)  # le menu « Modules » se remplit tout seul


def test_chaque_action_retrouve_sa_couleur():
    for ident in _actions(actions.TABLE, actions.CHAMP):
        famille, action = actions.trouver(ident)
        assert famille in actions.FAMILLES and action.id == ident
    assert actions.trouver("vers_large") == ("calculer", None)
