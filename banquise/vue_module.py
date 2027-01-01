"""Ce qu'un module complet reçoit de l'application : les tables ouvertes, ses calculs et de quoi les montrer.

Le fichier module.py tourne dans l'interface ; ses calculs, dans calculs.py, tournent dans le processus de calcul.
"""

from __future__ import annotations

import os
import traceback
from dataclasses import dataclass, field

from gi.repository import Adw, GLib, Gtk

from . import modules, script
from .choix import deroulant
from .client import Client
from .operations import libelle_type
from .tableau import Tableau


@dataclass
class Resultat:
    """Lignes calculées, ou `erreur` en français. `colonnes` : [nom, type]."""

    colonnes: list = field(default_factory=list)
    lignes: list = field(default_factory=list)
    erreur: str = ""

    def dictionnaires(self) -> list[dict]:
        noms = [c for c, _ in self.colonnes]
        return [dict(zip(noms, x, strict=True)) for x in self.lignes]


class Banquise:
    """L'objet donné à `vue(banquise)`. Ses méthodes sont décrites dans la notice : elles ne changeront pas de nom."""

    def __init__(self, fenetre, fiche: modules.Fiche):
        self._fenetre, self._fiche, self._client, self._suivis = fenetre, fiche, Client(), []
        self.dossier = fiche.chemin

    # -- lire --

    def tables(self) -> dict[str, dict[str, str]]:
        """{table: {champ: type}} des tables ouvertes ; le type est écrit « texte », « décimal », « date »…"""
        return {t: {c: libelle_type(d) for c, d in colonnes} for t, colonnes in self._fenetre.tables.items()}

    def table_active(self) -> str | None:
        return self._fenetre.table if self._fenetre.table in self._fenetre.tables else None

    def suivre(self, fonction):
        """`fonction()` est appelée quand les tables ou les données changent."""
        self._suivis.append(fonction)

    def _preparer(self, fonction, table, cible, reglages):
        if table not in self._fenetre.tables:
            raise modules.ModuleErreur(f"La table « {table} » n'est pas ouverte")
        texte = modules.lire_fichier(os.path.join(self.dossier, modules.CALCULS))
        f = modules.lire_texte(texte, self._fiche.ident, fonction)
        f.titre = f.titre if f.titre != modules._joli(f.ident) else self._fiche.titre
        connus = {r.nom: r for r in f.reglages}
        if inconnus := set(reglages) - set(connus):
            raise modules.ModuleErreur(f"{fonction} n'a pas de réglage « {sorted(inconnus)[0]} »")
        code = self._fenetre.code
        op = modules.preparer(texte, f, code)
        p = {n: modules.en_texte(r.genre, reglages.get(n, r.defaut)) for n, r in connus.items()}
        return code, op.ecrire(table, p, cible)

    def calculer(self, fonction: str, table: str, rappel, lignes: int = 1000, **reglages):
        """Lance une fonction de calculs.py sur une table ouverte ; `rappel(resultat)` reçoit un Resultat."""
        nom = "resultat_du_module"
        try:
            code, etape = self._preparer(fonction, table, nom, reglages)
        except ValueError as e:
            rappel(Resultat(erreur=str(e)))
            return

        def recu(r):
            erreur = r.get("echec") or r.get("erreur")
            if erreur and erreur.get("annule"):
                return
            a = r.get("apercu") or {"colonnes": [], "lignes": []}
            self._appeler(rappel, Resultat(a["colonnes"], a["lignes"], erreur["message"] if erreur else ""))

        self._client.demander({"op": "executer", "code": script.ajouter(code, etape), "table": nom, "limite": lignes, "strict": True}, recu, fonction)

    # -- agir --

    def ajouter_table(self, fonction: str, table: str, nom: str = "", **reglages):
        """Ouvre le résultat d'une fonction dans un onglet : une étape ordinaire, que l'on peut annuler."""
        f = self._fenetre
        if f.suspendu or f._refuser_brouillon():
            return
        cible = script.nom_libre(nom or f"{table}_{fonction}", script.noms_pris(f.code) | set(f._connues()))
        try:
            _, etape = self._preparer(fonction, table, cible, reglages)
        except ValueError as e:
            self.dire(str(e))
            return
        f.travaux.montrer("donnees")
        f._ajouter(etape, cible)

    def ouvrir(self, chemin: str):
        """Ouvre un fichier comme une table, avec la fenêtre d'importation si le format la demande."""
        self._fenetre.travaux.montrer("donnees")
        self._fenetre.ouvrir(chemin)

    def dire(self, texte: str):
        """Un court message en bas de la fenêtre."""
        self._fenetre.dire(texte)

    # -- montrer --

    def tableau(self) -> Tableau:
        """Une grille vide ; `montrer(colonnes, lignes)` la remplit."""
        return Tableau()

    def choix_champs(self, champs: dict[str, str], rappel) -> ChoixChamps:
        """De quoi choisir une table, puis ses champs : {nom du réglage: titre}. `rappel()` est appelé à chaque changement."""
        w = ChoixChamps(self, champs, rappel)
        self.suivre(w.actualiser)
        return w

    # -- pour l'application --

    def _appeler(self, f, *a):
        """Une erreur dans le module se voit, et ne dérange pas le reste."""
        try:
            f(*a)
        except Exception as e:
            traceback.print_exc()
            self.dire(f"{self._fiche.titre} : {type(e).__name__}, {e}")

    def _changement(self):
        for f in self._suivis:
            self._appeler(f)

    def _fermer(self):
        self._suivis.clear()
        self._client.fermer()


class ChoixChamps(Adw.WrapBox):
    def __init__(self, banquise: Banquise, champs: dict[str, str], rappel):
        super().__init__(child_spacing=18, line_spacing=9)
        self.banquise, self.titres, self.rappel = banquise, champs, rappel
        self.listes, self._connu = {}, None
        self._construire()

    def _construire(self, table=None, choisis=None):
        while w := self.get_first_child():
            self.remove(w)
        tables = self.banquise.tables()
        table = table if table in tables else self.banquise.table_active() or next(iter(tables), None)
        self._connu = tables
        self._table = deroulant([(t, t) for t in tables], table, lambda: (self._construire(self._table.valeur()), self.rappel()))
        self._placer("Table", self._table)
        colonnes, self.listes = tables.get(table, {}), {}
        for nom, titre in self.titres.items():
            propose = (choisis or {}).get(nom)
            if propose not in colonnes:
                propose = modules.ressemblant([nom, titre], list(colonnes))
            self.listes[nom] = deroulant([("", "(à choisir)"), *((c, c) for c in colonnes)], propose, self.rappel, colonnes)
            self._placer(titre, self.listes[nom])

    def _placer(self, titre, w):
        boite = Gtk.Box(spacing=8)
        boite.append(Gtk.Label(label=titre, css_classes=["dim-label"]))
        boite.append(w)
        self.append(boite)

    def actualiser(self):
        """Garde les choix quand la table est toujours là."""
        if self.banquise.tables() != self._connu:
            self._construire(self.table(), self.champs())
        self.rappel()

    def table(self) -> str:
        return self._table.valeur()

    def champs(self) -> dict[str, str]:
        return {nom: w.valeur() for nom, w in self.listes.items()}

    def complet(self) -> bool:
        return bool(self.table()) and all(self.champs().values())


class VueModule(Gtk.Box):
    """La vue d'un module complet. Son code n'est lu et lancé qu'à la première ouverture."""

    def __init__(self, fenetre, fiche: modules.Fiche):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.banquise = Banquise(fenetre, fiche)
        self._attente, self._perime = 0, False
        self.connect("map", lambda *_: self._perime and self.changement())
        try:
            if not modules.autorise(fiche):
                raise modules.ModuleErreur("Ce module a changé depuis votre accord : relisez-le dans « Modules », puis « Gérer et partager… »")
            chemin = modules.principal(fiche.chemin)
            espace = {"__name__": f"banquise_module_{fiche.ident}", "__file__": chemin}
            exec(compile(modules.lire_fichier(chemin), chemin, "exec"), espace)
            w = espace["vue"](self.banquise)
            if not isinstance(w, Gtk.Widget):
                raise modules.ModuleErreur("La fonction « vue » doit rendre un widget GTK")
            w.set_vexpand(True)
            self.append(w)
        except Exception as e:
            self.banquise._fermer()
            detail = str(e) if isinstance(e, modules.ModuleErreur) else "".join(traceback.format_exception(e)[-3:])
            self.append(Adw.StatusPage(icon_name="dialog-warning-symbolic", title="Ce module ne s'ouvre pas", description=GLib.markup_escape_text(detail), vexpand=True))

    def changement(self):
        """Les tables ont changé : prévenir le module, une seule fois pour plusieurs changements rapprochés, et seulement si on le regarde."""
        self._perime = not self.get_mapped()
        if self._perime:
            return
        if self._attente:
            GLib.source_remove(self._attente)

        def faire():
            self._attente = 0
            self.banquise._changement()
            return GLib.SOURCE_REMOVE

        self._attente = GLib.timeout_add(300, faire)

    def fermer(self):
        if self._attente:
            GLib.source_remove(self._attente)
            self._attente = 0
        self.banquise._fermer()
