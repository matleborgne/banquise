"""Menus en couleur : les boutons du haut de la fenêtre et le clic droit."""

from __future__ import annotations

from gi.repository import Gdk, GLib, Gtk

from .actions import FAMILLES, Entree, Menu


def bloc(famille: str, titre: str = "") -> Gtk.Box:
    """Un groupe d'actions, avec sa couleur et son intitulé."""
    titre = titre or FAMILLES[famille]
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["famille", f"famille-{famille}"], accessible_role=Gtk.AccessibleRole.GROUP)
    b.update_property([Gtk.AccessibleProperty.LABEL], [titre])
    b.append(Gtk.Label(label=titre, xalign=0, css_classes=["titre-famille"]))
    return b


def suivre_fleches(bulle, gauche=None):
    """Haut et bas passent d'une action à l'autre ; `gauche()` revient au menu d'avant."""
    sens = {Gdk.KEY_Up: Gtk.DirectionType.UP, Gdk.KEY_Down: Gtk.DirectionType.DOWN, Gdk.KEY_Left: Gtk.DirectionType.LEFT, Gdk.KEY_Right: Gtk.DirectionType.RIGHT}

    def touche(_c, t, _code, _etat):
        if t not in sens:
            return False
        if t == Gdk.KEY_Left and gauche and gauche():
            return True
        bulle.get_child().child_focus(sens[t])
        bulle.set_focus_visible(True) if hasattr(bulle, "set_focus_visible") else bulle.get_root().set_focus_visible(True)
        return True

    c = Gtk.EventControllerKey()
    c.connect("key-pressed", touche)
    bulle.add_controller(c)


class MenuContextuel(Gtk.Popover):
    """Affiche un `Menu`. Un autre menu s'ouvre à la même place, avec un bouton pour revenir."""

    def __init__(self, menu: Menu, **kw):
        super().__init__(css_classes=["menu-actions", "menu-contextuel"], **kw)
        self.pile = Gtk.Stack(vhomogeneous=False, hhomogeneous=False, interpolate_size=True, transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=120)
        self.set_child(self.pile)
        self.pages: list[Gtk.Widget] = []
        self.boutons: dict[str, Gtk.Button] = {}  # ceux du menu que l'on voit, par titre
        self._entrer(menu)
        suivre_fleches(self, self.revenir)

    def _entrer(self, menu):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.START)
        page.menu, page.boutons = menu, {}
        titre = Gtk.Label(label=menu.titre, xalign=0, ellipsize=3, max_width_chars=40, css_classes=["heading"])
        retour = None
        if self.pages:
            tete = Gtk.Box(spacing=8)
            tete.append(Gtk.Image(icon_name="go-previous-symbolic"))
            tete.append(titre)
            retour = Gtk.Button(child=tete, css_classes=["flat", "retour-menu"])
            retour.connect("clicked", lambda *_: self.revenir())
            page.append(retour)
        else:
            titre.add_css_class("cible-menu")
            page.append(titre)
        colonnes = Gtk.Box(spacing=6)
        page.append(colonnes)
        for groupe in menu.groupes:
            boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
            colonnes.append(boite)
            for famille, entrees, *intitule in groupe:
                b = bloc(famille, *intitule)
                for e in entrees:
                    b.append(self._ligne(e, page))
                boite.append(b)
        if menu.pied:
            bas = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["famille", "famille-voir"])
            for e in menu.pied:
                bas.append(self._ligne(e, page))
            page.append(bas)
        self.pages.append(page)
        self.pile.add_child(page)
        self._montrer(page)
        if retour:
            next(iter(page.boutons.values())).grab_focus()

    def _montrer(self, page):
        self.pile.set_visible_child(page)
        self.boutons = page.boutons

    def revenir(self) -> bool:
        if len(self.pages) < 2:
            return False
        ancienne = self.pages.pop()
        self._montrer(self.pages[-1])
        ancienne.origine.grab_focus()
        self.pile.remove(ancienne)
        return True

    def _ligne(self, e: Entree, page) -> Gtk.Button:
        ligne = Gtk.Box(spacing=9)
        ligne.append(Gtk.Image(icon_name=e.icone))
        textes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        textes.append(Gtk.Label(label=e.titre, xalign=0) if len(e.titre) <= 44 else Gtk.Label(label=e.titre, xalign=0, ellipsize=3, width_chars=40))
        if e.detail:
            textes.append(Gtk.Label(label=e.detail, xalign=0, css_classes=["dim-label", "caption"]))
        ligne.append(textes)
        b = Gtk.Button(child=ligne, css_classes=["flat"])
        if e.sous:
            ligne.append(Gtk.Image(icon_name="go-next-symbolic"))
            b.connect("clicked", lambda *_: self._descendre(e.sous, b))
        elif e.faire:
            b.connect("clicked", lambda *_: (self.popdown(), e.faire()))
        else:
            b.set_action_name(e.action)
            b.set_action_target_value(GLib.Variant("(ss)", e.cible))
            b.connect("clicked", lambda *_: self.popdown())
        page.boutons[e.titre] = b
        return b

    def _descendre(self, menu, bouton):
        self._entrer(menu)
        self.pages[-1].origine = bouton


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
        suivre_fleches(self.bulle)
        self.set_popover(self.bulle)
        self.set_create_popup_func(lambda *_: self._relire())

    def _famille(self, famille, actions, action):
        b_famille = bloc(famille)
        for a in actions:
            ligne = Gtk.Box(spacing=9)
            ligne.append(Gtk.Image(icon_name=a.icone))
            texte = Gtk.Label(label=a.titre, xalign=0, hexpand=True)
            ligne.append(texte)
            if a.touche:
                ligne.append(Gtk.Label(label=a.touche, css_classes=["dim-label", "caption"]))
            directe = a.id.startswith("win.")
            b = Gtk.Button(child=ligne, css_classes=["flat"], action_name=a.id if directe else action)
            if not directe:
                b.set_action_target_value(GLib.Variant("s", a.id))
            b.connect("clicked", lambda *_: self.bulle.popdown())
            b.update_property([Gtk.AccessibleProperty.DESCRIPTION], [a.aide])
            survol, clavier = Gtk.EventControllerMotion(), Gtk.EventControllerFocus()
            survol.connect("enter", lambda *_, a=a: self.aide.set_label(a.aide))
            clavier.connect("enter", lambda *_, a=a: self.aide.set_label(a.aide))
            b.add_controller(survol)
            b.add_controller(clavier)
            b_famille.append(b)
            self.boutons[a.id] = (b, texte, a)
        return b_famille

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
