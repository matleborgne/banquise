"""Filtre à cases à cocher, comme sous la flèche d'un titre dans Excel."""

from __future__ import annotations

from gi.repository import GLib, Gtk

from . import zoom
from .affichage import nombre


class Choix:
    """Cases cochées, sans affichage. `base` : ce que valent les valeurs que l'on n'a pas touchées ni vues."""

    def __init__(self, valeurs=(), gardees=(), tronque=False):
        self.valeurs, self.tronque = list(valeurs), tronque
        self.cochees = {v for v, g in zip(valeurs, gardees, strict=True) if g}
        self.connues = set(self.valeurs)
        # Une liste incomplète déjà filtrée garde seulement ce qui est coché.
        self.base = len(self.cochees) == len(self.valeurs)

    def ajouter(self, valeurs, gardees):
        """Valeurs trouvées par une recherche dans toute la table."""
        for v, g in zip(valeurs, gardees, strict=True):
            if v not in self.connues:
                self.connues.add(v)
                self.valeurs.append(v)
                if g:
                    self.cochees.add(v)

    def cocher(self, valeurs, actif: bool):
        (self.cochees.update if actif else self.cochees.difference_update)(valeurs)

    def tout(self, actif: bool):
        self.base = actif
        self.cochees = set(self.valeurs) if actif else set()

    def resultat(self) -> tuple[str, list, bool]:
        """(« tout », « rien », « garder » ou « exclure », valeurs, garder les vides).

        « garder les vides » vaut None s'il n'y en a pas : la formule n'a pas à en parler.
        """
        oui = [v for v in self.valeurs if v in self.cochees]
        non = [v for v in self.valeurs if v not in self.cochees]
        vides = None in self.cochees if None in self.connues else True if self.tronque and self.base else None
        if not non and (self.base or not self.tronque):
            return "tout", [], None
        if not oui and not (self.base and self.tronque):
            return "rien", [], None
        # Sur une liste complète, la formule la plus courte ; sinon, celle qui dit vrai pour les valeurs non montrées.
        exclure = self.base if self.tronque else len(non) < len(oui)
        return ("exclure" if exclure else "garder"), [v for v in (non if exclure else oui) if v is not None], vides


class FiltreColonne(Gtk.Popover):
    """`demander(recherche, rappel)` lit les valeurs ; `appliquer(mode, valeurs, vides)` pose le filtre."""

    def __init__(self, colonne, ecrire, demander, appliquer, trier=None, personnaliser=None, retirer=None):
        super().__init__(has_arrow=False, halign=Gtk.Align.START, css_classes=["filtre-colonne", "teinte", "famille-lignes"])
        self.ecrire, self.demander, self.appliquer = ecrire, demander, appliquer
        self.choix, self.nombres = Choix(), {}
        self.avant_recherche = None  # cases cochées avant de chercher, pour les retrouver si la recherche est effacée
        self.visibles: list = []
        self._muet = False
        self.tour = 0
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        def action(texte, icone, f):
            ligne = Gtk.Box(spacing=8)
            ligne.append(Gtk.Image(icon_name=icone))
            ligne.append(Gtk.Label(label=texte, xalign=0))
            b = Gtk.Button(child=ligne, css_classes=["flat", "action-filtre"])
            b.connect("clicked", lambda *_: (self.popdown(), f()))
            boite.append(b)

        if trier:
            action("Trier par ordre croissant", "view-sort-ascending-symbolic", lambda: trier("asc"))
            action("Trier par ordre décroissant", "view-sort-descending-symbolic", lambda: trier("desc"))
        if retirer:
            action("Retirer le filtre de ce champ", "edit-clear-all-symbolic", retirer)
        if personnaliser:
            action("Filtre personnalisé…", "funnel-symbolic", personnaliser)
        if boite.get_first_child():
            boite.append(Gtk.Separator())
        self.recherche = Gtk.SearchEntry(placeholder_text="Rechercher une valeur", margin_top=4)
        self.recherche.connect("search-changed", self._chercher)
        self.recherche.connect("activate", lambda *_: self._valider())
        self.recherche.connect("stop-search", lambda *_: self.popdown())
        boite.append(self.recherche)
        self.tout = Gtk.CheckButton(label="(Tout sélectionner)", css_classes=["tout"], sensitive=False)
        self.tout.connect("toggled", self._tout)
        boite.append(self.tout)
        fabrique = Gtk.SignalListItemFactory()
        fabrique.connect("setup", self._preparer)
        fabrique.connect("bind", self._remplir)
        self.modele = Gtk.StringList()
        self.vue = Gtk.ListView(model=Gtk.NoSelection(model=self.modele), factory=fabrique, single_click_activate=True)
        self.vue.connect("activate", lambda _v, i: self._basculer(i))
        boite.append(Gtk.ScrolledWindow(child=self.vue, min_content_height=zoom.px(300), min_content_width=zoom.px(320), hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False, vexpand=True))
        self.message = Gtk.Label(label="Lecture des valeurs…", xalign=0, wrap=True, max_width_chars=38, css_classes=["dim-label", "caption"])
        boite.append(self.message)
        bas = Gtk.Box(spacing=6, homogeneous=True, margin_top=4)
        annuler = Gtk.Button(label="Annuler")
        annuler.connect("clicked", lambda *_: self.popdown())
        self.bouton = Gtk.Button(label="Appliquer", css_classes=["suggested-action"], sensitive=False)
        self.bouton.connect("clicked", lambda *_: self._valider())
        bas.append(annuler)
        bas.append(self.bouton)
        boite.append(bas)
        self.set_child(boite)
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"Filtrer {colonne}"])
        self.connect("map", lambda *_: GLib.idle_add(lambda: self.recherche.grab_focus() and False))  # taper cherche tout de suite
        demander("", self._recu)

    # -- lignes --

    def _preparer(self, _f, element):
        ligne = Gtk.Box(spacing=8)
        coche = Gtk.CheckButton()
        ligne.append(coche)
        ligne.append(Gtk.Label(xalign=0, hexpand=True, ellipsize=3))
        ligne.append(Gtk.Label(css_classes=["dim-label", "caption", "numeric"]))
        coche.connect("toggled", lambda c: None if self._muet else self._cocher(element.get_position(), c.get_active()))
        element.set_child(ligne)

    def _remplir(self, _f, element):
        v = self.visibles[int(element.get_item().get_string())]
        coche = element.get_child().get_first_child()
        texte = coche.get_next_sibling()
        self._muet = True
        coche.set_active(v in self.choix.cochees)
        self._muet = False
        texte.set_label("(vides)" if v is None else self.ecrire(v) or "(texte vide)")
        texte.get_next_sibling().set_label(nombre(self.nombres[v]) if v in self.nombres else "")

    def _montrer(self):
        self._muet = True
        self.modele.splice(0, self.modele.get_n_items(), [str(i) for i in range(len(self.visibles))])
        self._muet = False
        self._etat()

    def _etat(self):
        n = sum(v in self.choix.cochees for v in self.visibles)
        self._muet = True
        self.tout.set_inconsistent(0 < n < len(self.visibles))
        self.tout.set_active(bool(n) and n == len(self.visibles))
        self.tout.set_label("(Tous les résultats)" if self.recherche.get_text().strip() else "(Tout sélectionner)")
        self.tout.set_sensitive(bool(self.visibles))
        self._muet = False
        self.bouton.set_sensitive(self.choix.resultat()[0] != "rien")

    def _basculer(self, i):
        self._cocher(i, self.visibles[i] not in self.choix.cochees)
        self.modele.splice(i, 1, [str(i)])  # redessine la case

    def _cocher(self, i, actif):
        if i < len(self.visibles):
            self.avant_recherche = None  # un choix fait à la main reste, même si la recherche change
            self.choix.cocher([self.visibles[i]], actif)
            self._etat()

    def _tout(self, _b):
        if self._muet:
            return
        actif = self.tout.get_active()
        self.tout.set_inconsistent(False)
        if self.recherche.get_text().strip():
            self.avant_recherche = None
            self.choix.cocher(self.visibles, actif)
        else:
            self.choix.tout(actif)
        self._montrer()

    # -- valeurs --

    def _recu(self, r):
        if "echec" in r:
            self.message.set_label(r["echec"]["message"])
            return
        self.choix = Choix(r["valeurs"], r["gardees"], r["tronque"])
        self.nombres = dict(zip(r["valeurs"], r["nombres"], strict=True))
        self.message.set_label("Toutes les valeurs ne sont pas montrées : la recherche porte sur toute la table." if r["tronque"] else "")
        self.message.set_visible(r["tronque"])
        self.visibles = list(self.choix.valeurs)
        self._montrer()
        if self.recherche.get_text().strip():
            self._chercher()

    def _chercher(self, *_):
        if not self.choix.valeurs:
            return
        texte = self.recherche.get_text().strip().lower()
        self.tour += 1
        tour = self.tour
        if not texte:
            if self.avant_recherche:
                self.choix.base, self.choix.cochees = self.avant_recherche
                self.avant_recherche = None
            self.visibles = list(self.choix.valeurs)
            self._montrer()
            return

        def montrer():
            self.visibles = [v for v in self.choix.valeurs if texte in ("(vides)" if v is None else self.ecrire(v).lower())]
            # Comme dans Excel : chercher puis valider ne garde que les résultats.
            if self.avant_recherche is None and self.choix.resultat()[0] == "tout":
                self.avant_recherche = (self.choix.base, set(self.choix.cochees))
            if self.avant_recherche is not None:
                self.choix.tout(False)
                self.choix.cocher(self.visibles, True)
            self._montrer()

        def recu(r):
            if tour != self.tour or "echec" in r:
                return
            self.choix.ajouter(r["valeurs"], r["gardees"])
            self.nombres |= dict(zip(r["valeurs"], r["nombres"], strict=True))
            montrer()

        montrer()
        if self.choix.tronque:
            self.demander(self.recherche.get_text().strip(), recu)

    def _valider(self):
        mode, valeurs, vides = self.choix.resultat()
        if mode == "rien" or not self.choix.valeurs:
            return
        self.popdown()
        self.appliquer(mode, valeurs, vides)
