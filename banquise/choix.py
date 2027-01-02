"""Choisir des champs : listes déroulantes avec recherche, à choix simple ou multiple."""

from __future__ import annotations

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from . import glisser, zoom

PUCES_MAX = 60  # au-delà, le reste est seulement compté


LARGEUR_BOUTON, LARGEUR_LISTE = 210, 460  # pixels ; au-delà, le milieu du texte est abrégé


def elargir(w, details=None):
    """Donne à une liste déroulante la largeur de son choix le plus long, et non celle du choix affiché.

    Pour un `Gtk.DropDown` ou une `Adw.ComboRow` de textes, même si ses choix changent ensuite.
    """
    details, connue = details or {}, [None, -1, 0, 0]

    def largeur(label):
        m = w.get_model()
        n = m.get_n_items() if m else 0
        if connue[:3] != [m, n, zoom.niveau()]:
            textes = sorted((m.get_item(i).get_string() for i in range(n)), key=len)[-40:]
            connue[:] = [m, n, zoom.niveau(), max((label.create_pango_layout(t).get_pixel_size()[0] for t in textes), default=0) + 2]
        return connue[3]

    def fabrique(liste):
        f = Gtk.SignalListItemFactory()

        def preparer(_f, item):
            boite = Gtk.Box(spacing=9)
            boite.append(Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE))
            if liste:
                boite.append(Gtk.Label(css_classes=["dim-label", "caption"]))
                coche = Gtk.Image(icon_name="object-select-symbolic")
                w.connect("notify::selected", lambda *_: cocher(item, coche))
                boite.append(coche)
            item.set_child(boite)

        def cocher(item, coche):
            coche.set_opacity(1 if item.get_item() and w.get_selected_item() is item.get_item() else 0)

        def lier(_f, item):
            nom, boite = item.get_item().get_string(), item.get_child()
            texte = boite.get_first_child()
            texte.set_label(nom)
            voulue, maximum = largeur(texte), zoom.px(LARGEUR_LISTE if liste else LARGEUR_BOUTON)
            texte.set_size_request(min(voulue, maximum), -1)
            texte.set_tooltip_text(nom if voulue > maximum and not liste else None)
            if liste:
                texte.get_next_sibling().set_label(details.get(nom, ""))
                cocher(item, boite.get_last_child())

        f.connect("setup", preparer)
        f.connect("bind", lier)
        return f

    if isinstance(w, Gtk.DropDown):
        w.set_factory(fabrique(False))
    w.set_list_factory(fabrique(True))
    return w


def deroulant(choix, defaut=None, rappel=None, details=None) -> Gtk.DropDown:
    """Liste déroulante dont `valeur()` rend la clé choisie ; `details` : un mot discret par choix, son type par exemple."""
    cles = [c[0] for c in choix]
    w = Gtk.DropDown(model=Gtk.StringList.new([c[1] for c in choix]), expression=Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
    if len(choix) > 8:
        w.set_enable_search(True)
        w.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)

    elargir(w, details)
    w.set_selected(cles.index(defaut) if defaut in cles else 0 if cles else Gtk.INVALID_LIST_POSITION)
    w.valeur = lambda: cles[w.get_selected()] if w.get_selected() < len(cles) else ""
    if rappel:
        w.connect("notify::selected", lambda *_: rappel())
    return w


class ChoixMultiple(Gtk.Box):
    """Les éléments choisis en étiquettes, et une liste déroulante à cocher pour les choisir.

    `elements` : (clé, libellé, détail). L'ordre du choix est gardé ; les étiquettes se glissent pour le changer.
    """

    def __init__(self, titre, elements, choisis, rappel, aide="", vide="Cliquez pour choisir"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.elements, self.rappel, self.vide = elements, rappel, vide
        self.libelles = {cle: libelle for cle, libelle, _ in elements}
        self.choisis = [c for c in choisis or [] if c in self.libelles]
        self.coches: dict = {}
        self._muet = False
        tete = Gtk.Box(spacing=6)
        tete.append(Gtk.Label(label=titre, xalign=0, hexpand=True, wrap=True, css_classes=["heading"]))
        self.compte = Gtk.Label(css_classes=["dim-label", "caption"])
        tete.append(self.compte)
        self.append(tete)
        if aide:
            self.append(Gtk.Label(label=aide, xalign=0, wrap=True, css_classes=["dim-label", "caption"]))
        cadre = Gtk.Box(spacing=6, css_classes=["card", "choix-champs"])
        self.puces = Adw.WrapBox(child_spacing=5, line_spacing=5, hexpand=True, valign=Gtk.Align.CENTER)
        defilement = self.defilement = Gtk.ScrolledWindow(child=self.puces, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=zoom.px(150), hexpand=True)
        cadre.append(defilement)
        self.bouton = Gtk.MenuButton(label="Choisir", always_show_arrow=True, valign=Gtk.Align.START)
        self.bouton.update_property([Gtk.AccessibleProperty.LABEL], [f"Choisir : {titre}"])
        self.bouton.set_create_popup_func(lambda *_: self._ouvrir())
        cadre.append(self.bouton)
        clic = Gtk.GestureClick()
        clic.connect("released", lambda *_: self.bouton.popup())
        defilement.add_controller(clic)
        self.append(cadre)
        self._remplir()

    def valeur(self) -> list:
        return list(self.choisis)

    def mettre(self, choisis):
        self.choisis = [c for c in choisis if c in self.libelles]
        self._change()

    def _change(self):
        self._muet = True
        for cle, coche in self.coches.items():
            coche.set_active(cle in self.choisis)
        self._muet = False
        self._remplir()
        self.rappel()

    # -- étiquettes --

    def _remplir(self):
        while w := self.puces.get_first_child():
            self.puces.remove(w)
        for cle in self.choisis[:PUCES_MAX]:
            self.puces.append(self._puce(cle))
        if len(self.choisis) > PUCES_MAX:
            self.puces.append(Gtk.Label(label=f"et {len(self.choisis) - PUCES_MAX} autres", css_classes=["dim-label"]))
        if not self.choisis:
            self.puces.append(Gtk.Label(label=self.vide, css_classes=["dim-label"], margin_start=3))
        # Une barre de défilement imposerait sa hauteur à un cadre presque vide.
        self.defilement.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC if len(self.choisis) > 12 else Gtk.PolicyType.NEVER)
        self.compte.set_label(f"{len(self.choisis)} sur {len(self.elements)}" if self.choisis else "")

    def _puce(self, cle):
        boite = Gtk.Box(css_classes=["puce"], focusable=True, tooltip_text="Glisser pour changer l'ordre" if len(self.choisis) > 1 else None)
        boite.append(Gtk.Label(label=self.libelles[cle], ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=32))
        retirer = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular"], valign=Gtk.Align.CENTER)
        retirer.update_property([Gtk.AccessibleProperty.LABEL], [f"Retirer {self.libelles[cle]}"])
        retirer.connect("clicked", lambda *_: self._retirer(cle))
        boite.append(retirer)
        # Un clic sur l'étiquette ne doit pas ouvrir la liste.
        clic = Gtk.GestureClick()
        clic.connect("pressed", lambda g, *_: (g.set_state(Gtk.EventSequenceState.CLAIMED), boite.grab_focus()))
        boite.add_controller(clic)
        glisser.source(boite, lambda: self._cle_texte(cle), Gtk.PropagationPhase.CAPTURE)
        marquer = lambda *a: (boite.add_css_class if a else boite.remove_css_class)("depot")  # noqa: E731
        glisser.depot(boite, str, marquer, marquer, lambda v, _x, _y: self._deplacer(v, cle))
        touches = Gtk.EventControllerKey()

        def touche(_c, t, _code, etat):
            if t in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
                self._retirer(cle)
            elif etat & Gdk.ModifierType.ALT_MASK and t in (Gdk.KEY_Left, Gdk.KEY_Right):
                i = self.choisis.index(cle)
                j = max(0, min(len(self.choisis) - 1, i + (1 if t == Gdk.KEY_Right else -1)))
                self.choisis.insert(j, self.choisis.pop(i))
                self._change()
            else:
                return False
            return True

        touches.connect("key-pressed", touche)
        boite.add_controller(touches)
        return boite

    def _cle_texte(self, cle) -> str:
        return f"puce\t{id(self)}\t{self.choisis.index(cle)}"

    def _deplacer(self, texte, cible) -> bool:
        genre, _, suite = texte.partition("\t")
        groupe, _, rang = suite.partition("\t")
        if genre != "puce" or groupe != str(id(self)) or int(rang) >= len(self.choisis):
            return False
        cle, place = self.choisis[int(rang)], self.choisis.index(cible)
        if cle != cible:
            self.choisis.remove(cle)
            self.choisis.insert(place, cle)
            GLib.idle_add(lambda: self._change() and False)  # l'étiquette d'arrivée va disparaître
        return True

    def _retirer(self, cle):
        self.choisis.remove(cle)
        self._change()

    # -- liste à cocher --

    def _ouvrir(self):
        if self.bouton.get_popover():
            self.recherche.set_text("")
            return
        self.recherche = Gtk.SearchEntry(placeholder_text="Rechercher", hexpand=True)
        self.recherche.connect("search-changed", lambda *_: self.liste.invalidate_filter())
        self.recherche.connect("activate", lambda *_: self._premier())
        tout = Gtk.Button(label="Tout", css_classes=["flat"])
        tout.connect("clicked", lambda *_: self._tous(True))
        rien = Gtk.Button(label="Aucun", css_classes=["flat"])
        rien.connect("clicked", lambda *_: self._tous(False))
        tete = Gtk.Box(spacing=3)
        for w in (self.recherche, tout, rien):
            tete.append(w)
        self.liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar", "liste-champs"])
        self.liste.set_filter_func(lambda r: self.recherche.get_text().strip().lower() in r.texte)
        self.liste.set_placeholder(Gtk.Label(label="Aucun résultat", css_classes=["dim-label"], margin_top=12))
        self.liste.connect("row-activated", lambda _l, r: r.coche.set_active(not r.coche.get_active()))
        for cle, libelle, detail in self.elements:
            boite = Gtk.Box(spacing=9)
            coche = Gtk.CheckButton(active=cle in self.choisis, focusable=False)
            coche.connect("toggled", self._coche, cle)
            boite.append(coche)
            boite.append(Gtk.Label(label=libelle, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE))
            boite.append(Gtk.Label(label=detail, css_classes=["dim-label", "caption"]))
            ligne = Gtk.ListBoxRow(child=boite)
            ligne.update_property([Gtk.AccessibleProperty.LABEL], [libelle])
            ligne.texte, ligne.coche, ligne.cle = libelle.lower(), coche, cle
            self.coches[cle] = coche
            self.liste.append(ligne)
        corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        corps.append(tete)
        corps.append(Gtk.ScrolledWindow(
            child=self.liste, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=zoom.px(330), min_content_width=zoom.px(380), overlay_scrolling=False
        ))
        self.bouton.set_popover(Gtk.Popover(child=corps))

    def _visibles(self):
        texte = self.recherche.get_text().strip().lower()
        return [e[0] for e in self.elements if texte in e[1].lower()]

    def _premier(self):
        if visibles := self._visibles():
            self.coches[visibles[0]].set_active(not self.coches[visibles[0]].get_active())

    def _tous(self, actif):
        """Ne touche que ce que la recherche montre."""
        visibles = self._visibles()
        if actif:
            self.choisis += [c for c in visibles if c not in self.choisis]
        else:
            self.choisis = [c for c in self.choisis if c not in visibles]
        self._change()

    def _coche(self, coche, cle):
        if self._muet:
            return
        if coche.get_active():
            self.choisis.append(cle)
        else:
            self.choisis.remove(cle)
        self._remplir()
        self.rappel()
