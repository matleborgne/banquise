"""La grille de données, façon tableur."""

from __future__ import annotations

from gi.repository import Gio, GObject, Gtk, Pango

from .affichage import cellule, numerique
from .operations import libelle_type


class _Ligne(GObject.Object):
    def __init__(self, valeurs):
        super().__init__()
        self.valeurs = valeurs


class Tableau(Gtk.ScrolledWindow):
    """`sur_double_clic(colonne, type, valeur)` ; `menu(colonne)` donne le menu d'en-tête."""

    def __init__(self, sur_double_clic=None, menu=None):
        super().__init__(vexpand=True, hexpand=True)
        self.sur_double_clic, self.menu = sur_double_clic, menu
        self.colonnes: list = []
        self.modele = Gio.ListStore(item_type=_Ligne)
        self.vue = Gtk.ColumnView(
            model=Gtk.NoSelection(model=self.modele), show_row_separators=True, show_column_separators=True, reorderable=False
        )
        self.vue.add_css_class("data-table")
        self.vue.add_css_class("tableau")
        self.set_child(self.vue)

    def montrer(self, colonnes: list, lignes: list):
        if colonnes != self.colonnes:
            self.modele.remove_all()
            anciennes = self.vue.get_columns()
            while anciennes.get_n_items():
                self.vue.remove_column(anciennes.get_item(0))
            self.vue.append_column(self._numeros())
            for i, (nom, dtype) in enumerate(colonnes):
                self.vue.append_column(self._colonne(i, nom, dtype, lignes))
            self.colonnes = [list(c) for c in colonnes]
        self.modele.splice(0, self.modele.get_n_items(), [_Ligne(x) for x in lignes])

    def _numeros(self):
        f = Gtk.SignalListItemFactory()
        f.connect("setup", lambda _, item: item.set_child(Gtk.Label(xalign=1, css_classes=["dim-label", "numeric"])))
        f.connect("bind", lambda _, item: item.get_child().set_label(str(item.get_position() + 1)))
        return Gtk.ColumnViewColumn(title="", factory=f)

    def _colonne(self, i, nom, dtype, lignes):
        droite = numerique(dtype)
        f = Gtk.SignalListItemFactory()

        def preparer(_, item):
            label = Gtk.Label(xalign=1 if droite else 0, ellipsize=Pango.EllipsizeMode.END, single_line_mode=True)
            if droite:
                label.add_css_class("numeric")
            if self.sur_double_clic:
                geste = Gtk.GestureClick(button=1)
                geste.connect("pressed", self._clic, item, i)
                label.add_controller(geste)
            item.set_child(label)

        def lier(_, item):
            v, label = item.get_item().valeurs[i], item.get_child()
            texte = cellule(v, dtype)
            label.set_label(texte)
            label.set_tooltip_text(texte if len(texte) > 30 else None)
            (label.add_css_class if v is None else label.remove_css_class)("cellule-vide")

        f.connect("setup", preparer)
        f.connect("bind", lier)
        colonne = Gtk.ColumnViewColumn(title=f"{nom}\n{libelle_type(dtype)}", factory=f, resizable=True)
        plus_long = max([len(nom), 8, *(len(cellule(x[i], dtype)) for x in lignes[:50])])
        colonne.set_fixed_width(min(plus_long, 40) * 9 + 28)
        if self.menu:
            colonne.set_header_menu(self.menu(nom))
        return colonne

    def _clic(self, _geste, n, _x, _y, item, i):
        if n == 2 and item.get_item():
            nom, dtype = self.colonnes[i]
            self.sur_double_clic(nom, dtype, item.get_item().valeurs[i])
