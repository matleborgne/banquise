from __future__ import annotations

from gi.repository import Adw, Gdk, Gio, Gtk

from . import APP_ID, __version__
from .fenetre import Fenetre

CSS = """
/* Des gris distincts séparent les zones ; seules les données restent sur fond blanc. */
.zone-onglets { background: var(--sidebar-bg-color); padding: 4px 6px; }
.barre-formule { background: var(--sidebar-bg-color); padding: 2px 6px 8px 6px; }
.barre-formule entry { background-color: var(--view-bg-color); }
.panneau { background: var(--sidebar-bg-color); }
.pied { background: var(--sidebar-bg-color); padding: 2px 6px 2px 9px; }
.etapes { background: transparent; }
.etapes > row { background: var(--view-bg-color); margin: 2px 4px; padding: 0 4px; }
.etapes > row:hover { background: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 6%); }
.etapes > row:selected { background: color-mix(in srgb, var(--view-bg-color), var(--accent-bg-color) 25%); }
.etapes > row.depot-avant { box-shadow: 0 -3px 0 0 var(--accent-bg-color); }
.etapes > row.depot-apres { box-shadow: 0 3px 0 0 var(--accent-bg-color); }

.tableau > header, .tableau > header > button {
  background: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 11%);
  color: var(--view-fg-color);
}
columnview.tableau > header > button label { color: var(--view-fg-color); opacity: 0.85; }
.tableau > header > button { padding-top: 4px; padding-bottom: 4px; font-weight: 600; }
.tableau > header > button:hover { background: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 17%); }
.tableau.choix-colonne > header > button { background: color-mix(in srgb, var(--view-bg-color), var(--accent-bg-color) 22%); }
.tableau.choix-colonne > header > button:hover { background: color-mix(in srgb, var(--view-bg-color), var(--accent-bg-color) 42%); }
.tableau row.paire { background: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 5%); }
.tableau .numero { background: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 7%); }
.tableau .cellule-vide { opacity: 0.45; font-style: italic; }
.tableau .negatif { color: var(--error-color); }
.bouton-plus { border-radius: 0; min-width: 40px; }
.titre-colonne { padding: 2px 8px; min-height: 22px; font-weight: normal; }

scrolledwindow > scrollbar { background-color: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 7%); }
scrolledwindow > scrollbar > range > trough > slider { background-color: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 50%); }
scrolledwindow > scrollbar > range > trough > slider:hover { background-color: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 68%); }
.grille > scrollbar.vertical > range > trough > slider { min-width: 14px; min-height: 48px; }
.grille > scrollbar.horizontal > range > trough > slider { min-height: 14px; min-width: 48px; }
"""

RACCOURCIS = {
    "win.ouvrir": ["<Control>o"], "win.enregistrer": ["<Control>s"], "win.exporter": ["<Control>e"],
    "win.annuler": ["<Control>z"], "win.retablir": ["<Control><Shift>z"], "win.executer": ["F5"],
    "win.operation::filtrer": ["<Control>f"], "win.formule": ["<Control>plus", "<Control>equal"],
    "win.copier": ["<Control><Shift>c"], "win.nouveau": ["<Control>n"], "app.quitter": ["<Control>q"],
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
