from __future__ import annotations

from gi.repository import Adw, Gio, Gtk

from . import APP_ID, __version__, zoom
from .fenetre import Fenetre
from .plateforme import WINDOWS

CSS = """
/* Des gris distincts séparent les zones ; seules les données restent sur fond blanc. */
.zone-onglets { background: color-mix(in srgb, var(--sidebar-bg-color), var(--view-fg-color) 9%); padding: 6px 8px 0 8px; }
.onglet { background: color-mix(in srgb, var(--sidebar-bg-color), var(--view-fg-color) 3%); border-radius: 9px 9px 0 0; margin-top: 3px; box-shadow: inset 0 -5px 5px -5px rgb(0 0 0 / 22%); }
.onglet:hover { background: color-mix(in srgb, var(--sidebar-bg-color), var(--view-bg-color) 45%); }
.onglet > button { background: none; min-height: 30px; padding: 3px 14px; border-radius: 9px 9px 0 0; font-weight: normal; }
.onglet > button.fermer { min-height: 20px; min-width: 20px; padding: 2px; margin-right: 7px; }
.onglet.actif { background: var(--view-bg-color); margin-top: 0; box-shadow: 0 -1px 4px rgb(0 0 0 / 28%), inset 0 3px 0 0 var(--accent-bg-color); }
.onglet.actif > button { font-weight: bold; padding-top: 6px; }
.zone-filtres { background: color-mix(in srgb, var(--view-bg-color), #f5b81a 16%); padding: 5px 10px; }
.filtre { background: color-mix(in srgb, var(--view-bg-color), #f5b81a 42%); border-radius: 99px; }
.filtre > button { background: none; min-height: 22px; padding: 1px 4px 1px 12px; font-weight: normal; }
.filtre > button.fermer { min-width: 20px; min-height: 20px; padding: 2px; margin-right: 3px; }
.tete-stats { padding: 6px 10px; background: var(--sidebar-bg-color); }
.barre-formule { background: var(--sidebar-bg-color); padding: 7px 6px 7px 6px; }
.barre-formule entry { background-color: var(--view-bg-color); }
.panneau { background: var(--sidebar-bg-color); min-width: 300px; }
.tete-script { padding: 3px 6px 3px 12px; }
.tete-script button { min-height: 26px; padding-top: 2px; padding-bottom: 2px; }
.zone-trace { min-height: 135px; }
.etape-liee { opacity: 0.75; font-style: italic; }
.pied { background: var(--sidebar-bg-color); padding: 2px 6px 2px 9px; }
.zone-croise { background: var(--view-bg-color); border: 1px solid color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 18%); border-radius: 8px; padding: 4px; }
.zone-croise.depot { border-color: var(--accent-bg-color); box-shadow: inset 0 0 0 1px var(--accent-bg-color); }
.champ-croise { background: color-mix(in srgb, var(--view-bg-color), var(--accent-bg-color) 14%); border-radius: 6px; padding: 3px 6px 3px 9px; margin: 2px; }
.champ-croise:hover { background: color-mix(in srgb, var(--view-bg-color), var(--accent-bg-color) 26%); }
.champ-croise.depot-avant { box-shadow: 0 -2px 0 0 var(--accent-bg-color); }
.panneau-croise { background: var(--sidebar-bg-color); min-width: 300px; }
.panneau-croise list { background: transparent; }
.panneau-croise list > row { padding: 0 6px; min-height: 28px; }
.vide-croise { background: var(--view-bg-color); }
.menu-croise button { font-weight: normal; padding: 4px 8px; }
.etapes { background: transparent; }
.etapes > row { background: var(--view-bg-color); margin: 2px 4px; padding: 0 4px; }
.etapes > row.famille-donnees, .etapes > row.famille-lignes, .etapes > row.famille-nettoyer, .etapes > row.famille-calculer, .etapes > row.famille-combiner, .etapes > row.famille-organiser, .etapes > row.famille-modules { box-shadow: inset 4px 0 0 0 var(--famille); }
.etapes > row:hover { background: color-mix(in srgb, var(--view-bg-color), var(--view-fg-color) 6%); }
.etapes > row:selected { background: color-mix(in srgb, var(--view-bg-color), var(--accent-bg-color) 25%); }
.onglet.depot-avant { box-shadow: -3px 0 0 0 var(--accent-bg-color); }
.onglet.depot-apres { box-shadow: 3px 0 0 0 var(--accent-bg-color); }
.filtre-colonne .action-filtre { font-weight: normal; padding: 4px 8px; }
.filtre-colonne listview > row { padding: 3px 4px; }
.filtre-colonne .tout { padding: 2px 4px; }
.etapes > row.depot-avant { box-shadow: 0 -3px 0 0 var(--accent-bg-color); }
.etapes > row.depot-apres { box-shadow: 0 3px 0 0 var(--accent-bg-color); }

/* Une couleur par type d'action, la même dans les menus et dans la liste des étapes. L'intitulé du groupe dit aussi le type. */
.famille-lignes { --famille: var(--accent-blue); }
.famille-nettoyer { --famille: var(--accent-orange); }
.famille-calculer { --famille: var(--accent-green); }
.famille-combiner { --famille: var(--accent-purple); }
.famille-organiser { --famille: var(--accent-pink); }
.famille-voir, .famille-travail { --famille: var(--accent-slate); }
.famille-donnees { --famille: var(--accent-teal); }
.famille-modules { --famille: var(--accent-yellow); }
.menu-modules .famille separator { margin: 4px 6px 4px 10px; background: color-mix(in srgb, transparent, var(--famille) 45%); }
.famille button.retirer { margin-left: 0; padding: 4px 6px; }
.famille button.retirer:not(:hover):not(:focus-visible) image { color: inherit; opacity: 0.55; }
.menu-modules .vide { padding: 2px 10px 4px 10px; }
.etiquette-etat { border-radius: 99px; padding: 1px 8px; font-size: 0.82em; background: color-mix(in srgb, var(--card-bg-color), var(--warning-bg-color) 35%); }
.code-module { font-size: 0.92em; }
.menu-actions > contents { padding: 8px; }
.aide-menu { padding: 0 6px; min-height: 2.8em; }
.cible-menu { padding: 2px 6px; }
.retour-menu { padding: 3px 6px; min-height: 26px; }
.famille { background: color-mix(in srgb, var(--popover-bg-color), var(--famille) 13%); border-radius: 9px; padding: 5px; box-shadow: inset 4px 0 0 0 var(--famille); }
.titre-famille { font-weight: bold; font-size: 0.88em; padding: 2px 8px 3px 10px; color: color-mix(in srgb, var(--famille), var(--popover-fg-color) 45%); }
.famille button { font-weight: normal; padding: 4px 8px; margin-left: 4px; min-height: 24px; }
.famille button image { color: color-mix(in srgb, var(--famille), var(--popover-fg-color) 25%); }
.famille button:hover, .famille button:focus-visible { background: color-mix(in srgb, var(--popover-bg-color), var(--famille) 34%); }
/* Ce que l'on ouvre depuis un menu garde la couleur de l'action : en-tête, boutons, cases, focus. */
.teinte { --accent-bg-color: var(--famille); --accent-color: color-mix(in srgb, var(--famille), var(--window-fg-color) 25%); }
.teinte headerbar { background: color-mix(in srgb, var(--headerbar-bg-color), var(--famille) 24%); }
.barre-formule.teinte, .panneau-croise.teinte { box-shadow: inset 4px 0 0 0 var(--famille); }
.famille button image.pastille { color: white; }
.bandeau { background: color-mix(in srgb, var(--window-bg-color), var(--famille) 13%); border-radius: 12px; padding: 12px; box-shadow: inset 4px 0 0 0 var(--famille); }
.pastille { background: var(--famille); color: white; border-radius: 9px; padding: 8px; -gtk-icon-size: 22px; }
.reglette-zoom { padding: 2px 2px 2px 12px; }
.reglette-zoom button { padding: 4px 8px; min-width: 24px; min-height: 24px; }
.ligne-repetee { padding: 8px; }
.choix-champs { padding: 7px; }
.puce { background: color-mix(in srgb, var(--card-bg-color), var(--accent-bg-color) 20%); border-radius: 99px; padding: 2px 3px 2px 11px; }
.puce:focus-visible { outline: 2px solid var(--accent-color); }
.puce.depot { box-shadow: -3px 0 0 0 var(--accent-bg-color); }
.puce button { min-width: 20px; min-height: 20px; padding: 1px; margin-left: 3px; }
.liste-champs > row { min-height: 26px; padding: 2px 6px; }

.dense > row { min-height: 0; }
.dense > row > box.header { min-height: 36px; }
.pied spinbutton { min-height: 28px; }
.pied button { min-height: 26px; padding-top: 2px; padding-bottom: 2px; }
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
    "win.operation::filtrer": ["<Control>f"], "win.filtre": ["<Control><Shift>f"], "win.formule": ["<Control>equal"],
    "app.zoom-plus": ["<Control>plus", "<Control>KP_Add"], "app.zoom-moins": ["<Control>minus", "<Control>KP_Subtract"], "app.zoom-normal": ["<Control>0", "<Control>KP_0"],
    "win.copier": ["<Control><Shift>c"], "win.nouveau": ["<Control>n"], "win.chercher-colonne": ["<Control>k"], **{f"win.travail-{i}": [f"<Control>{i}"] for i in range(1, 10)}, "app.quitter": ["<Control>q"],
}


# Sans D-Bus, Windows ne peut pas confier un fichier à une fenêtre déjà ouverte.
FLAGS = Gio.ApplicationFlags.HANDLES_OPEN | (Gio.ApplicationFlags.NON_UNIQUE if WINDOWS else Gio.ApplicationFlags.DEFAULT_FLAGS)


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=FLAGS)
        for nom, f in (("apropos", self._apropos), ("quitter", self._quitter), ("zoom-plus", lambda: zoom.changer(1)), ("zoom-moins", lambda: zoom.changer(-1)), ("zoom-normal", lambda: zoom.changer(0))):
            a = Gio.SimpleAction.new(nom, None)
            a.connect("activate", lambda _a, _p, f=f: f())
            self.add_action(a)
        for action, touches in RACCOURCIS.items():
            self.set_accels_for_action(action, touches)

    def do_startup(self):
        Adw.Application.do_startup(self)
        if WINDOWS:
            Gtk.Settings.get_default().props.gtk_font_name = "Adwaita Sans 11"
        zoom.installer(CSS)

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
            application_name="Banquise", application_icon=APP_ID, version=__version__, license_type=Gtk.License.GPL_3_0,
            comments="Tables de données massives, avec Polars, sans écrire de code.",
        ).present(self.props.active_window)
