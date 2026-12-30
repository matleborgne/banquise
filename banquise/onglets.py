"""Rangée d'onglets, façon navigateur, avec un « + » pour ouvrir une table."""

from __future__ import annotations

from gi.repository import Gdk, Gio, GLib, GObject, Gtk


class Onglets(Gtk.Box):
    """`sur_choix(cle)` et `sur_fermeture(cle)` sont appelés quand l'utilisateur agit."""

    def __init__(self, sur_choix, sur_fermeture, sur_deplacement, sur_renommage):
        super().__init__(css_classes=["zone-onglets"])
        self.sur_choix, self.sur_fermeture = sur_choix, sur_fermeture
        # sur_deplacement(cle, repere, apres) ; sur_renommage(cle, nouveau) rend un message d'erreur ou None
        self.sur_deplacement, self.sur_renommage = sur_deplacement, sur_renommage
        self.bulle = None
        self.boutons: dict[str, Gtk.ToggleButton] = {}
        self.contenu: list = []
        self.actif = None
        self._muet = False
        self.rangee = Gtk.Box(spacing=3)
        self.defil = Gtk.ScrolledWindow(child=self.rangee, vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=True, propagate_natural_height=True)
        self.append(self.defil)
        self.append(Gtk.Button(
            icon_name="list-add-symbolic", action_name="win.ouvrir", css_classes=["flat", "circular"], valign=Gtk.Align.CENTER, margin_start=4,
            tooltip_text="Ouvrir une autre table dans un nouvel onglet (Ctrl+O)",
        ))
        self.fermes = Gtk.MenuButton(css_classes=["flat"], valign=Gtk.Align.CENTER, visible=False, tooltip_text="Tables encore utilisées par d'autres, dont l'onglet est fermé")
        self.append(self.fermes)

    def montrer(self, contenu: list[tuple[str, str, str, bool]], actif: str | None, fermes: list[str] = ()):
        """Onglets (clé, titre, icône, fermable), dans l'ordre. `fermes` : tables à rouvrir par un menu."""
        self.fermes.set_visible(bool(fermes))
        if fermes:
            self.fermes.set_label(f"{len(fermes)} fermée{'s' if len(fermes) > 1 else ''}")
            menu = Gio.Menu()
            for nom in fermes:
                item = Gio.MenuItem.new(f"Rouvrir {nom.replace('_', '__')}", None)
                item.set_action_and_target_value("win.vue", GLib.Variant("(ss)", ("rouvrir", nom)))
                menu.append_item(item)
            self.fermes.set_menu_model(menu)
        self._muet = True
        if contenu != self.contenu:
            self.contenu = contenu
            while w := self.rangee.get_first_child():
                self.rangee.remove(w)
            self.boutons = {}
            premier = None
            for cle, titre, icone, fermable in contenu:
                boite = Gtk.Box(css_classes=["onglet"])
                texte = Gtk.Box(spacing=7)
                texte.append(Gtk.Image(icon_name=icone))
                texte.append(Gtk.Label(label=titre, ellipsize=3, max_width_chars=32))
                b = Gtk.ToggleButton(child=texte, group=premier, css_classes=["flat"], tooltip_text=titre)
                premier = premier or b
                b.connect("toggled", self._bascule, cle)
                boite.append(b)
                if fermable:
                    milieu = Gtk.GestureClick(button=2)  # clic du milieu, comme dans un navigateur
                    milieu.connect("released", lambda *_a, cle=cle: self.sur_fermeture(cle))
                    boite.add_controller(milieu)
                    x = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular", "fermer"], valign=Gtk.Align.CENTER, tooltip_text="Fermer")
                    x.connect("clicked", lambda _b, cle=cle: self.sur_fermeture(cle))
                    boite.append(x)
                self.boutons[cle] = b
                if not cle.startswith("stats:"):
                    self._table(boite, cle, titre)
                self.rangee.append(boite)
        self.defil.set_visible(bool(contenu))
        self.actif = actif
        for cle, b in self.boutons.items():
            b.set_active(cle == actif)
            (b.get_parent().add_css_class if cle == actif else b.get_parent().remove_css_class)("actif")
        self._muet = False

    def _bascule(self, bouton, cle):
        if not self._muet and bouton.get_active():
            self.sur_choix(cle)

    def set_active_name(self, cle):
        self.boutons[cle].set_active(True)

    # -- déplacer et renommer une table --

    def _table(self, boite, cle, titre):
        clic = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def appuye(g, n, _x, _y):
            if g.get_current_button() == 3:
                g.set_state(Gtk.EventSequenceState.CLAIMED)
                self._menu(boite, cle)
            elif g.get_current_button() == 1 and n == 2:
                g.set_state(Gtk.EventSequenceState.CLAIMED)
                self.renommer(cle)

        clic.connect("pressed", appuye)
        boite.add_controller(clic)
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        source.connect("prepare", lambda *_: Gdk.ContentProvider.new_for_value(GObject.Value(str, f"onglet:{cle}")))
        source.connect("drag-begin", lambda d, _x: d.set_icon(Gtk.WidgetPaintable(widget=boite), 0, 0))
        boite.add_controller(source)
        depot = Gtk.DropTarget.new(str, Gdk.DragAction.MOVE)

        def marquer(x=None):
            milieu = boite.get_width() / 2
            for nom, actif in (("depot-avant", x is not None and x < milieu), ("depot-apres", x is not None and x >= milieu)):
                (boite.add_css_class if actif else boite.remove_css_class)(nom)

        def bouger(_d, x, _y):
            marquer(x)
            return Gdk.DragAction.MOVE

        def deposer(_d, v, x, _y):
            marquer()
            if not v.startswith("onglet:"):
                return False
            autre = v.removeprefix("onglet:")
            if autre != cle:
                self.sur_deplacement(autre, cle, x >= boite.get_width() / 2)
            return True

        depot.connect("motion", bouger)
        depot.connect("leave", lambda _d: marquer())
        depot.connect("drop", deposer)
        boite.add_controller(depot)

    def _ouvrir_bulle(self, bulle, parent):
        if self.bulle:
            self.bulle.unparent()
        self.bulle = bulle
        bulle.set_parent(self)  # la rangée d'onglets peut être refaite pendant que la bulle est ouverte
        _, zone = parent.compute_bounds(self)
        r = Gdk.Rectangle()
        r.x, r.y, r.width, r.height = int(zone.get_x()), int(zone.get_y()), int(zone.get_width()), int(zone.get_height())
        bulle.set_pointing_to(r)
        bulle.set_position(Gtk.PositionType.BOTTOM)
        bulle.popup()

    def _menu(self, boite, cle):
        tables = [c for c, *_ in self.contenu if not c.startswith("stats:")]
        i = tables.index(cle)
        menu = Gio.Menu()
        for section in (
            [("renommer", "Renommer…")],
            [*([("gauche", "Déplacer à gauche")] if i else []), *([("droite", "Déplacer à droite")] if i < len(tables) - 1 else [])],
            [("fermer", "Fermer")],
        ):
            s = Gio.Menu()
            for action, texte in section:
                item = Gio.MenuItem.new(texte, None)
                item.set_action_and_target_value("win.onglet", GLib.Variant("(ss)", (action, cle)))
                s.append_item(item)
            menu.append_section(None, s)
        self._ouvrir_bulle(Gtk.PopoverMenu(menu_model=menu, has_arrow=False), boite)

    def agir(self, action, cle):
        """Choix fait dans le menu d'un onglet."""
        tables = [c for c, *_ in self.contenu if not c.startswith("stats:")]
        if cle not in tables:
            return
        i = tables.index(cle)
        if action == "renommer":
            self.renommer(cle)
        elif action == "fermer":
            self.sur_fermeture(cle)
        elif action == "gauche" and i:
            self.sur_deplacement(cle, tables[i - 1], False)
        elif action == "droite" and i < len(tables) - 1:
            self.sur_deplacement(cle, tables[i + 1], True)

    def renommer(self, cle):
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        ligne = Gtk.Box(spacing=6)
        saisie = Gtk.Entry(text=cle, width_chars=24)
        bouton = Gtk.Button(label="Renommer", css_classes=["suggested-action"])
        message = Gtk.Label(xalign=0, wrap=True, max_width_chars=36, visible=False, css_classes=["error", "caption"])
        ligne.append(saisie)
        ligne.append(bouton)
        boite.append(ligne)
        boite.append(message)
        bulle = Gtk.Popover(child=boite)

        def valider(*_):
            erreur = self.sur_renommage(cle, saisie.get_text())
            if erreur:
                message.set_label(erreur)
                message.set_visible(True)
                saisie.grab_focus()
            else:
                bulle.popdown()

        saisie.connect("activate", valider)
        bouton.connect("clicked", valider)
        self.saisie = saisie
        self._ouvrir_bulle(bulle, self.boutons[cle].get_parent())
        saisie.grab_focus()
