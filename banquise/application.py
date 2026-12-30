from __future__ import annotations

from gi.repository import Adw, Gdk, Gio, Gtk

from . import APP_ID, __version__
from .fenetre import Fenetre

CSS = """
.tableau .cellule-vide { opacity: 0.4; font-style: italic; }
.tableau header button { padding-top: 4px; padding-bottom: 4px; }
.bouton-plus { border-radius: 0; min-width: 40px; }
"""

RACCOURCIS = {
    "win.ouvrir": ["<Control>o"], "win.enregistrer": ["<Control>s"], "win.exporter": ["<Control>e"],
    "win.annuler": ["<Control>z"], "win.retablir": ["<Control><Shift>z"], "win.executer": ["F5"],
    "win.operation::filtrer": ["<Control>f"], "win.operation::colonne": ["<Control>plus", "<Control>equal"],
    "win.nouveau": ["<Control>n"], "app.quitter": ["<Control>q"],
}


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        for nom, f in (("apropos", self._apropos), ("quitter", self._quitter)):
            a = Gio.SimpleAction.new(nom, None)
            a.connect("activate", lambda _a, _p, f=f: f())
            self.add_action(a)
        for action, touches in RACCOURCIS.items():
            self.set_accels_for_action(action, touches)

    def do_startup(self):
        Adw.Application.do_startup(self)
        style = Gtk.CssProvider()
        style.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def _fenetre(self) -> Fenetre:
        return self.props.active_window or Fenetre(application=self)

    def do_activate(self):
        self._fenetre().present()

    def do_open(self, fichiers, _n, _indice):
        f = self._fenetre()
        f.present()
        for x in fichiers:
            f.ouvrir(x.get_path())

    def _quitter(self):
        for f in self.get_windows():
            f.close()

    def _apropos(self):
        Adw.AboutDialog(
            application_name="Banquise", application_icon=APP_ID, version=__version__,
            comments="Tables de données massives, avec Polars, sans écrire de code.",
        ).present(self.props.active_window)
