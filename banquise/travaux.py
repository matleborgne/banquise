"""Types de travail : le traitement de données, l'assemblage de fichiers, et les vues qu'ajoutent des modules.

Chaque travail a sa vue, avec sa propre barre de titre. Un même bouton, en haut à gauche, passe de l'un à l'autre
sans rien fermer : chacun se retrouve comme on l'a laissé.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Adw, GLib, Gtk

from .menus import suivre_fleches
from .outils import teinter


@dataclass(frozen=True)
class Travail:
    """`fabrique(fenetre, barre)` rend la vue, à la première ouverture ; elle ajoute ses boutons à `barre`.

    Une vue peut avoir `etat()`, une phrase courte montrée dans le menu, `fermer()`, appelée quand elle disparaît,
    et `montree()`, appelée chaque fois qu'on y revient.
    """

    ident: str
    titre: str
    icone: str
    aide: str
    famille: str
    fabrique: Callable


class Travaux(Gtk.Stack):
    def __init__(self, fenetre, sur_changement):
        super().__init__(hhomogeneous=False, vhomogeneous=False, transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        self.fenetre, self.sur_changement = fenetre, sur_changement
        self.connus: dict[str, Travail] = {}
        self.vues: dict[str, Gtk.Widget] = {}
        self.boutons: dict[str, Gtk.MenuButton] = {}
        self.etroit = False
        self.courant: str | None = None

    def ajouter(self, travail: Travail):
        if travail.ident in self.connus:
            self.retirer(travail.ident)
        self.connus[travail.ident] = travail

    def retirer(self, ident: str):
        if self.courant == ident:
            self.montrer(next(iter(self.connus)))
        self.connus.pop(ident, None)
        self.boutons.pop(ident, None)
        if vue := self.vues.pop(ident, None):
            _appeler(vue, "fermer")
            self.remove(self.get_child_by_name(ident))

    def montrer(self, ident: str):
        if ident not in self.connus or ident == self.courant:
            return
        if ident not in self.vues:
            self._creer(self.connus[ident])
        self.courant = ident
        self.set_visible_child_name(ident)
        self.sur_changement()
        _appeler(self.vues[ident], "montree")

    def _creer(self, t: Travail):
        barre = Adw.HeaderBar(title_widget=Adw.WindowTitle(title=t.titre))
        self.boutons[t.ident] = bouton = self._bouton(t)
        barre.pack_start(bouton)
        vue = self.vues[t.ident] = t.fabrique(self.fenetre, barre)
        page = Adw.ToolbarView(content=vue)
        page.add_top_bar(barre)
        if t.famille != "travail":  # le traitement de données garde la couleur habituelle
            teinter(page, t.famille)
        self.add_named(page, t.ident)

    def fermer(self):
        for vue in self.vues.values():
            _appeler(vue, "fermer")

    def serrer(self, etroit: bool):
        """Dans une fenêtre étroite, le bouton ne garde que son icône."""
        self.etroit = etroit
        for b in self.boutons.values():
            b.nom.set_visible(not etroit)

    def verrouiller(self, libre: bool):
        for b in self.boutons.values():
            b.set_sensitive(libre)

    # -- bouton ---------------------------------------------------------------

    def _bouton(self, t: Travail) -> Gtk.MenuButton:
        contenu = Gtk.Box(spacing=7)
        contenu.append(Gtk.Image(icon_name=t.icone))
        nom = Gtk.Label(label=t.titre, visible=not self.etroit)
        contenu.append(nom)
        b = Gtk.MenuButton(child=contenu, always_show_arrow=True, css_classes=["bascule", f"famille-{t.famille}"], tooltip_text="Passer à un autre type de travail. Rien n'est fermé.")
        b.update_property([Gtk.AccessibleProperty.LABEL], [f"Type de travail : {t.titre}"])
        b.nom = nom
        b.bulle = Gtk.Popover(css_classes=["menu-actions"])
        b.set_popover(b.bulle)
        suivre_fleches(b.bulle)
        b.set_create_popup_func(lambda *_: self._remplir(b.bulle))
        return b

    def _remplir(self, bulle):
        corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        corps.append(Gtk.Label(label="Que voulez-vous faire ?", xalign=0, css_classes=["heading", "cible-menu"]))
        for i, t in enumerate(self.connus.values(), 1):
            ligne = Gtk.Box(spacing=11)
            ligne.append(Gtk.Image(icon_name=t.icone, pixel_size=20, valign=Gtk.Align.CENTER, css_classes=["pastille"]))
            textes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
            textes.append(Gtk.Label(label=t.titre, xalign=0, css_classes=["heading"]))
            etat = _appeler(self.vues.get(t.ident), "etat") or t.aide
            textes.append(Gtk.Label(label=etat, xalign=0, wrap=True, max_width_chars=42, css_classes=["caption", "dim-label"]))
            ligne.append(textes)
            if i <= 9:
                ligne.append(Gtk.Label(label=f"Ctrl+{i}", css_classes=["dim-label", "caption"]))
            ligne.append(Gtk.Image(icon_name="object-select-symbolic", opacity=1 if t.ident == self.courant else 0))
            b = Gtk.Button(child=ligne, css_classes=["flat"], action_name="win.travail", action_target=GLib.Variant("s", t.ident))
            b.connect("clicked", lambda *_: bulle.popdown())
            boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["famille", f"famille-{t.famille}"])
            boite.append(b)
            corps.append(boite)
        bulle.set_child(corps)


def _appeler(vue, nom):
    f = getattr(vue, nom, None) if vue is not None else None
    return f() if callable(f) else None
