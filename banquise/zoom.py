"""Zoom : agrandit ou réduit l'interface et les données d'un même facteur, pour s'adapter à l'écran.

Les textes suivent la résolution donnée à GTK. Les espaces, les icônes et les boutons sont en pixels dans les feuilles
de style : elles sont relues ici, puis posées à la bonne échelle. Ce qui est dessiné ou mesuré dans le code passe par `px`.
"""

from __future__ import annotations

import re

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import config

NIVEAUX = [70, 80, 90, 100, 110, 125, 150, 175, 200]
STYLES = "/org/gnome/Adwaita/styles/"
# Propriétés reprises de la feuille de GNOME. Une famille l'est en entier : sinon, une règle générale l'emporterait sur un cas particulier.
TAILLES = re.compile(r"(min-|padding|margin|border|outline|background|box-shadow|filter|transform|font-size|-gtk-icon-(size|shadow|source))")

_niveau = 100
_css = _gnome = ""
_styles: list[Gtk.CssProvider] = []
_dpi = 0
_suivis: list = []


def facteur() -> float:
    return _niveau / 100


def px(n: float) -> int:
    """Une taille en pixels, à l'échelle du zoom."""
    return round(n * facteur())


def niveau() -> int:
    return _niveau


def voisin(actuel: int, sens: int) -> int:
    """Le niveau suivant ou précédent, ou le même au bout de l'échelle."""
    suite = [n for n in NIVEAUX if (n > actuel if sens > 0 else n < actuel)]
    return actuel if not suite else min(suite) if sens > 0 else max(suite)


# -- feuilles de style --


def agrandir(css: str, z: float) -> str:
    """Multiplie les tailles en pixels. Un trait fin le reste, et rien ne disparaît."""

    def taille(m):
        v = float(m[1])
        if abs(v) <= 1:
            n = v if z < 1.5 else v * round(z)
        else:
            n = round(v * z) or (1 if v > 0 else -1)
        return f"{n:g}px"

    return re.sub(r"(?<![\w.#-])(-?\d*\.?\d+)px\b", taille, css)


def extraire_tailles(css: str, variables: set[str] | None = None) -> str:
    """Les seules règles de taille d'une feuille, dans le même ordre : les couleurs restent celles du système."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    if variables is None:  # celles qui contiennent une taille, et non une couleur
        variables = set(re.findall(r"(?<![\w-])(--[\w-]+)\s*:[^;{}]*\dpx", css))
    sortie, i = [], 0
    while m := re.compile(r"[{};]").search(css, i):
        if m[0] != "{":  # @import, @define-color
            i = m.end()
            continue
        titre, debut, fond, j = css[i : m.start()].strip(), m.end(), 1, m.end()
        while fond and (n := re.compile(r"[{}]").search(css, j)):
            fond, j = fond + (1 if n[0] == "{" else -1), n.end()
        dedans, i = css[debut : j - 1], j
        if titre.startswith("@media"):
            garde = extraire_tailles(dedans, variables)
        elif titre.startswith("@"):
            continue
        else:
            garde = " ".join(f"{d};" for x in re.split(r";(?![^(]*\))", dedans) if TAILLES.match(d := x.strip()) or d.split(":")[0].strip() in variables)
        if garde:
            sortie.append(f"{titre} {{ {garde} }}")
    return "\n".join(sortie)


def _feuille_gnome() -> str:
    for nom in ("gtk.css", "base.css"):
        try:
            css = Gio.resources_lookup_data(STYLES + nom, Gio.ResourceLookupFlags.NONE).get_data().decode()
        except GLib.Error:
            continue
        return extraire_tailles(re.sub(r'url\("(?!\w+:)', f'url("resource://{STYLES}', css))
    return ""


# -- appliquer --


def installer(css: str):
    """Pose la feuille de l'application, au niveau gardé la dernière fois."""
    global _css, _dpi, _niveau
    _css, _dpi = css, Gtk.Settings.get_default().props.gtk_xft_dpi
    Adw.StyleManager.get_default()
    garde = config.lire("zoom")
    _niveau = garde if garde in NIVEAUX else 100
    _appliquer()


def _appliquer():
    global _gnome
    ecran, z = Gdk.Display.get_default(), facteur()
    for s in _styles:
        Gtk.StyleContext.remove_provider_for_display(ecran, s)
    _styles.clear()
    feuilles = [(agrandir(_css, z), Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)]
    if z != 1:
        _gnome = _gnome or _feuille_gnome()
        feuilles.append((agrandir(_gnome, z), Gtk.STYLE_PROVIDER_PRIORITY_THEME + 1))
    for css, priorite in feuilles:
        s = Gtk.CssProvider()
        s.load_from_string(css)
        Gtk.StyleContext.add_provider_for_display(ecran, s, priorite)
        _styles.append(s)
    reglages = Gtk.Settings.get_default()
    if z != 1 or reglages.props.gtk_xft_dpi != _dpi:
        reglages.props.gtk_xft_dpi = round((_dpi if _dpi > 0 else 96 * 1024) * z)


def regler(n: int):
    global _niveau
    if n == _niveau or n not in NIVEAUX:
        return
    _niveau = n
    config.ecrire("zoom", n)
    _appliquer()
    for f in _suivis:
        f()


def changer(sens: int):
    """Un cran de plus ou de moins ; 0 revient à 100 %."""
    regler(voisin(_niveau, sens) if sens else 100)


def suivre_molette(fenetre: Gtk.Window):
    """Ctrl et la molette règlent le zoom, partout dans la fenêtre."""
    c = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL, propagation_phase=Gtk.PropagationPhase.CAPTURE)
    cumul = [0.0]

    def tourner(c, _dx, dy):
        if not c.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            cumul[0] = 0.0
            return False
        # Un pavé tactile envoie beaucoup de petits mouvements : ils s'ajoutent jusqu'à faire un cran.
        cumul[0] += dy if c.get_unit() == Gdk.ScrollUnit.WHEEL else dy / 40
        if abs(cumul[0]) >= 1:
            changer(-1 if cumul[0] > 0 else 1)
            cumul[0] = 0.0
        return True

    c.connect("scroll", tourner)
    fenetre.add_controller(c)


def reglette() -> Gtk.Widget:
    """« − 100 % + », pour le menu principal."""
    boite = Gtk.Box(spacing=6, css_classes=["reglette-zoom"])
    boite.append(Gtk.Label(label="Zoom", xalign=0, hexpand=True))
    moins, valeur, plus = (Gtk.Button(action_name=f"app.zoom-{a}", css_classes=["flat", *c]) for a, c in (("moins", ["circular"]), ("normal", []), ("plus", ["circular"])))
    moins.set_icon_name("list-remove-symbolic")
    plus.set_icon_name("list-add-symbolic")
    for b, texte in ((moins, "Réduire (Ctrl+-)"), (valeur, "Revenir à 100 % (Ctrl+0)"), (plus, "Agrandir (Ctrl++)")):
        b.set_tooltip_text(texte)
        b.update_property([Gtk.AccessibleProperty.LABEL], [texte])
        boite.append(b)

    def montrer():
        valeur.set_label(f"{_niveau} %")

    montrer()
    _suivis.append(montrer)
    boite.connect("destroy", lambda *_: montrer in _suivis and _suivis.remove(montrer))
    return boite
