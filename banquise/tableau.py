"""La grille de données, façon tableur.

Elle est dessinée directement, sans un widget par case : seules les cases à
l'écran coûtent du temps, quel que soit le nombre de lignes et de colonnes.
"""

from __future__ import annotations

from bisect import bisect_right

from gi.repository import Adw, Gdk, GLib, GObject, Graphene, Gtk, Pango

from . import formats
from .affichage import cellule, numerique
from .operations import libelle_type

BORD = 5  # pixels de chaque côté d'un bord de colonne, pour le redimensionner
MARGE = 7  # entre le bord d'une case et son texte
BLOC = 32  # lignes dessinées et gardées en mémoire ensemble
LARGEUR_MAX = 340  # largeur proposée d'office


def _melange(a: Gdk.RGBA, b: Gdk.RGBA, part: float) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.red, c.green, c.blue = (getattr(a, x) * (1 - part) + getattr(b, x) * part for x in ("red", "green", "blue"))
    c.alpha = 1
    return c


def _couleur(texte: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(texte)
    return c


def _rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


class Grille(Gtk.Widget, Gtk.Scrollable):
    __gtype_name__ = "BanquiseGrille"

    hadjustment = GObject.Property(type=Gtk.Adjustment)
    vadjustment = GObject.Property(type=Gtk.Adjustment)
    hscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)
    vscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)

    def __init__(self, tableau, types):
        super().__init__(focusable=True, hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN, has_tooltip=True)
        self.tableau, self.types = tableau, types
        self.specs: list = []  # (nom, type, format)
        self.formateurs: list = []
        self.largeurs: list[int] = []
        self.manuelles: set[str] = set()  # colonnes dont la largeur a été choisie à la souris
        self.gauches: list[int] = [0]  # bord gauche de chaque colonne, puis le bord droit de la dernière
        self.lignes: list = []
        self.case: tuple[int, int] | None = None
        self.survol = -1
        self.noeuds: dict = {}  # dessins gardés : (colonne, bloc)
        self.popover = None
        self.cible: int | None = None  # colonne à garder visible le temps que la fenêtre se stabilise
        self._abonnes = []
        self._redimension = None
        self.num = 0
        self._mesurer_police()
        self.connect("notify::hadjustment", self._ajustement, "hadjustment")
        self.connect("notify::vadjustment", self._ajustement, "vadjustment")
        self.connect("query-tooltip", self._bulle)
        self.connect("unrealize", lambda *_: self._fermer_menu())
        self.connect("notify::has-focus", lambda *_: self.queue_draw())
        clic = Gtk.GestureClick(button=0)
        clic.connect("pressed", self._clic)
        self.add_controller(clic)
        tirer = Gtk.GestureDrag(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        tirer.connect("drag-begin", self._tirer_debut)
        tirer.connect("drag-update", self._tirer)
        tirer.connect("drag-end", lambda *_: setattr(self, "_redimension", None))
        self.add_controller(tirer)
        souris = Gtk.EventControllerMotion()
        souris.connect("motion", self._souris)
        souris.connect("leave", lambda *_: self._survoler(-1))
        self.add_controller(souris)
        touches = Gtk.EventControllerKey()
        touches.connect("key-pressed", self._touche)
        self.add_controller(touches)
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Table de données"])

    # -- mesures --

    def _mesurer_police(self):
        chiffres = Pango.AttrList()
        chiffres.insert(Pango.attr_font_features_new("tnum=1"))
        self.texte = self.create_pango_layout("0")
        self.texte.set_attributes(chiffres)
        self.texte.set_ellipsize(Pango.EllipsizeMode.END)
        self.texte.set_single_paragraph_mode(True)
        self.hauteur = self.texte.get_pixel_size()[1] + 5
        self.gras = self.create_pango_layout("X")
        attributs = Pango.AttrList()
        attributs.insert(Pango.attr_weight_new(Pango.Weight.SEMIBOLD))
        attributs.insert(Pango.attr_scale_new(0.92))
        self.gras.set_attributes(attributs)
        self.gras.set_ellipsize(Pango.EllipsizeMode.END)
        self.gras.set_single_paragraph_mode(True)
        self.petit = self.create_pango_layout("X")
        attributs = Pango.AttrList()
        attributs.insert(Pango.attr_scale_new(0.8))
        self.petit.set_attributes(attributs)
        self.petit.set_ellipsize(Pango.EllipsizeMode.END)
        self.titre_h = self.gras.get_pixel_size()[1]
        self.entete = self.titre_h + 10 + (self.petit.get_pixel_size()[1] if self.types else 0)

    def _largeur_texte(self, layout, texte):
        layout.set_width(-1)
        layout.set_text(texte, -1)
        return layout.get_pixel_size()[0]

    def texte_de(self, i, v) -> tuple[str, bool]:
        f = self.formateurs[i]
        return f(v) if f and v is not None else (cellule(v, self.specs[i][1]), False)

    def _largeur_ideale(self, i, maximum=LARGEUR_MAX):
        nom, dtype, _ = self.specs[i]
        textes = sorted((self.texte_de(i, x[i])[0] for x in self.lignes[:200]), key=len)[-3:]
        titre = max(self._largeur_texte(self.gras, nom), self._largeur_texte(self.petit, libelle_type(dtype)) if self.types else 0)
        contenu = max((self._largeur_texte(self.texte, t[:400]) for t in textes), default=0)
        return min(max(titre, contenu, 40) + 2 * MARGE + 2, maximum)

    @property
    def numeros(self) -> int:
        """Largeur de la colonne des numéros de ligne."""
        return self._largeur_texte(self.texte, "0" * max(3, len(str(len(self.lignes))))) + 2 * MARGE if self.specs else 0

    def charger(self, specs, lignes):
        anciennes = dict(zip(self.specs, self.largeurs, strict=True))
        if [s[:2] for s in specs] != [s[:2] for s in self.specs] or len(lignes) != len(self.lignes):
            self.case = None
        self.specs, self.lignes = specs, lignes
        self.formateurs = [formats.compiler(code, dtype) if code else None for _, dtype, code in specs]
        self.noeuds.clear()
        self.manuelles &= {s[0] for s in specs}
        self.largeurs = [
            anciennes[s] if s in anciennes and s[0] in self.manuelles else max(anciennes.get(s, 0), self._largeur_ideale(i)) for i, s in enumerate(specs)
        ]
        self._placer()

    def _placer(self):
        self.num = self.numeros
        self.gauches = [0]
        for w in self.largeurs:
            self.gauches.append(self.gauches[-1] + w)
        self._configurer()
        self.queue_resize()

    def _configurer(self):
        """Étendue des barres de défilement. La colonne des numéros et les titres ne défilent pas."""
        for a, total, vue, pas in (
            (self.hadjustment, self.gauches[-1], self.get_width() - self.num, 60),
            (self.vadjustment, len(self.lignes) * self.hauteur, self.get_height() - self.entete, 3 * self.hauteur),
        ):
            if a:
                vue = max(vue, 1)
                haut = max(total, vue)
                a.configure(min(a.get_value(), haut - vue), 0, haut, pas, vue * 0.9, vue)

    def _ajustement(self, _o, _p, nom):
        for x in [x for x in self._abonnes if x[2] == nom]:
            x[0].disconnect(x[1])
            self._abonnes.remove(x)
        a = getattr(self, nom)
        if a:
            self._abonnes.append((a, a.connect("value-changed", lambda *_: self.queue_draw()), nom))
        self._configurer()

    def do_measure(self, sens, _pour):
        if sens == Gtk.Orientation.HORIZONTAL:
            return 80, max(80, self.gauches[-1] + self.num), -1, -1
        return self.entete + 2 * self.hauteur, self.entete + max(3, len(self.lignes)) * self.hauteur, -1, -1

    def do_size_allocate(self, _w, _h, _b):
        self._configurer()
        if self.cible is not None and self.cible < len(self.largeurs):
            self.rendre_visible(None, self.cible)
        if self.popover:
            self.popover.present()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    def do_css_changed(self, change):
        Gtk.Widget.do_css_changed(self, change)
        if hasattr(self, "noeuds"):
            self._mesurer_police()
            self.noeuds.clear()
            self.queue_draw()

    # -- dessin --

    def _couleurs(self):
        style = Adw.StyleManager.get_default()
        fond, encre = (_couleur("#1d1d20"), _couleur("#ffffff")) if style.get_dark() else (_couleur("#ffffff"), _couleur("#2e2e33"))
        accent = style.get_accent_color_rgba()
        rouge = _couleur("#ff938c" if style.get_dark() else "#c30000")
        return fond, encre, accent, rouge

    def _bloc(self, i, b, encre, pale, rouge):
        """Textes d'une colonne sur BLOC lignes ; i = -1 pour les numéros."""
        cle = (i, b)
        if cle in self.noeuds:
            return self.noeuds[cle]
        s = Gtk.Snapshot()
        debut = b * BLOC
        layout = self.texte
        layout.set_width(((self.num if i < 0 else self.largeurs[i]) - 2 * MARGE) * Pango.SCALE)
        droite = i < 0 or numerique(self.specs[i][1])
        layout.set_alignment(Pango.Alignment.RIGHT if droite else Pango.Alignment.LEFT)
        point = Graphene.Point().init(0, self.hauteur)
        s.translate(Graphene.Point().init(MARGE, 2))
        for n in range(debut, min(debut + BLOC, len(self.lignes))):
            if i < 0:
                layout.set_text(str(n + 1), -1)
                s.append_layout(layout, pale)
            else:
                v = self.lignes[n][i]
                texte, negatif = self.texte_de(i, v)
                if texte:
                    layout.set_text(texte[:400], -1)
                    s.append_layout(layout, pale if v is None else rouge if negatif else encre)
            s.translate(point)
        if len(self.noeuds) > 4000:
            self.noeuds.clear()
        self.noeuds[cle] = s.to_node()
        return self.noeuds[cle]

    def _colonnes_visibles(self, x, largeur):
        premiere = max(bisect_right(self.gauches, x) - 1, 0)
        derniere = premiere
        while derniere < len(self.largeurs) and self.gauches[derniere] < x + largeur:
            derniere += 1
        return range(premiere, derniere)

    def do_snapshot(self, s):
        w, h = self.get_width(), self.get_height()
        fond, encre, accent, rouge = self._couleurs()
        cle = (fond.to_string(), encre.to_string())
        if self.noeuds.get("theme") != cle:
            self.noeuds.clear()
            self.noeuds["theme"] = cle
        s.append_color(fond, _rect(0, 0, w, h))
        if not self.specs:
            return
        pale = _melange(fond, encre, 0.55)
        x0, y0 = int(self.hadjustment.get_value()), int(self.vadjustment.get_value())
        lh, he, num = self.hauteur, self.entete, self.num
        corps_h = min(h - he, len(self.lignes) * lh - y0)
        droite = min(w, num + self.gauches[-1] - x0)
        colonnes = self._colonnes_visibles(x0, w - num)
        premiere, derniere = y0 // lh, min((y0 + max(h - he, 0)) // lh + 1, len(self.lignes))
        trait = _melange(fond, encre, 0.13)

        if corps_h > 0:
            s.push_clip(_rect(0, he, w, h - he))
            paire = _melange(fond, encre, 0.05)
            for n in range(premiere | 1, derniere, 2):
                s.append_color(paire, _rect(num, he + n * lh - y0, droite - num, lh))
            if self.case and self.case[0] < len(self.lignes):
                n, i = self.case
                teinte = _melange(fond, accent, 0.14)
                s.append_color(teinte, _rect(num, he + n * lh - y0, droite - num, lh))
            for n in range(premiere, derniere):
                s.append_color(trait, _rect(num, he + (n + 1) * lh - y0 - 1, droite - num, 1))
            s.push_clip(_rect(num, he, w - num, h - he))
            for i in colonnes:
                x = num + self.gauches[i] - x0
                s.append_color(trait, _rect(x + self.largeurs[i] - 1, he, 1, corps_h))
                for b in range(premiere // BLOC, (derniere - 1) // BLOC + 1):
                    noeud = self._bloc(i, b, encre, pale, rouge)
                    if noeud:
                        s.save()
                        s.translate(Graphene.Point().init(x, he + b * BLOC * lh - y0))
                        s.append_node(noeud)
                        s.restore()
            if self.case:
                n, i = self.case
                if n < len(self.lignes) and i < len(self.specs):
                    x, y, cw = num + self.gauches[i] - x0 - 1, he + n * lh - y0 - 1, self.largeurs[i] + 1
                    e = 2
                    for r in ((x, y, cw, e), (x, y + lh - 1, cw, e), (x, y, e, lh), (x + cw - e, y, e, lh)):
                        s.append_color(accent, _rect(*r))
            s.pop()
            s.append_color(_melange(fond, encre, 0.07), _rect(0, he, num, corps_h))
            for n in range(premiere, derniere):
                s.append_color(trait, _rect(0, he + (n + 1) * lh - y0 - 1, num, 1))
            for b in range(premiere // BLOC, (derniere - 1) // BLOC + 1):
                noeud = self._bloc(-1, b, encre, pale, rouge)
                if noeud:
                    s.save()
                    s.translate(Graphene.Point().init(0, he + b * BLOC * lh - y0))
                    s.append_node(noeud)
                    s.restore()
            s.append_color(_melange(fond, encre, 0.2), _rect(num - 1, he, 1, corps_h))
            s.pop()

        # Titres
        choix = self.tableau.capture is not None
        base = _melange(fond, accent, 0.22) if choix else _melange(fond, encre, 0.11)
        s.append_color(base, _rect(0, 0, w, he))
        s.push_clip(_rect(num, 0, w - num, he))
        for i in colonnes:
            x, cw = num + self.gauches[i] - x0, self.largeurs[i]
            if i == self.survol or (self.case and self.case[1] == i):
                s.append_color(_melange(fond, accent, 0.42) if choix else _melange(fond, encre, 0.18), _rect(x, 0, cw, he))
            s.append_color(_melange(fond, encre, 0.24), _rect(x + cw - 1, 0, 1, he))
            for layout, texte, couleur, y in ((self.gras, self.specs[i][0], encre, 5), (self.petit, libelle_type(self.specs[i][1]), pale, 5 + self.titre_h)):
                if layout is self.petit and not self.types:
                    continue
                layout.set_width((cw - 2 * MARGE) * Pango.SCALE)
                layout.set_text(texte, -1)
                s.save()
                s.translate(Graphene.Point().init(x + MARGE, y))
                s.append_layout(layout, couleur)
                s.restore()
        s.pop()
        s.append_color(_melange(fond, encre, 0.24), _rect(0, he - 1, w, 1))

    # -- repérage --

    def colonne_en(self, x) -> int:
        """Colonne sous ce point, -1 pour les numéros ou le vide."""
        if x < self.num:
            return -1
        x += self.hadjustment.get_value() - self.num
        return next((i for i in range(len(self.largeurs)) if self.gauches[i] <= x < self.gauches[i + 1]), -1)

    def _bord_en(self, x, y) -> int:
        """Colonne dont le bord droit est sous ce point, dans les titres."""
        if y > self.entete or x < self.num - BORD:
            return -1
        x += self.hadjustment.get_value() - self.num
        return next((i for i in range(len(self.largeurs)) if abs(self.gauches[i + 1] - x) <= BORD), -1)

    def ligne_en(self, y) -> int:
        n = int((y - self.entete + self.vadjustment.get_value()) // self.hauteur)
        return n if y >= self.entete and 0 <= n < len(self.lignes) else -1

    def position(self, n, i) -> tuple[float, float]:
        """Centre d'une case, ou d'un titre si n vaut -1, dans la grille."""
        x = self.num + self.gauches[i] - self.hadjustment.get_value() + self.largeurs[i] / 2
        return x, self.entete / 2 if n < 0 else self.entete + (n + 0.5) * self.hauteur - self.vadjustment.get_value()

    def rendre_visible(self, n, i):
        self._configurer()
        self.hadjustment.clamp_page(self.gauches[i], self.gauches[i + 1])
        if n is not None:
            self.vadjustment.clamp_page(n * self.hauteur, (n + 1) * self.hauteur)

    def viser(self, i):
        self.cible = i
        self.rendre_visible(None, i)
        GLib.timeout_add(300, lambda: setattr(self, "cible", None))

    # -- souris et clavier --

    def _tirer_debut(self, geste, x, y):
        i = self._bord_en(x, y)
        if i < 0:
            geste.set_state(Gtk.EventSequenceState.DENIED)
            return
        self._redimension = (i, self.largeurs[i])

    def _tirer(self, geste, dx, _dy):
        if self._redimension and dx:
            geste.set_state(Gtk.EventSequenceState.CLAIMED)
            i, avant = self._redimension
            self._changer_largeur(i, max(30, int(avant + dx)))

    def _changer_largeur(self, i, largeur):
        self.largeurs[i] = largeur
        self.manuelles.add(self.specs[i][0])
        for cle in [c for c in self.noeuds if c[0] == i]:
            del self.noeuds[cle]
        self._placer()

    def _survoler(self, i):
        if i != self.survol:
            self.survol = i
            self.queue_draw()

    def _souris(self, _c, x, y):
        bord = self._bord_en(x, y) >= 0
        self.set_cursor_from_name("col-resize" if bord else None)
        self._survoler(self.colonne_en(x) if y <= self.entete and not bord else -1)

    def _clic(self, geste, n, x, y):
        bouton, t = geste.get_current_button(), self.tableau
        if bouton not in (1, 3):
            return
        i = self.colonne_en(x)
        if y <= self.entete:
            bord = self._bord_en(x, y)
            if bord >= 0 and bouton == 1:
                if n == 2:
                    self._changer_largeur(bord, self._largeur_ideale(bord, 900))
                return
            if i < 0:
                return
            if t.capture and bouton == 1:
                t.capture(self.specs[i][0])
            elif t.menu:
                self.montrer_menu(t.menu(*self.specs[i][:2]), x, self.entete)
            return
        self.grab_focus()
        ligne = self.ligne_en(y)
        if i < 0 or ligne < 0:
            return
        self.choisir(ligne, i)
        if bouton == 3:
            self._menu_case(x, y)
        elif n == 2 and t.sur_double_clic:
            t.sur_double_clic(*self.specs[i][:2], self.lignes[ligne][i])

    def choisir(self, n, i):
        self.case = (n, i)
        self.rendre_visible(n, i)
        self.queue_draw()
        texte = self.texte_de(i, self.lignes[n][i])[0]
        self.announce(f"{self.specs[i][0]}, ligne {n + 1} : {texte}", Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def _menu_case(self, x, y):
        n, i = self.case
        if self.tableau.menu_valeur:
            menu = self.tableau.menu_valeur(*self.specs[i][:2], self.lignes[n][i])
            if menu:
                self.montrer_menu(menu, x, y)

    def montrer_menu(self, menu, x, y):
        self._fermer_menu()
        self.popover = Gtk.PopoverMenu.new_from_model_full(menu, Gtk.PopoverMenuFlags.NESTED)
        self.popover.set_parent(self)
        self.popover.set_has_arrow(False)
        self.popover.set_halign(Gtk.Align.START)
        r = Gdk.Rectangle()
        r.x, r.y, r.width, r.height = int(x), int(y), 1, 1
        self.popover.set_pointing_to(r)
        self.popover.popup()

    def _fermer_menu(self):
        if self.popover:
            self.popover.unparent()
            self.popover = None

    def _touche(self, _c, touche, _code, etat):
        if not self.lignes:
            return False
        n, i = self.case or (0, 0)
        ctrl = etat & Gdk.ModifierType.CONTROL_MASK
        page = max(int((self.get_height() - self.entete) // self.hauteur) - 1, 1)
        k = Gdk
        deplacements = {
            k.KEY_Up: (-1, 0), k.KEY_Down: (1, 0), k.KEY_Left: (0, -1), k.KEY_Right: (0, 1),
            k.KEY_Page_Up: (-page, 0), k.KEY_Page_Down: (page, 0), k.KEY_Home: (-(10**9) if ctrl else 0, -(10**9)), k.KEY_End: (10**9 if ctrl else 0, 10**9),
        }
        if touche in deplacements and not etat & Gdk.ModifierType.ALT_MASK:
            dn, di = deplacements[touche]
            if ctrl and touche in (k.KEY_Up, k.KEY_Down, k.KEY_Left, k.KEY_Right):
                dn, di = dn * 10**9, di * 10**9
            if self.case is None:
                dn = di = 0
            self.choisir(min(max(n + dn, 0), len(self.lignes) - 1), min(max(i + di, 0), len(self.specs) - 1))
            return True
        if self.case and (touche == k.KEY_Menu or (touche == k.KEY_F10 and etat & Gdk.ModifierType.SHIFT_MASK)):
            self._menu_case(*self.position(n, i))
            return True
        if self.case and ctrl and touche in (k.KEY_c, k.KEY_C) and not etat & Gdk.ModifierType.SHIFT_MASK:
            v = self.lignes[n][i]
            self.get_clipboard().set("" if v is None else cellule(v, self.specs[i][1]))
            return True
        return False

    def _bulle(self, _w, x, y, clavier, bulle):
        if clavier or not self.specs or (i := self.colonne_en(x)) < 0:
            return False
        layout, dispo = self.texte, self.largeurs[i] - 2 * MARGE
        if y <= self.entete:
            texte, layout = self.specs[i][0], self.gras
            voir = self._largeur_texte(layout, texte) > dispo
        else:
            n = self.ligne_en(y)
            if n < 0 or self.lignes[n][i] is None:
                return False
            texte = cellule(self.lignes[n][i], self.specs[i][1])
            montre = self.texte_de(i, self.lignes[n][i])[0]
            voir = montre != texte or self._largeur_texte(layout, montre[:400]) > dispo
        if voir:
            bulle.set_text(texte[:2000])
        return voir


class Tableau(Gtk.ScrolledWindow):
    """`sur_double_clic(colonne, type, valeur)` ; `menu(colonne, type)` et `menu_valeur(colonne, type, valeur)` donnent les menus.

    Tant que `capture` contient une fonction, un clic sur un titre l'appelle avec
    le nom de la colonne au lieu d'ouvrir le menu.
    """

    def __init__(self, sur_double_clic=None, menu=None, menu_valeur=None, types=True):
        super().__init__(vexpand=True, hexpand=True, overlay_scrolling=False, css_classes=["grille"])
        self.sur_double_clic, self.menu, self.menu_valeur = sur_double_clic, menu, menu_valeur
        self.colonnes: list = []
        self.lignes: list = []
        self.viser: str | None = None  # colonne à rendre visible au prochain affichage
        self.capture = None
        self.grille = Grille(self, types)
        self.set_child(self.grille)

    def capturer(self, fonction):
        """Active ou arrête (None) le choix de colonnes par clic sur leur titre."""
        self.capture = fonction
        self.grille.queue_draw()

    def montrer(self, colonnes: list, lignes: list, codes: dict | None = None):
        """`codes` associe un nom de colonne à son format d'affichage."""
        codes = codes or {}
        self.colonnes, self.lignes = [list(c) for c in colonnes], lignes
        self.grille.charger([(nom, dtype, codes.get(nom, "")) for nom, dtype in colonnes], lignes)
        if self.viser:
            nom, self.viser = self.viser, None
            noms = [c[0] for c in colonnes]
            if nom in noms:
                self.grille.viser(noms.index(nom))
