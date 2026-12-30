"""La grille de données, façon tableur."""

from __future__ import annotations

from gi.repository import Gio, GLib, GObject, Gtk, Pango

from . import formats
from .affichage import cellule, numerique
from .operations import libelle_type

MARGE = 600  # pixels remplis d'avance de chaque côté de la partie visible
BORD = 6  # pixels laissés au redimensionnement, de chaque côté d'un titre


class _Ligne(GObject.Object):
    def __init__(self, valeurs):
        super().__init__()
        self.valeurs = valeurs


def _classe(widget, nom, active):
    (widget.add_css_class if active else widget.remove_css_class)(nom)


class Tableau(Gtk.ScrolledWindow):
    """`sur_double_clic(colonne, type, valeur)` ; `menu(colonne, type)` donne le menu d'en-tête.

    Tant que `capture` contient une fonction, un clic sur un titre l'appelle avec
    le nom de la colonne au lieu d'ouvrir le menu.
    """

    def __init__(self, sur_double_clic=None, menu=None):
        super().__init__(vexpand=True, hexpand=True, overlay_scrolling=False, css_classes=["grille"])
        self.sur_double_clic, self.menu = sur_double_clic, menu
        self.colonnes: list = []
        self.specs: list = []  # (nom, type, format) de chaque colonne montrée
        self.lignes: list = []
        self.objets: list[_Ligne] = []  # les éléments du modèle, dans l'ordre
        self.liees: set[Gtk.Label] = set()  # cases qui montrent une valeur en ce moment
        self.viser: str | None = None  # colonne à rendre visible au prochain affichage
        self.capture = None
        self.modele = Gio.ListStore(item_type=_Ligne)
        self.vue = Gtk.ColumnView(
            model=Gtk.NoSelection(model=self.modele), show_row_separators=True, show_column_separators=True, reorderable=False
        )
        self.vue.add_css_class("data-table")
        self.vue.add_css_class("tableau")
        geste = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        geste.connect("pressed", self._clic_titre)
        self.vue.add_controller(geste)
        geste = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        geste.connect("pressed", self._clic)
        self.vue.add_controller(geste)
        self.fabriques: list = []  # contenu de chaque colonne, posé seulement près de l'écran
        self.attente = 0
        for signal in ("value-changed", "changed"):
            self.get_hadjustment().connect(signal, self._prevoir)
        self.set_child(self.vue)

    def capturer(self, fonction):
        """Active ou arrête (None) le choix de colonnes par clic sur leur titre."""
        self.capture = fonction
        _classe(self.vue, "choix-colonne", fonction is not None)

    def montrer(self, colonnes: list, lignes: list, codes: dict | None = None):
        """`codes` associe un nom de colonne à son format d'affichage."""
        codes = codes or {}
        specs = [(nom, dtype, codes.get(nom, "")) for nom, dtype in colonnes]
        meme = [s[:2] for s in specs] == [s[:2] for s in self.specs]
        garder = len(specs)
        if not meme:
            # Les colonnes identiques du début restent, avec leur largeur.
            garder = 0
            while garder < min(len(specs), len(self.specs)) and specs[garder] == self.specs[garder]:
                garder += 1
            if garder * 2 < max(len(specs), len(self.specs)):
                self.modele.remove_all()
                self.objets.clear()
            montrees = self.vue.get_columns()
            while montrees.get_n_items() > garder + 1:
                self.vue.remove_column(montrees.get_item(montrees.get_n_items() - 1))
            if not montrees.get_n_items():
                self.vue.append_column(self._numeros())
            del self.fabriques[garder:]
        self.colonnes = [list(c) for c in colonnes]
        self._changer_lignes(lignes)
        if meme:
            for i, spec in enumerate(specs):
                if spec != self.specs[i]:
                    self.vue.remove_column(self.vue.get_columns().get_item(i + 1))
                    colonne, self.fabriques[i] = self._colonne(i, *spec, lignes)
                    self.vue.insert_column(i + 1, colonne)
        for i in range(garder, len(specs)):
            colonne, fabrique = self._colonne(i, *specs[i], lignes)
            self.fabriques.append(fabrique)
            self.vue.append_column(colonne)
        if not specs and self.vue.get_columns().get_n_items():
            self.vue.remove_column(self.vue.get_columns().get_item(0))
        self.specs = specs
        self._remplir_visibles()
        if self.viser:
            nom, self.viser = self.viser, None
            self.essais = 60
            GLib.timeout_add(50, self._rendre_visible, nom)

    def _changer_lignes(self, lignes):
        """Remplace le contenu des lignes déjà construites : les refaire est lent quand il y a beaucoup de colonnes."""
        if lignes is self.lignes and self.modele.get_n_items() == len(lignes):
            return
        self.lignes = lignes
        n = self.modele.get_n_items()
        communes = min(n, len(lignes))
        for ligne, valeurs in zip(self.objets, lignes, strict=False):
            ligne.valeurs = valeurs
        nouvelles = [_Ligne(x) for x in lignes[communes:]]
        self.objets[communes:] = nouvelles
        self.modele.splice(communes, n - communes, nouvelles)
        for label in list(self.liees):
            item, i, montrer = label.case
            if item.get_item() and i < len(self.colonnes):
                montrer(label, item)

    def _prevoir(self, *_):
        if not self.attente:
            self.attente = GLib.idle_add(self._remplir_visibles, priority=GLib.PRIORITY_HIGH_IDLE)

    def _remplir_visibles(self):
        """Une table peut avoir des centaines de colonnes : GTK ne remplit que celles proches de l'écran."""
        self.attente = 0
        h = self.get_hadjustment()
        debut, fin = h.get_value() - MARGE, h.get_value() + max(h.get_page_size(), 1200) + MARGE
        colonnes = list(self.vue.get_columns())
        x = 60  # largeur approximative des numéros de ligne
        for colonne, fabrique in zip(colonnes[1:], self.fabriques, strict=False):
            largeur = colonne.get_fixed_width()
            voulue = fabrique if x + largeur > debut and x < fin else None
            if colonne.get_factory() is not voulue:
                colonne.set_factory(voulue)
            x += largeur
        return GLib.SOURCE_REMOVE

    def _rendre_visible(self, nom):
        """Fait défiler jusqu'à une colonne, une fois que GTK a mesuré les nouvelles largeurs."""
        self.essais -= 1
        noms, h = [c[0] for c in self.colonnes], self.get_hadjustment()
        if nom not in noms or self.essais < 0:
            return GLib.SOURCE_REMOVE
        largeurs = [c.get_fixed_width() for c in list(self.vue.get_columns())[1:]]
        if h.get_upper() < sum(largeurs):
            return GLib.SOURCE_CONTINUE
        i = noms.index(nom)
        debut = h.get_upper() - sum(largeurs[i:])
        h.clamp_page(debut, debut + largeurs[i])
        return GLib.SOURCE_REMOVE

    def _numeros(self):
        f = Gtk.SignalListItemFactory()

        def habiller(label, item):
            # La case n'a de parent sûr qu'une fois affichée : avant, GTK la construit encore.
            if label.get_mapped():
                case = label.get_parent()
                case.add_css_class("numero")
                _classe(case.get_parent(), "paire", item.get_position() % 2)

        def preparer(_, item):
            label = Gtk.Label(xalign=1, css_classes=["dim-label", "numeric"])
            label.connect_after("map", habiller, item)
            item.set_child(label)

        def lier(_, item):
            item.get_child().set_label(str(item.get_position() + 1))
            habiller(item.get_child(), item)

        f.connect("setup", preparer)
        f.connect("bind", lier)
        return Gtk.ColumnViewColumn(title="", factory=f)

    def _colonne(self, i, nom, dtype, code, lignes):
        droite = numerique(dtype)
        formateur = formats.compiler(code, dtype) if code else None
        f = Gtk.SignalListItemFactory()

        def texte_de(v):
            return (cellule(v, dtype), False) if v is None or not formateur else formateur(v)

        def preparer(_, item):
            label = Gtk.Label(xalign=1 if droite else 0, ellipsize=Pango.EllipsizeMode.END, single_line_mode=True)
            if droite:
                label.add_css_class("numeric")
            label.case = (item, i, remplir)
            item.set_child(label)

        def remplir(label, item):
            v = item.get_item().valeurs[i]
            texte, rouge = texte_de(v)
            label.set_label(texte)
            exact = cellule(v, dtype)
            label.set_tooltip_text(exact if len(texte) > 30 or (formateur and exact != texte) else None)
            _classe(label, "cellule-vide", v is None)
            _classe(label, "negatif", rouge)

        def lier(_, item):
            remplir(item.get_child(), item)
            self.liees.add(item.get_child())

        def demonter(_, item):
            if item.get_child():
                item.get_child().case = None

        f.connect("setup", preparer)
        f.connect("bind", lier)
        f.connect("unbind", lambda _, item: self.liees.discard(item.get_child()))
        f.connect("teardown", demonter)
        colonne = Gtk.ColumnViewColumn(title=f"{nom}\n{libelle_type(dtype)}", resizable=True)
        plus_long = max([len(nom), 8, *(len(texte_de(x[i])[0]) for x in lignes[:50])])
        colonne.set_fixed_width(min(plus_long, 40) * 9 + 28)
        if self.menu:
            colonne.set_header_menu(self.menu(nom, dtype))
        return colonne, f

    def titre_en(self, x, y) -> int | None:
        """Indice de la colonne dont le titre est sous ce point, bords exclus."""
        w = self.vue.pick(x, y, Gtk.PickFlags.DEFAULT)
        entete = self.vue.get_first_child()
        while w and w.get_parent() is not entete:
            w = w.get_parent()
            if w is self.vue:
                return None
        if not w:
            return None
        _, bornes = w.compute_bounds(self.vue)
        if not bornes.get_x() + BORD <= x <= bornes.get_x() + bornes.get_width() - BORD:
            return None
        i = -1  # la première colonne porte les numéros de ligne
        while (w := w.get_prev_sibling()):
            i += 1
        return i if 0 <= i < len(self.colonnes) else None

    def _clic_titre(self, geste, _n, x, y):
        if not self.capture:
            return
        i = self.titre_en(x, y)
        if i is not None:
            geste.set_state(Gtk.EventSequenceState.CLAIMED)
            self.capture(self.colonnes[i][0])

    def _clic(self, _geste, n, x, y):
        if n != 2 or not self.sur_double_clic:
            return
        w = self.vue.pick(x, y, Gtk.PickFlags.DEFAULT)
        if w and not isinstance(w, Gtk.Label):
            w = w.get_first_child()  # la marge de la case, autour du texte
        case = getattr(w, "case", None)
        if case and case[0].get_item():
            item, i, _ = case
            nom, dtype = self.colonnes[i]
            self.sur_double_clic(nom, dtype, item.get_item().valeurs[i])
