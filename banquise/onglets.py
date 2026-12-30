"""Rangée d'onglets, façon navigateur, avec un « + » pour ouvrir une table."""

from __future__ import annotations

from gi.repository import Gio, GLib, Gtk


class Onglets(Gtk.Box):
    """`sur_choix(cle)` et `sur_fermeture(cle)` sont appelés quand l'utilisateur agit."""

    def __init__(self, sur_choix, sur_fermeture):
        super().__init__(css_classes=["zone-onglets"])
        self.sur_choix, self.sur_fermeture = sur_choix, sur_fermeture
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
