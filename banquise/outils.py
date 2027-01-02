"""Fenêtres secondaires : de vraies fenêtres, que l'on déplace et agrandit."""

from __future__ import annotations

from gi.repository import Adw, Gdk, Gtk

from . import config, zoom
from .plateforme import WINDOWS


class FenetreOutil(Adw.Window):
    """Garde sa taille d'une fois à l'autre, selon `cle`. Échap la ferme.

    Une fenêtre `exclusive` met en pause les autres commandes de la fenêtre
    principale, mais la table y reste visible et défile.
    """

    def __init__(self, titre, largeur, hauteur, cle, exclusive=True):
        # Les tailles sont gardées telles qu'à 100 %, et ne dépassent pas l'écran.
        ecrans = [e.get_geometry() for e in Gdk.Display.get_default().get_monitors()]
        bornes = [max((e.width for e in ecrans), default=0) or 1920, max((e.height for e in ecrans), default=0) or 1080]
        taille = [min(zoom.px(t), int(0.95 * b)) for t, b in zip(config.lire("tailles").get(cle) or [largeur, hauteur], bornes, strict=True)]
        super().__init__(title=titre, default_width=taille[0], default_height=taille[1], width_request=360, height_request=300)
        self.cle, self.exclusive, self.parente = cle, exclusive, None
        touches = Gtk.EventControllerKey()
        touches.connect("key-pressed", lambda _c, t, _code, _e: t == Gdk.KEY_Escape and (self.close() or True))
        self.add_controller(touches)
        self.connect("close-request", self._fermeture)
        zoom.suivre_molette(self)

    def ouvrir_sur(self, parente):
        self.parente = parente
        self.set_transient_for(parente)
        self.set_destroy_with_parent(True)
        if self.exclusive:
            parente.verrouiller(self)
        self.present()

    def _fermeture(self, *_):
        # La taille par défaut suit celle que l'utilisateur donne, bords et ombre compris.
        taille = list(self.get_default_size())
        if not self.is_maximized() and min(taille) > 0:
            config.ecrire("tailles", config.lire("tailles") | {self.cle: [round(t / zoom.facteur()) for t in taille]})
        if self.exclusive and self.parente:
            self.parente.deverrouiller(self)
        return False


def teinter(widget, famille: str):
    """Donne à une fenêtre ou à un panneau la couleur de son type d'action, la même que dans les menus."""
    widget.add_css_class("teinte")
    widget.add_css_class(f"famille-{famille}")


def bandeau(icone: str, aide: str) -> Gtk.Box:
    """En-tête coloré : l'icône de l'action, comme dans le menu, et ce qu'elle fait."""
    boite = Gtk.Box(spacing=12, css_classes=["bandeau"])
    boite.append(Gtk.Image(icon_name=icone, valign=Gtk.Align.CENTER, css_classes=["pastille"]))
    boite.append(Gtk.Label(label=aide, xalign=0, wrap=True, hexpand=True))
    return boite


def barre_choix(fenetre, bouton):
    """Barre de titre avec Annuler à gauche et l'action principale à droite."""
    annuler = Gtk.Button(label="Annuler")
    annuler.connect("clicked", lambda *_: fenetre.close())
    barre = Adw.HeaderBar()
    barre.pack_start(annuler)
    barre.pack_end(bouton)
    return barre


def annoncer(widget, texte: str):
    """Dit un texte au lecteur d'écran. Sous Windows, GTK 4.24 plante sur cet appel."""
    if not WINDOWS:
        widget.announce(texte, Gtk.AccessibleAnnouncementPriority.MEDIUM)
