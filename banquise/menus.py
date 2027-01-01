"""Boutons « Fichiers », « Table » et « Champ » du haut de la fenêtre."""

from __future__ import annotations

from gi.repository import GLib, Gtk

from .actions import FAMILLES


class MenuActions(Gtk.MenuButton):
    """Un bouton dont le menu range ses actions par type.

    `cible` : texte placé en tête du menu, relu à chaque ouverture. `etat(action)` : titre et disponibilité, None pour ne rien changer.
    """

    def __init__(self, titre, groupes, action=None, cible=None, etat=None, **kw):
        super().__init__(label=titre, always_show_arrow=True, **kw)
        self.cible, self.etat, self.boutons = cible, etat, {}
        corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.tete = Gtk.Label(xalign=0, wrap=True, max_width_chars=50, css_classes=["cible-menu"], visible=cible is not None)
        corps.append(self.tete)
        colonnes = Gtk.Box(spacing=6, homogeneous=len(groupes) > 1)
        corps.append(colonnes)
        for groupe in groupes:
            boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            colonnes.append(boite)
            for famille, actions in groupe:
                boite.append(self._famille(famille, actions, action))
        # L'aide s'écrit en bas du menu, pas dans une infobulle : elle sert aussi au clavier et ne gêne pas le clic.
        self.aide = Gtk.Label(xalign=0, yalign=0, wrap=True, lines=2, width_chars=24, max_width_chars=24 * len(groupes), css_classes=["caption", "dim-label", "aide-menu"])
        corps.append(self.aide)
        self.bulle = Gtk.Popover(child=corps, css_classes=["menu-actions"])
        self.set_popover(self.bulle)
        self.set_create_popup_func(lambda *_: self._relire())

    def _famille(self, famille, actions, action):
        bloc = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["famille", f"famille-{famille}"], accessible_role=Gtk.AccessibleRole.GROUP)
        bloc.update_property([Gtk.AccessibleProperty.LABEL], [FAMILLES[famille]])
        bloc.append(Gtk.Label(label=FAMILLES[famille], xalign=0, css_classes=["titre-famille"]))
        for a in actions:
            ligne = Gtk.Box(spacing=9)
            ligne.append(Gtk.Image(icon_name=a.icone))
            texte = Gtk.Label(label=a.titre, xalign=0, hexpand=True)
            ligne.append(texte)
            if a.touche:
                ligne.append(Gtk.Label(label=a.touche, css_classes=["dim-label", "caption"]))
            b = Gtk.Button(child=ligne, css_classes=["flat"], action_name=action or a.id)
            if action:
                b.set_action_target_value(GLib.Variant("s", a.id))
            b.connect("clicked", lambda *_: self.bulle.popdown())
            b.update_property([Gtk.AccessibleProperty.DESCRIPTION], [a.aide])
            survol, clavier = Gtk.EventControllerMotion(), Gtk.EventControllerFocus()
            survol.connect("enter", lambda *_, a=a: self.aide.set_label(a.aide))
            clavier.connect("enter", lambda *_, a=a: self.aide.set_label(a.aide))
            b.add_controller(survol)
            b.add_controller(clavier)
            bloc.append(b)
            self.boutons[a.id] = (b, texte, a)
        return bloc

    def _relire(self):
        self.aide.set_label("")
        if self.cible:
            self.tete.set_label(self.cible())
        if self.etat:
            for b, texte, a in self.boutons.values():
                titre, possible = self.etat(a)
                texte.set_label(titre or a.titre)
                b.get_child().set_sensitive(possible)
                b.set_can_target(possible)
                b.set_focusable(possible)
