"""La grille de données, façon tableur.

Elle est dessinée directement, sans un widget par case : seules les cases à
l'écran coûtent du temps, quel que soit le nombre de lignes et de colonnes.
"""

from __future__ import annotations

from bisect import bisect_right

from gi.repository import Adw, Gdk, GLib, GObject, Graphene, Gtk, Pango

from . import formats, zoom
from .affichage import cellule, numerique
from .menus import MenuContextuel
from .operations import libelle_type
from .outils import annoncer

BORD = 5  # pixels de chaque côté d'un bord de colonne, pour le redimensionner
MARGE = 7  # entre le bord d'une case et son texte
BLOC = 32  # lignes dessinées et gardées en mémoire ensemble
LARGEUR_MAX = 340  # largeur proposée d'office
HAUT = 10  # espace au-dessus du nom d'une colonne
FLECHE = 18  # place du bouton de menu dans un titre
SUR_COIN = -4  # la souris est sur la loupe, au-dessus des numéros
SUR_PLUS = -3  # valeur de `survol` quand la souris est sur le « + »
PLUS = 34  # largeur du « + » après la dernière colonne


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
        self.specs: list = []  # (nom, type, format), dans l'ordre d'affichage
        self.source: list[int] = []  # place de chaque colonne affichée dans les lignes
        self.demande = (0, 0)  # lignes et colonnes à figer
        self.fl = self.fc = 0  # lignes et colonnes figées, si la place le permet
        self.filtrees: set[str] = set()
        self.calculees: set[str] = set()
        self.infos: dict[str, str] = {}  # complément de la bulle d'un titre
        self.coupures: set[int] = set()  # colonnes suivies d'une ou plusieurs colonnes masquées
        self.selection: list[str] = []  # colonnes choisies par leur titre, dans l'ordre des clics
        self.ancre = 0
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
        self._etendre = -1
        self._premier_clic = None
        self._police = -1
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
        tirer.connect("drag-end", self._tirer_fin)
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
        self._police = self.get_pango_context().get_serial()
        self.z = zoom.facteur()
        self.marge_z, self.haut_z, self.fleche_z, self.plus_z, self.bord_z, self.icone_z = (zoom.px(n) for n in (MARGE, HAUT, FLECHE, PLUS, BORD, 16))
        chiffres = Pango.AttrList()
        chiffres.insert(Pango.attr_font_features_new("tnum=1"))
        self.texte = self.create_pango_layout("0")
        self.texte.set_attributes(chiffres)
        self.texte.set_ellipsize(Pango.EllipsizeMode.END)
        self.texte.set_single_paragraph_mode(True)
        self.hauteur = self.texte.get_pixel_size()[1] + zoom.px(5)
        self.gras = self.create_pango_layout("X")
        attributs = Pango.AttrList()
        attributs.insert(Pango.attr_weight_new(Pango.Weight.SEMIBOLD))
        attributs.insert(Pango.attr_scale_new(0.92))
        self.gras.set_attributes(attributs)
        self.gras.set_ellipsize(Pango.EllipsizeMode.END)
        self.gras.set_single_paragraph_mode(True)
        self.petit = self.create_pango_layout("X")
        attributs = Pango.AttrList()
        attributs.insert(Pango.attr_scale_new(0.82))
        attributs.insert(Pango.attr_style_new(Pango.Style.ITALIC))
        self.petit.set_attributes(attributs)
        self.petit.set_ellipsize(Pango.EllipsizeMode.END)
        self.titre_h = self.gras.get_pixel_size()[1]
        self.entete = self.haut_z + self.titre_h + zoom.px(7) + (self.petit.get_pixel_size()[1] if self.types else 0)

    def _largeur_texte(self, layout, texte):
        layout.set_width(-1)
        layout.set_text(texte, -1)
        return layout.get_pixel_size()[0]

    def texte_de(self, i, v) -> tuple[str, bool]:
        f = self.formateurs[i]
        return f(v) if f and v is not None else (cellule(v, self.specs[i][1]), False)

    def _largeur_ideale(self, i, maximum=LARGEUR_MAX):
        """`maximum` est donné à 100 %."""
        nom = self.specs[i][0]
        textes = sorted((self.texte_de(i, x[self.source[i]])[0] for x in self.lignes[:200]), key=len)[-3:]
        titre = max(self._largeur_texte(self.gras, nom), self._largeur_texte(self.petit, self._sous_titre(i)) if self.types else 0)
        titre += self.fleche_z if self.tableau.menu else 0
        contenu = max((self._largeur_texte(self.texte, t[:400]) for t in textes), default=0)
        return min(max(titre, contenu, zoom.px(40)) + 2 * self.marge_z + 2, zoom.px(maximum))

    def _sous_titre(self, i):
        nom, dtype, _ = self.specs[i]
        return libelle_type(dtype) + ("  ƒx" if nom in self.calculees else "")

    def valeur(self, n, i):
        return self.lignes[n][self.source[i]]

    @property
    def numeros(self) -> int:
        """Largeur de la colonne des numéros de ligne."""
        return self._largeur_texte(self.texte, "0" * max(3, len(str(len(self.lignes))))) + 2 * self.marge_z if self.specs or self.tableau.recherche else 0

    def charger(self, specs, lignes, source=None, figer=(0, 0), filtrees=(), calculees=(), infos=None, coupures=()):
        anciennes = dict(zip(self.specs, self.largeurs, strict=True))
        if [s[:2] for s in specs] != [s[:2] for s in self.specs] or len(lignes) != len(self.lignes):
            self.case = None
        self.specs, self.lignes, self.source = specs, lignes, source if source is not None else list(range(len(specs)))
        self.demande, self.filtrees, self.calculees = figer, set(filtrees), set(calculees)
        self.infos, self.coupures = infos or {}, set(coupures)
        noms = {s[0] for s in specs}
        self.selection = [c for c in self.selection if c in noms]
        self.formateurs = [formats.compiler(code, dtype) if code else None for _, dtype, code in specs]
        self.noeuds.clear()
        self.manuelles &= noms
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
        """Étendue des barres de défilement. Les titres, les numéros et la partie figée ne défilent pas."""
        large, haut = self.get_width() - self.num, self.get_height() - self.entete
        lignes, colonnes = self.demande
        # La partie figée laisse toujours de quoi faire défiler le reste.
        self.fl = max(0, min(lignes, len(self.lignes), int(haut * 0.6 // self.hauteur)))
        self.fc = min(colonnes, len(self.largeurs))
        while self.fc and self.gauches[self.fc] > large * 0.7:
            self.fc -= 1
        self.fx, self.fy = self.gauches[self.fc], self.fl * self.hauteur
        for a, total, vue, pas in (
            (self.hadjustment, self.gauches[-1] - self.fx + (self.plus_z if self.tableau.sur_plus else 0), large - self.fx, 60),
            (self.vadjustment, len(self.lignes) * self.hauteur - self.fy, haut - self.fy, 3 * self.hauteur),
        ):
            if a:
                vue = max(vue, 1)
                fin = max(total, vue)
                a.configure(min(a.get_value(), fin - vue), 0, fin, pas, vue * 0.9, vue)

    def _verifier_police(self):
        """La police ou sa taille a pu changer dans les réglages du système."""
        if self.get_pango_context().get_serial() != self._police:
            avant = self.z
            self._mesurer_police()
            self.noeuds.clear()
            self.largeurs = [round(w * self.z / avant) if self.specs[i][0] in self.manuelles else self._largeur_ideale(i) for i, w in enumerate(self.largeurs)]
            GLib.idle_add(lambda: self.noeuds.clear() or self._placer())

    def _ajustement(self, _o, _p, nom):
        for x in [x for x in self._abonnes if x[2] == nom]:
            x[0].disconnect(x[1])
            self._abonnes.remove(x)
        a = getattr(self, nom)
        if a:
            self._abonnes.append((a, a.connect("value-changed", lambda *_: self.queue_draw()), nom))
        self._configurer()

    def do_measure(self, sens, _pour):
        self._verifier_police()
        if sens == Gtk.Orientation.HORIZONTAL:
            return 80, max(80, self.gauches[-1] + self.num), -1, -1
        return self.entete + 2 * self.hauteur, self.entete + max(3, len(self.lignes)) * self.hauteur, -1, -1

    def do_size_allocate(self, _w, _h, _b):
        a = self.hadjustment
        au_bout = a and a.get_value() > 0 and a.get_value() >= a.get_upper() - a.get_page_size() - 1
        self._configurer()
        if au_bout:  # la largeur varie un instant quand la barre de défilement est replacée
            a.set_value(a.get_upper() - a.get_page_size())
        if self.cible is not None and self.cible < len(self.largeurs):
            self.rendre_visible(None, self.cible)
        if self.popover:
            self.popover.present()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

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
        layout.set_width(((self.num if i < 0 else self.largeurs[i]) - 2 * self.marge_z) * Pango.SCALE)
        droite = i < 0 or numerique(self.specs[i][1])
        layout.set_alignment(Pango.Alignment.RIGHT if droite else Pango.Alignment.LEFT)
        point = Graphene.Point().init(0, self.hauteur)
        s.translate(Graphene.Point().init(self.marge_z, zoom.px(5) // 2))
        for n in range(debut, min(debut + BLOC, len(self.lignes))):
            if i < 0:
                layout.set_text(str(n + 1), -1)
                s.append_layout(layout, pale)
            else:
                v = self.valeur(n, i)
                texte, negatif = self.texte_de(i, v)
                if texte:
                    layout.set_text(texte[:400], -1)
                    s.append_layout(layout, pale if v is None else rouge if negatif else encre)
            s.translate(point)
        if len(self.noeuds) > 4000:
            self.noeuds.clear()
        self.noeuds[cle] = s.to_node()
        return self.noeuds[cle]

    def _x(self, i) -> float:
        """Bord gauche d'une colonne dans le widget."""
        return self.num + self.gauches[i] - (0 if i < self.fc else int(self.hadjustment.get_value()))

    def _y(self, n) -> float:
        return self.entete + n * self.hauteur - (0 if n < self.fl else int(self.vadjustment.get_value()))

    def _colonnes_visibles(self):
        """Colonnes qui défilent et sont à l'écran."""
        x, largeur = self.fx + int(self.hadjustment.get_value()), self.get_width() - self.num - self.fx
        premiere = max(bisect_right(self.gauches, x) - 1, self.fc)
        derniere = premiere
        while derniere < len(self.largeurs) and self.gauches[derniere] < x + largeur:
            derniere += 1
        return range(premiere, derniere)

    def _lignes_visibles(self):
        y = self.fy + int(self.vadjustment.get_value())
        return range(max(y // self.hauteur, self.fl), min((y + max(self.get_height() - self.entete - self.fy, 0)) // self.hauteur + 1, len(self.lignes)))

    def _x_plus(self) -> float:
        """Place du « + » : après la dernière colonne, ou au bord droit si elle est hors de l'écran."""
        return min(self._x(len(self.largeurs)) if self.fc < len(self.largeurs) else self.num + self.gauches[-1], self.get_width() - self.plus_z)

    def _noeud(self, s, noeud, x, y):
        if noeud:
            s.save()
            s.translate(Graphene.Point().init(x, y))
            s.append_node(noeud)
            s.restore()

    def _icone(self, s, nom, x, y, taille, couleur):
        icone = Gtk.IconTheme.get_for_display(self.get_display()).lookup_icon(nom, None, taille, self.get_scale_factor(), Gtk.TextDirection.NONE, 0)
        s.save()
        s.translate(Graphene.Point().init(x, y))
        icone.snapshot_symbolic(s, taille, taille, [couleur])
        s.restore()

    def do_snapshot(self, s):
        self._verifier_police()
        w, h = self.get_width(), self.get_height()
        fond, encre, accent, rouge = self._couleurs()
        cle = (fond.to_string(), encre.to_string())
        if self.noeuds.get("theme") != cle:
            self.noeuds.clear()
            self.noeuds["theme"] = cle
        s.append_color(fond, _rect(0, 0, w, h))
        if not self.specs:
            if self.tableau.recherche:  # aucune colonne trouvée : la loupe reste, pour changer de mot
                pale = _melange(fond, encre, 0.55)
                s.append_color(_melange(fond, encre, 0.11), _rect(0, 0, w, self.entete))
                self._coin(s, {"fond": fond, "encre": encre, "accent": accent, "pale": pale})
                self.gras.set_text(f"Aucun champ ne contient « {self.tableau.recherche} »", -1)
                self.gras.set_width(-1)
                s.save()
                s.translate(Graphene.Point().init(self.num + self.marge_z, self.entete + 12))
                s.append_layout(self.gras, pale)
                s.restore()
            return
        c = {
            "fond": fond, "encre": encre, "accent": accent, "rouge": rouge, "pale": _melange(fond, encre, 0.55), "trait": _melange(fond, encre, 0.13),
            "paire": _melange(fond, encre, 0.05), "ligne": _melange(fond, accent, 0.14),
            "choisie": Gdk.RGBA(red=accent.red, green=accent.green, blue=accent.blue, alpha=0.13),
            "filtre": Gdk.RGBA(red=0.96, green=0.72, blue=0.1, alpha=0.10),
        }
        he, num, fx, fy = self.entete, self.num, self.fx, self.fy
        for lignes, y0, y1 in ((range(self.fl), he, he + fy), (self._lignes_visibles(), he + fy, h)):
            if not lignes or y1 <= y0:
                continue
            for colonnes, x0, x1 in ((range(self.fc), num, num + fx), (self._colonnes_visibles(), num + fx, w)):
                if colonnes and x1 > x0:
                    s.push_clip(_rect(x0, y0, x1 - x0, y1 - y0))
                    self._corps(s, lignes, colonnes, c)
                    s.pop()
            s.push_clip(_rect(0, y0, num, y1 - y0))
            self._numerotation(s, lignes, c)
            s.pop()
        fin_x, fin_y = min(w, max(self._x(len(self.specs) - 1) + self.largeurs[-1], num + fx)), min(h, max(self._y(len(self.lignes)), he + fy))
        limite = _melange(fond, encre, 0.45)
        if self.fl:
            s.append_color(limite, _rect(0, he + fy - 1, fin_x, 2))
        self._titres(s, w, c)
        self._coin(s, c)
        if self.fc:
            s.append_color(limite, _rect(num + fx - 1, 0, 2, fin_y))

    def _coin(self, s, c):
        """La loupe qui cherche une colonne, en couleur quand elle en écarte."""
        t = self.tableau
        if not t.sur_recherche or t.capture:
            return
        actif, survol = bool(t.recherche), self.survol == SUR_COIN
        s.append_color(_melange(c["fond"], c["accent"] if actif else c["encre"], 0.4 if actif else 0.2 if survol else 0.11), _rect(0, 0, self.num, self.entete))
        s.append_color(_melange(c["fond"], c["encre"], 0.24), _rect(self.num - 1, 0, 1, self.entete))
        self._icone(s, "system-search-symbolic", (self.num - 16) / 2, (self.entete - 16) / 2, 16, c["encre"] if actif or survol else c["pale"])

    def _corps(self, s, lignes, colonnes, c):
        lh = self.hauteur
        haut, bas = self._y(lignes[0]), self._y(lignes[-1]) + lh
        gauche, droite = self._x(colonnes[0]), self._x(colonnes[-1]) + self.largeurs[colonnes[-1]]
        for n in lignes:
            if self.case and n == self.case[0]:
                s.append_color(c["ligne"], _rect(gauche, self._y(n), droite - gauche, lh))
            elif n % 2:
                s.append_color(c["paire"], _rect(gauche, self._y(n), droite - gauche, lh))
        for i in colonnes:
            nom = self.specs[i][0]
            for actif, teinte in ((nom in self.filtrees, "filtre"), (nom in self.selection, "choisie")):
                if actif:
                    s.append_color(c[teinte], _rect(self._x(i), haut, self.largeurs[i], bas - haut))
        for n in lignes:
            s.append_color(c["trait"], _rect(gauche, self._y(n) + lh - 1, droite - gauche, 1))
        premier, dernier = lignes[0] // BLOC, lignes[-1] // BLOC
        for i in colonnes:
            x = self._x(i)
            s.append_color(c["trait"], _rect(x + self.largeurs[i] - 1, haut, 1, bas - haut))
            for b in range(premier, dernier + 1):
                self._noeud(s, self._bloc(i, b, c["encre"], c["pale"], c["rouge"]), x, haut + (b * BLOC - lignes[0]) * lh)
        if self.case and self.case[0] in lignes and self.case[1] in colonnes:
            n, i = self.case
            x, y, cw, e = self._x(i) - 1, self._y(n) - 1, self.largeurs[i] + 1, 2
            for r in ((x, y, cw, e), (x, y + lh - 1, cw, e), (x, y, e, lh), (x + cw - e, y, e, lh)):
                s.append_color(c["accent"], _rect(*r))

    def _numerotation(self, s, lignes, c):
        lh, haut = self.hauteur, self._y(lignes[0])
        s.append_color(_melange(c["fond"], c["encre"], 0.07), _rect(0, haut, self.num, len(lignes) * lh))
        for n in lignes:
            s.append_color(c["trait"], _rect(0, self._y(n) + lh - 1, self.num, 1))
        # Comme dans Excel, des numéros colorés rappellent que la vue est filtrée.
        teinte = c["accent"] if self.tableau.filtre else c["pale"]
        for b in range(lignes[0] // BLOC, lignes[-1] // BLOC + 1):
            self._noeud(s, self._bloc(-1, b, teinte, teinte, teinte), 0, haut + (b * BLOC - lignes[0]) * lh)
        s.append_color(_melange(c["fond"], c["encre"], 0.2), _rect(self.num - 1, haut, 1, len(lignes) * lh))

    def _titres(self, s, w, c):
        fond, encre, accent, he, num = c["fond"], c["encre"], c["accent"], self.entete, self.num
        choix = self.tableau.capture is not None
        s.append_color(_melange(fond, encre, 0.11), _rect(0, 0, w, he))
        for colonnes, x0, x1 in ((range(self.fc), num, num + self.fx), (self._colonnes_visibles(), num + self.fx, w)):
            if not colonnes or x1 <= x0:
                continue
            s.push_clip(_rect(x0, 0, x1 - x0, he))
            for i in colonnes:
                nom, x, cw = self.specs[i][0], self._x(i), self.largeurs[i]
                filtree, choisie, survol = nom in self.filtrees, nom in self.selection, i == self.survol
                teinte, part = encre, 0.18 if survol or (self.case and self.case[1] == i) else 0.11
                if choix:
                    teinte, part = accent, 0.42 if survol else 0.22
                elif choisie:
                    teinte, part = accent, 0.45
                elif filtree:
                    teinte, part = _couleur("#f5b81a"), 0.62 if survol else 0.5
                s.append_color(_melange(fond, teinte, part), _rect(x, 0, cw, he))
                if filtree:
                    s.append_color(_couleur("#c88800"), _rect(x, he - 3, cw, 3))
                s.append_color(_melange(fond, encre, 0.24), _rect(x + cw - 1, 0, 1, he))
                if i in self.coupures:
                    s.append_color(accent, _rect(x + cw - 3, 0, 3, he))
                fleche = self.tableau.menu and not choix
                if fleche or filtree:
                    icone = "funnel-symbolic" if filtree else "pan-down-symbolic"
                    self._icone(s, icone, x + cw - self.fleche_z - 1, self.haut_z + (self.titre_h - zoom.px(14)) / 2, zoom.px(14), encre if filtree or survol else c["pale"])
                for layout, texte, couleur, y in ((self.gras, nom, encre, self.haut_z), (self.petit, self._sous_titre(i), c["pale"], self.haut_z + self.titre_h + 1)):
                    if layout is self.petit and not self.types:
                        continue
                    layout.set_width(max(cw - 2 * self.marge_z - (self.fleche_z - 4 if (fleche or filtree) and layout is self.gras else 0), 1) * Pango.SCALE)
                    layout.set_text(texte, -1)
                    s.save()
                    s.translate(Graphene.Point().init(x + self.marge_z, y))
                    s.append_layout(layout, couleur)
                    s.restore()
            s.pop()
        if self.tableau.sur_plus and not choix:
            x = self._x_plus()
            s.append_color(_melange(fond, encre, 0.2 if self.survol == SUR_PLUS else 0.11), _rect(x, 0, self.plus_z, he))
            self._icone(s, "list-add-symbolic", x + (self.plus_z - self.icone_z) / 2, (he - self.icone_z) / 2, self.icone_z, encre)
        s.append_color(_melange(fond, encre, 0.24), _rect(0, he - 1, w, 1))

    # -- repérage --

    def _x_contenu(self, x) -> float:
        """Position dans la suite des colonnes, défilement compris."""
        x -= self.num
        return x if x < self.fx else x + int(self.hadjustment.get_value())

    def colonne_en(self, x) -> int:
        """Colonne sous ce point, -1 pour les numéros ou le vide."""
        if x < self.num:
            return -1
        i = bisect_right(self.gauches, self._x_contenu(x)) - 1
        return i if i < len(self.largeurs) else -1

    def _bord_en(self, x, y) -> int:
        """Colonne dont le bord droit est sous ce point, dans les titres."""
        if y > self.entete or x < self.num - self.bord_z or self._plus_en(x, y):
            return -1
        c = self._x_contenu(x)
        return next((i for i in range(len(self.largeurs)) if abs(self.gauches[i + 1] - c) <= self.bord_z), -1)

    def _plus_en(self, x, y) -> bool:
        return bool(self.tableau.sur_plus and self.specs and not self.tableau.capture and y <= self.entete and 0 <= x - self._x_plus() < self.plus_z)

    def _coin_en(self, x, y) -> bool:
        return bool(self.tableau.sur_recherche and not self.tableau.capture and y <= self.entete and x < self.num)

    def ligne_en(self, y) -> int:
        y -= self.entete
        if y < 0:
            return -1
        n = int((y if y < self.fy else y + int(self.vadjustment.get_value())) // self.hauteur)
        return n if n < len(self.lignes) else -1

    def position(self, n, i) -> tuple[float, float]:
        """Centre d'une case, ou d'un titre si n vaut -1, dans la grille."""
        return self._x(i) + self.largeurs[i] / 2, self.entete / 2 if n < 0 else self._y(n) + self.hauteur / 2

    def rendre_visible(self, n, i):
        self._configurer()
        if i >= self.fc:
            self.hadjustment.clamp_page(self.gauches[i] - self.fx, self.gauches[i + 1] - self.fx + (self.plus_z if self.tableau.sur_plus and i == len(self.largeurs) - 1 else 0))
        if n is not None and n >= self.fl:
            self.vadjustment.clamp_page(n * self.hauteur - self.fy, (n + 1) * self.hauteur - self.fy)

    def viser(self, i):
        self.cible = i
        self.rendre_visible(None, i)
        GLib.timeout_add(300, lambda: setattr(self, "cible", None))

    # -- souris et clavier --

    def _tirer_debut(self, geste, x, y):
        i = self._bord_en(x, y)
        if i >= 0:
            self._redimension = (i, self.largeurs[i])
        elif y <= self.entete and self.colonne_en(x) >= 0 and not self.tableau.capture and self.tableau.menu_selection and not self._plus_en(x, y):
            self._etendre = self.colonne_en(x)
        else:
            geste.set_state(Gtk.EventSequenceState.DENIED)

    def _tirer(self, geste, dx, _dy):
        if self._redimension and dx:
            geste.set_state(Gtk.EventSequenceState.CLAIMED)
            i, avant = self._redimension
            self._changer_largeur(i, max(30, int(avant + dx)))
        elif self._etendre >= 0:
            i = self.colonne_en(geste.get_start_point()[1] + dx)
            if i >= 0 and i != self._etendre:
                geste.set_state(Gtk.EventSequenceState.CLAIMED)
                self._choisir_titres(self._plage(self._etendre, i), prevenir=False)

    def _tirer_fin(self, *_):
        if self._etendre >= 0 and len(self.selection) > 1:
            self.tableau.selectionner(self.selection)
        self._redimension, self._etendre = None, -1

    def _plage(self, a, b) -> list[str]:
        return [s[0] for s in self.specs[min(a, b) : max(a, b) + 1]]

    def _choisir_titres(self, noms, prevenir=True):
        self.selection, self.case = noms, None
        self.queue_draw()
        if prevenir:
            self.tableau.selectionner(noms)
            annoncer(self, "Champs choisis : " + ", ".join(noms) if noms else "Aucun champ choisi")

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
        self._survoler(SUR_COIN if self._coin_en(x, y) else SUR_PLUS if self._plus_en(x, y) else self.colonne_en(x) if y <= self.entete and not bord else -1)

    def _clic(self, geste, n, x, y):
        bouton, t = geste.get_current_button(), self.tableau
        if bouton == 1 and self._coin_en(x, y):
            t.sur_recherche()
            return
        if bouton not in (1, 3) or not self.specs:
            return
        if y <= self.entete:
            self._clic_titre(geste, bouton, n, x, y)
            return
        self.grab_focus()
        i, ligne = self.colonne_en(x), self.ligne_en(y)
        if ligne < 0:
            return
        if i < 0:
            if x < self.num and bouton == 3 and t.menu_ligne:
                self.montrer_menu(t.menu_ligne(ligne), x, y)
            return
        if bouton == 1 and n == 2 and t.sur_double_clic and self._premier_clic:
            # Le premier clic a pu ouvrir la barre de formule et décaler la table : c'est sa case qui compte.
            case = self._premier_clic
            if case[0] < len(self.lignes) and case[1] < len(self.specs):
                t.sur_double_clic(*self.specs[case[1]][:2], self.valeur(*case))
            return
        if bouton == 3 and len(self.selection) > 1 and self.specs[i][0] in self.selection and t.menu_selection:
            self.montrer_menu(t.menu_selection(list(self.selection)), x, y)
            return
        self._premier_clic = (ligne, i)
        self.choisir(ligne, i, prevenir=bouton == 1)
        if bouton == 3:
            self._menu_case(x, y)

    def _clic_titre(self, geste, bouton, n, x, y):
        t = self.tableau
        if self._plus_en(x, y):
            t.sur_plus()
            return
        bord = self._bord_en(x, y)
        if bord >= 0 and bouton == 1:
            if n == 2:
                self._changer_largeur(bord, self._largeur_ideale(bord, 900))
            return
        i = self.colonne_en(x)
        if i < 0:
            return
        nom = self.specs[i][0]
        if t.capture and bouton == 1:
            t.capture(nom)
            return
        if not t.menu:
            return
        self.grab_focus()
        etat = geste.get_current_event_state()
        if bouton == 1 and etat & Gdk.ModifierType.CONTROL_MASK:
            self.ancre = i
            self._choisir_titres([c for c in self.selection if c != nom] if nom in self.selection else [*self.selection, nom])
            return
        if bouton == 1 and etat & Gdk.ModifierType.SHIFT_MASK:
            self._choisir_titres(self._plage(min(self.ancre, len(self.specs) - 1), i))
            return
        fleche = bouton == 1 and x >= self._x(i) + self.largeurs[i] - self.fleche_z - 4
        if fleche and t.sur_fleche:
            self.ouvrir_filtre(i)
            return
        if (bouton == 3 or fleche) and len(self.selection) > 1 and nom in self.selection:
            self.montrer_menu(t.menu_selection(list(self.selection)), x, self.entete)
            return
        self.ancre = i
        self._choisir_titres([nom], prevenir=bouton == 1 and not fleche)
        if bouton == 1 and n == 2 and t.sur_double_titre:
            t.sur_double_titre(nom)
        elif bouton == 3 or fleche:
            self.montrer_menu(t.menu(*self.specs[i][:2]), self._x(i), self.entete)

    def choisir(self, n, i, prevenir=True):
        self.case, self.selection, self.ancre = (n, i), [], i
        self.rendre_visible(n, i)
        self.queue_draw()
        if prevenir:
            self.tableau.selectionner([self.specs[i][0]])
        texte = self.texte_de(i, self.valeur(n, i))[0]
        annoncer(self, f"{self.specs[i][0]}, ligne {n + 1} : {texte}")

    def _menu_case(self, x, y):
        n, i = self.case
        if self.tableau.menu_valeur:
            menu = self.tableau.menu_valeur(*self.specs[i][:2], self.valeur(n, i))
            if menu:
                self.montrer_menu(menu, x, y)

    def montrer_menu(self, menu, x, y):
        if menu:
            self.montrer_bulle(MenuContextuel(menu, has_arrow=False, halign=Gtk.Align.START), x, y)

    def ouvrir_filtre(self, i):
        """Filtre à cases à cocher sous le titre d'une colonne."""
        self.rendre_visible(None, i)
        self.montrer_bulle(self.tableau.sur_fleche(*self.specs[i][:2]), self._x(i), self.entete)

    def montrer_bulle(self, bulle, x, y):
        self._fermer_menu()
        if not bulle:
            return
        self.popover = bulle
        bulle.set_parent(self)
        r = Gdk.Rectangle()
        r.x, r.y, r.width, r.height = int(x), int(y), 1, 1
        bulle.set_position(Gtk.PositionType.BOTTOM)
        bulle.set_pointing_to(r)
        bulle.popup()

    def _fermer_menu(self):
        if self.popover:
            self.popover.unparent()
            self.popover = None

    def _touche(self, _c, touche, _code, etat):
        if not self.lignes or not self.specs:
            return False
        if touche == Gdk.KEY_Escape and self.selection:
            self._choisir_titres([])
            return True
        n, i = self.case or (0, 0)
        ctrl = etat & Gdk.ModifierType.CONTROL_MASK
        if ctrl and touche in (Gdk.KEY_a, Gdk.KEY_A) and self.tableau.menu:
            self._choisir_titres([x[0] for x in self.specs])  # toutes celles que l'on voit
            return True
        page = max(int((self.get_height() - self.entete) // self.hauteur) - 1, 1)
        k = Gdk
        deplacements = {
            k.KEY_Up: (-1, 0), k.KEY_Down: (1, 0), k.KEY_Left: (0, -1), k.KEY_Right: (0, 1),
            k.KEY_Page_Up: (-page, 0), k.KEY_Page_Down: (page, 0), k.KEY_Home: (-(10**9) if ctrl else 0, -(10**9)), k.KEY_End: (10**9 if ctrl else 0, 10**9),
        }
        if touche == k.KEY_Down and etat & Gdk.ModifierType.ALT_MASK and self.tableau.sur_fleche and self.case:
            self.ouvrir_filtre(i)  # comme dans Excel
            return True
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
            v = self.valeur(n, i)
            self.get_clipboard().set("" if v is None else cellule(v, self.specs[i][1]))
            return True
        return False

    def _bulle(self, _w, x, y, clavier, bulle):
        if not clavier and self._coin_en(x, y):
            bulle.set_text("Chercher un champ (Ctrl+K)")
            return True
        if clavier or not self.specs:
            return False
        if self._plus_en(x, y):
            bulle.set_text("Ajouter un champ (Ctrl+=)")
            return True
        if (i := self.colonne_en(x)) < 0:
            return False
        layout, dispo = self.texte, self.largeurs[i] - 2 * self.marge_z
        if y <= self.entete:
            nom, layout = self.specs[i][0], self.gras
            texte = "\n".join(filter(None, (nom, self.infos.get(nom))))
            voir = nom in self.infos or self._largeur_texte(layout, nom) > dispo - self.fleche_z
        else:
            n = self.ligne_en(y)
            if n < 0 or self.valeur(n, i) is None:
                return False
            texte = cellule(self.valeur(n, i), self.specs[i][1])
            montre = self.texte_de(i, self.valeur(n, i))[0]
            voir = montre != texte or self._largeur_texte(layout, montre[:400]) > dispo
        if voir:
            bulle.set_text(texte[:2000])
        return voir


class Tableau(Gtk.ScrolledWindow):
    """La grille et ses barres de défilement.

    `sur_double_clic(colonne, type, valeur)`, `sur_plus()` et `sur_selection(colonnes)`
    sont des rappels. `menu(colonne, type)`, `menu_valeur(colonne, type, valeur)`,
    `menu_selection(colonnes)` et `menu_ligne(n)` donnent un `actions.Menu`, ou None.

    Tant que `capture` contient une fonction, un clic sur un titre l'appelle avec
    le nom de la colonne au lieu de la choisir.
    """

    def __init__(self, sur_double_clic=None, menu=None, menu_valeur=None, menu_selection=None, menu_ligne=None, sur_plus=None, sur_selection=None, sur_fleche=None, types=True):
        super().__init__(vexpand=True, hexpand=True, overlay_scrolling=False, css_classes=["grille"])
        self.sur_double_clic, self.sur_plus, self.sur_selection = sur_double_clic, sur_plus, sur_selection
        self.sur_fleche = sur_fleche
        self.sur_double_titre = None
        self.sur_recherche, self.recherche = None, ""  # la loupe au-dessus des numéros, et le mot cherché
        self.menu, self.menu_valeur, self.menu_selection, self.menu_ligne = menu, menu_valeur, menu_selection, menu_ligne
        self.colonnes: list = []  # toutes, même masquées, dans l'ordre des lignes
        self.lignes: list = []
        self.filtre = False
        self.viser: str | None = None  # colonne à rendre visible au prochain affichage
        self.capture = None
        self.grille = Grille(self, types)
        self.set_child(self.grille)

    def capturer(self, fonction):
        """Active ou arrête (None) le choix de colonnes par clic sur leur titre."""
        self.capture = fonction
        self.grille.queue_draw()

    def selectionner(self, noms):
        if self.sur_selection:
            self.sur_selection(list(noms))

    @property
    def affichees(self) -> list[str]:
        """Colonnes montrées, dans l'ordre de l'écran."""
        return [s[0] for s in self.grille.specs]

    def montrer(self, colonnes: list, lignes: list, codes=None, masquer=(), figer=(), lignes_figees=0, filtrees=(), filtre=False, calculees=(), infos=None, neuf=False):
        """`codes` associe un nom de colonne à son format. Les colonnes figées passent à gauche. `neuf` revient en haut."""
        codes = codes or {}
        if neuf:
            for a in (self.get_hadjustment(), self.get_vadjustment()):
                a.set_value(0)
        self.colonnes, self.lignes, self.filtre = [list(c) for c in colonnes], lignes, filtre
        noms = [c[0] for c in colonnes]
        gauche = [noms.index(c) for c in figer if c in noms and c not in masquer]
        reste = [i for i, c in enumerate(noms) if c not in masquer and i not in set(gauche)]
        ordre = gauche + reste
        coupures = [k for k, i in enumerate(ordre) if i + 1 < len(noms) and noms[i + 1] in masquer]
        self.grille.charger(
            [(noms[i], colonnes[i][1], codes.get(noms[i], "")) for i in ordre], lignes, ordre, (lignes_figees, len(gauche)), filtrees, calculees, infos, coupures
        )
        if self.viser:
            nom, self.viser = self.viser, None
            if nom in self.affichees:
                self.grille.viser(self.affichees.index(nom))
