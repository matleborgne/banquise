"""Menu « Modules » : ce que l'utilisateur a ajouté, et de quoi en ajouter d'autres."""

from __future__ import annotations

import os
import shutil

from gi.repository import Gio, GLib, Gtk

from . import dialogue_modules, modeles, modules
from .menus import bloc as groupe
from .travaux import Travail
from .vue_module import VueModule

ICONES = {modules.COMPLET: "view-app-grid-symbolic", modules.SCRIPT: "application-x-addon-symbolic", modules.MODELE: "view-list-bullet-symbolic"}
# Ce qui ne concerne qu'une sorte de module est sous sa liste ; le reste sert aux trois.
CREER = {
    modules.SCRIPT: ("win.module-transformer", "Transformer un script…", "document-edit-symbolic", "Un script Python que vous avez déjà devient une action, avec ses réglages"),
    modules.MODELE: ("win.module-modele", "Garder ces étapes…", "list-add-symbolic", "Faire un modèle des étapes de cet onglet, pour les poser sur une autre table"),
}
COMMUNS = [
    ("win.module-recevoir", "Ajouter un module reçu…", "list-add-symbolic", "Un fichier .py ou .zip que l'on vous a envoyé. Vous voyez son code avant de l'accepter."),
    ("win.module-dossier", "Ajouter un dossier de modules…", "folder-symbolic", "Un module complet, ou un dossier qui contient plusieurs modules"),
    ("win.module-gerer", "Gérer et partager…", "emblem-shared-symbolic", "Envoyer un module, le modifier, le retirer ou supprimer son fichier"),
]


class Modules:
    """Les modules d'une fenêtre : son menu, et ce que chaque entrée fait."""

    def __init__(self, fenetre):
        self.fenetre, self.fiches, self.accords, self.vues = fenetre, [], {}, {}
        self.bouton = Gtk.MenuButton(label="Modules", always_show_arrow=True, tooltip_text="Vos scripts, modèles et modules complets")
        self.bouton.set_create_popup_func(lambda *_: self._remplir())
        self.bulle = Gtk.Popover(css_classes=["menu-actions", "menu-modules"])
        self.bouton.set_popover(self.bulle)

    def declarer(self, action):
        action("module", self._utiliser_nom, "s")
        action("module-recevoir", self.choisir)
        action("module-dossier", lambda: self.choisir(True))
        action("module-transformer", lambda: dialogue_modules.FenetreTransformer(self).ouvrir_sur(self.fenetre))
        action("module-modele", self.faire_modele)
        action("module-gerer", lambda: dialogue_modules.FenetreGerer(self).ouvrir_sur(self.fenetre))

    # -- le menu --

    def relire(self):
        """Relit le dossier, et met les modules complets autorisés dans le menu « Mode »."""
        self.fiches = modules.installes()
        self.accords = {f.chemin: modules.autorise(f) for f in self.fiches}
        complets = {f"module:{f.ident}": f for f in self.fiches if f.genre == modules.COMPLET and self.accords[f.chemin]}
        for ident, (_, _, connue) in list(self.vues.items()):
            f = complets.get(ident)
            if f is None or modules.empreinte(f.chemin) != connue:
                self.fenetre.travaux.retirer(ident)
                del self.vues[ident]
        for ident, f in complets.items():
            if ident not in self.vues:
                self.vues[ident] = [f, None, modules.empreinte(f.chemin)]
                self.fenetre.travaux.ajouter(Travail(ident, f.titre, ICONES[f.genre], f.aide, "modules", lambda fenetre, _barre, ident=ident: self._vue(fenetre, ident)))

    def _vue(self, fenetre, ident) -> VueModule:
        vue = self.vues[ident][1] = VueModule(fenetre, self.vues[ident][0])
        return vue

    def _remplir(self):
        self.relire()
        corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        colonnes = Gtk.Box(spacing=6, homogeneous=True)
        corps.append(colonnes)
        for genre, titre in modules.GENRES.items():
            colonnes.append(self._colonne(genre, titre))
        communs, rang = groupe("modules", "Modules, scripts et modèles"), Gtk.Box(homogeneous=True)
        for action, titre, icone, aide in COMMUNS:
            self._entree(rang, titre, icone, aide, action)
        communs.append(rang)
        corps.append(communs)
        self.aide = Gtk.Label(xalign=0, yalign=0, wrap=True, lines=2, width_chars=24, max_width_chars=70, css_classes=["caption", "dim-label", "aide-menu"])
        corps.append(self.aide)
        self.bulle.set_child(corps)

    def _colonne(self, genre, titre):
        """Une sorte de module : ceux que l'on a, puis de quoi en faire un autre."""
        bloc, liste = groupe("modules", titre), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=276)
        bloc.append(Gtk.Label(label=modules.EXPLICATIONS[genre], xalign=0, yalign=0, wrap=True, lines=2, width_chars=26, max_width_chars=30, css_classes=["dim-label", "caption", "vide", "explication"]))
        siens = [f for f in self.fiches if f.genre == genre]
        for f in siens:
            accord = self.accords[f.chemin]
            aide = f.aide or modules.EXPLICATIONS[genre] if accord else f.erreur or "Ce module vient d'arriver ou a changé : lisez son code avant de l'utiliser"
            self._entree(liste, f.titre, ICONES[genre], aide, "win.module", os.path.basename(f.chemin), "" if accord else "en erreur" if f.erreur else "à vérifier", f)
        if not siens:
            liste.append(Gtk.Label(label="Aucun pour l'instant", xalign=0, css_classes=["dim-label", "vide"]))
        bloc.append(Gtk.ScrolledWindow(child=liste, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=340, vexpand=True))
        if genre in CREER:
            bloc.append(Gtk.Separator())
            action, nom, icone, aide = CREER[genre]
            self._entree(bloc, nom, icone, aide, action)
        return bloc

    def _entree(self, bloc, titre, icone, aide, action, cible=None, etat="", fiche=None):
        ligne = Gtk.Box(spacing=9)
        ligne.append(Gtk.Image(icon_name=icone))
        ligne.append(Gtk.Label(label=titre, xalign=0, hexpand=True, ellipsize=3, max_width_chars=32))
        if etat:
            ligne.append(Gtk.Label(label=etat, css_classes=["etiquette-etat"]))
        b = Gtk.Button(child=ligne, css_classes=["flat"], hexpand=True)
        if cible is not None:
            b.set_action_target_value(GLib.Variant("s", cible))
        b.set_action_name(action)
        self._expliquer(b, aide)
        if fiche is None:
            bloc.append(b)
            return
        rang = Gtk.Box()
        rang.append(b)
        poubelle = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat", "retirer"], tooltip_text="Retirer de l'application")
        poubelle.update_property([Gtk.AccessibleProperty.LABEL], [f"Retirer : {titre}"])
        self._expliquer(poubelle, f"Retirer « {titre} » de l'application. Son fichier n'est pas supprimé.")
        poubelle.connect("clicked", lambda *_: self.retirer(fiche))
        rang.append(poubelle)
        bloc.append(rang)

    def _expliquer(self, b, aide):
        """Ferme le menu au clic, et dit en bas du menu ce que fait ce bouton."""
        b.connect("clicked", lambda *_: self.bulle.popdown())
        b.update_property([Gtk.AccessibleProperty.DESCRIPTION], [aide])
        for c in (Gtk.EventControllerMotion(), Gtk.EventControllerFocus()):
            c.connect("enter", lambda *_: self.aide.set_label(aide))
            b.add_controller(c)

    # -- utiliser --

    def _utiliser_nom(self, nom):
        self.relire()
        f = next((f for f in self.fiches if os.path.basename(f.chemin) == nom), None)
        if f is None:
            self.fenetre.dire("Ce module n'est plus dans le dossier")
        elif f.erreur:
            self.fenetre.dire(f.erreur)
        elif not self.accords[f.chemin]:
            self.recevoir([f.chemin], lambda: self._utiliser_nom(nom))
        else:
            self.utiliser(f)

    def _pret(self) -> bool:
        """Une table est affichée et rien n'est en cours de frappe."""
        w = self.fenetre
        if w.suspendu or w._refuser_brouillon():
            return False
        if w.table not in w.tables:
            w.dire("Ouvrez d'abord une table")
            return False
        w.travaux.montrer("donnees")
        w._quitter_page()
        if w.etape_vue is not None:
            w.voir_etape(None)
        return True

    def utiliser(self, f: modules.Fiche):
        if f.genre == modules.COMPLET:
            self.fenetre.travaux.montrer(f"module:{f.ident}")
            return
        if not self._pret():
            return
        w = self.fenetre
        try:
            texte = modules.lire_fichier(f.chemin)
            if absents := modules.manquants(texte):
                raise modules.ModuleErreur(f"Ce module a besoin de {', '.join(absents)}, qui n'est pas installé avec Banquise")
            if f.genre == modules.MODELE:
                self._poser(f, texte)
                return
            if any(r.genre == "table" and not r.optionnel for r in f.reglages) and len(w.tables) < 2:
                raise modules.ModuleErreur("Ce module se sert de deux tables : ouvrez d'abord la deuxième")
            w._formulaire(modules.preparer(texte, f, w.code), w.table, w.tables, None)
        except modules.ModuleErreur as e:
            w.dire(str(e))

    def _poser(self, f, texte):
        """Ajoute les étapes d'un modèle, après avoir fait correspondre les champs qui n'ont pas le même nom."""
        w = self.fenetre
        if absentes := [t for t in f.tables if t not in w.tables]:
            raise modules.ModuleErreur(f"Ce modèle se sert de la table « {absentes[0]} » : ouvrez-la d'abord")
        table, avant = w.table, w.code

        def faire(noms):
            try:
                if w.code != avant:
                    raise modules.ModuleErreur("La trace a changé entre-temps, recommencez")
                w._engager(modeles.appliquer(avant, table, texte, noms), table)
            except ValueError as e:
                w.dire(str(e))

        manquent = modeles.a_choisir(f, w.tables[table])
        if manquent:
            dialogue_modules.FenetreCorrespondance(f, table, w.tables[table], manquent, faire).ouvrir_sur(w)
        else:
            faire({})

    def faire_modele(self):
        if not self._pret():
            return
        w = self.fenetre
        code, table = w.code, w.table
        m = modeles.matiere(code, table, w._connues())
        if not m.etapes:
            w.dire("Cet onglet n'a pas encore d'étape à garder dans un modèle")
            return

        def pret(r):
            colonnes = next((t["colonnes"] for t in r.get("tables", []) if t["nom"] == table), None)
            if colonnes is None:
                w.dire("La table de départ n'est pas disponible")
                return
            dialogue_modules.FenetreModele(self, m, table, colonnes).ouvrir_sur(w)

        w.client.demander({"op": "executer", "code": code, "jusqua": m.avant, "limite": 0}, pret)

    # -- recevoir --

    def choisir(self, dossier=False):
        def choisi(d, res):
            try:
                f = d.select_folder_finish(res) if dossier else d.open_finish(res)
            except GLib.Error:
                return
            if not self.prendre(f.get_path(), True):
                self.fenetre.dire("Aucun module dans ce dossier" if dossier else "Ce fichier n'est pas un module")

        if dossier:
            Gtk.FileDialog(title="Dossier de modules").select_folder(self.fenetre, None, choisi)
            return
        filtre = Gtk.FileFilter(name="Modules (.py, .zip)")
        filtre.add_suffix("py")
        filtre.add_suffix("zip")
        filtres = Gio.ListStore(item_type=Gtk.FileFilter)
        filtres.append(filtre)
        Gtk.FileDialog(title="Ajouter un module", filters=filtres).open(self.fenetre, None, choisi)

    def prendre(self, chemin: str, demande=False) -> bool:
        """Vrai si ce fichier ou ce dossier est un module, qui vient d'être montré. `demande` : l'utilisateur a dit que c'en est un."""
        genre = os.path.splitext(chemin)[1].lower()
        provisoire = None
        try:
            if os.path.isdir(chemin):
                trouves = modules.chercher(chemin)
            elif genre == ".zip":
                provisoire = modules.decompresser(chemin)
                trouves = modules.chercher(provisoire)
            elif genre == ".py" and (demande or modules.est_module(chemin)):
                trouves = [chemin]
                if demande and not modules.est_module(chemin):
                    # Un script ordinaire : c'est en le transformant qu'il devient un module.
                    self.fenetre.dire("Ce script n'est pas encore un module : vérifiez ses réglages, puis enregistrez-le")
                    dialogue_modules.FenetreTransformer(self, chemin=chemin).ouvrir_sur(self.fenetre)
                    return True
            else:
                trouves = []
        except modules.ModuleErreur as e:
            self.fenetre.dire(str(e))
            return True
        finir = (lambda: shutil.rmtree(provisoire, ignore_errors=True)) if provisoire else None
        if not trouves:
            if finir:
                finir()
            return False
        self.recevoir(trouves, None, finir)
        return True

    def recevoir(self, chemins, ensuite=None, finir=None):
        dialogue_modules.FenetreRecevoir(self, chemins, ensuite, finir).ouvrir_sur(self.fenetre)

    # -- retirer --

    def retirer(self, f):
        """Le module quitte l'application, son fichier reste. « Annuler » le remet."""
        modules.retirer(f.chemin)
        self.relire()

        def annuler():
            modules.remettre(f.chemin)
            self.relire()

        self.fenetre.dire(f"« {f.titre} » est retiré de l'application", "Annuler", annuler)

    # -- vie de la fenêtre --

    def changement(self):
        for _, vue, _ in self.vues.values():
            if vue is not None:
                vue.changement()

    def fermer(self):
        for _, vue, _ in self.vues.values():
            if vue is not None:
                vue.fermer()
