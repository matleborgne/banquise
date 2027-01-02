"""Aperçu d'un fichier à largeur fixe, où l'on trace les colonnes à la souris."""

from __future__ import annotations

from gi.repository import Adw, Gdk, Graphene, Gtk, Pango

from . import zoom

REGLE = 22  # hauteur de la règle graduée
MARGE = 8
PRISE = 6  # pixels autour d'un trait pour l'attraper


class Decoupe(Gtk.Widget):
    """Un clic pose un trait ou le retire, un glisser le déplace. `sur_change(coupes)` suit chaque changement."""

    __gtype_name__ = "BanquiseDecoupe"

    def __init__(self, sur_change):
        super().__init__(focusable=True, overflow=Gtk.Overflow.HIDDEN, has_tooltip=True)
        self.sur_change = sur_change
        self.lignes: list[str] = []
        self.sautees = 0  # premières lignes affichées en gris
        self.coupes = [0]  # début de chaque colonne ; la première commence toujours à 0
        self.survol = -1
        self.pris = None  # rang du trait que l'on déplace
        self.curseur = 1  # place du trait posé au clavier
        self.texte = self.create_pango_layout("0")
        self.texte.set_font_description(Pango.FontDescription.from_string("Monospace 10"))
        self.petit = self.create_pango_layout("0")
        self.petit.set_font_description(Pango.FontDescription.from_string("Sans 7"))
        self._mesurer()
        tirer = Gtk.GestureDrag()
        tirer.connect("drag-begin", self._debut)
        tirer.connect("drag-update", self._tirer)
        tirer.connect("drag-end", self._fin)
        self.add_controller(tirer)
        souris = Gtk.EventControllerMotion()
        souris.connect("motion", self._souris)
        souris.connect("leave", lambda *_: self._survoler(-1))
        self.add_controller(souris)
        touches = Gtk.EventControllerKey()
        touches.connect("key-pressed", self._touche)
        self.add_controller(touches)
        self.connect("query-tooltip", self._bulle)
        self.connect("notify::has-focus", lambda *_: self.queue_draw())
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Découpe des colonnes : flèches pour se placer, Entrée pour poser ou retirer un trait"])

    def _mesurer(self):
        """Les tailles suivent le zoom."""
        self.police = self.get_pango_context().get_serial()
        for t in (self.texte, self.petit):
            t.context_changed()
        self.texte.set_text("0" * 100, -1)
        self.pas, self.haut = self.texte.get_size()[0] / Pango.SCALE / 100, self.texte.get_pixel_size()[1] + 2
        self.regle = zoom.px(REGLE)

    @property
    def largeur(self) -> int:
        """Nombre de caractères de la ligne la plus longue."""
        return max(map(len, self.lignes), default=0)

    def montrer(self, lignes, coupes, sautees=0):
        self.lignes, self.coupes, self.sautees = lignes, sorted(set(coupes) | {0}), sautees
        self.queue_resize()
        self.queue_draw()

    def do_measure(self, sens, _pour):
        if self.police != self.get_pango_context().get_serial():
            self._mesurer()
        if sens == Gtk.Orientation.HORIZONTAL:
            n = int(2 * MARGE + self.largeur * self.pas) + 1
        else:
            n = self.regle + len(self.lignes) * self.haut + 4
        return n, n, -1, -1

    def _x(self, c) -> float:
        return MARGE + c * self.pas

    def _place(self, x) -> int:
        return min(max(round((x - MARGE) / self.pas), 1), max(self.largeur - 1, 1))

    def _trait_en(self, x) -> int | None:
        return next((i for i, c in enumerate(self.coupes) if i and abs(self._x(c) - x) <= PRISE), None)

    def basculer(self, c):
        """Pose un trait avant ce caractère, ou le retire."""
        self.coupes = [x for x in self.coupes if x != c] if c in self.coupes else sorted([*self.coupes, c])
        self.queue_draw()
        self.sur_change(self.coupes)

    def _debut(self, _g, x, _y):
        self.grab_focus()
        self.depart, self.pris, self.bouge = x, self._trait_en(x), False

    def _tirer(self, _g, dx, _dy):
        if self.pris is None or not self.bouge and abs(dx) < 3:
            return
        self.bouge = True
        avant = self.coupes[self.pris - 1] + 1
        apres = self.coupes[self.pris + 1] - 1 if self.pris + 1 < len(self.coupes) else self.largeur - 1
        self.coupes[self.pris] = min(max(self._place(self.depart + dx), avant), max(apres, avant))
        self.queue_draw()

    def _fin(self, _g, _dx, _dy):
        if self.bouge:
            self.sur_change(self.coupes)
        elif self.largeur > 1:
            self.basculer(self.coupes[self.pris] if self.pris else self._place(self.depart))
        self.pris = None

    def _survoler(self, c):
        if c != self.survol:
            self.survol = c
            self.queue_draw()

    def _souris(self, _c, x, _y):
        self.set_cursor(Gdk.Cursor.new_from_name("col-resize" if self._trait_en(x) else "crosshair"))
        self._survoler(self._place(x) if self.largeur > 1 else -1)

    def _touche(self, _c, touche, _code, _etat):
        if touche in (Gdk.KEY_Left, Gdk.KEY_Right):
            self.curseur = min(max(self.curseur + (1 if touche == Gdk.KEY_Right else -1), 1), max(self.largeur - 1, 1))
        elif touche in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space) and self.largeur > 1:
            self.basculer(self.curseur)
        else:
            return False
        self.queue_draw()
        return True

    def _bulle(self, _w, x, _y, clavier, bulle):
        if clavier or not self.lignes:
            return False
        i = self._trait_en(x)
        c = self.coupes[i] if i else self._place(x)
        bulle.set_text(f"Trait avant le caractère {c + 1} : " + ("glisser pour le déplacer, cliquer pour le retirer" if i else "cliquer pour couper ici"))
        return True

    def do_snapshot(self, s):
        style = Adw.StyleManager.get_default()

        def couleur(texte, alpha=1.0):
            c = Gdk.RGBA()
            c.parse(texte)
            c.alpha = alpha
            return c

        sombre = style.get_dark()
        encre, fond = couleur("#ffffff" if sombre else "#2e2e33"), couleur("#1d1d20" if sombre else "#ffffff")
        pale = couleur("#ffffff" if sombre else "#2e2e33", 0.45)
        accent = style.get_accent_color_rgba()
        w, h = self.get_width(), self.get_height()

        def rect(x, y, a, b, c):
            s.append_color(c, Graphene.Rect().init(x, y, a, b))

        def ecrire(layout, texte, x, y, c):
            layout.set_text(texte, -1)
            s.save()
            s.translate(Graphene.Point().init(x, y))
            s.append_layout(layout, c)
            s.restore()

        rect(0, 0, w, h, fond)
        bande = accent.copy()
        bande.alpha = 0.09
        bornes = [*self.coupes, self.largeur]
        for i in range(0, len(self.coupes), 2):  # une colonne sur deux est teintée
            rect(self._x(bornes[i]), self.regle, (bornes[i + 1] - bornes[i]) * self.pas, h, bande)
        rect(0, self.regle - 1, w, 1, couleur("#808080", 0.4))
        for c in range(0, self.largeur + 1, 5):
            rect(self._x(c), self.regle - (8 if c % 10 == 0 else 4), 1, 7 if c % 10 == 0 else 3, pale)
            if c % 10 == 0:
                ecrire(self.petit, str(c), self._x(c) + 3, 2, pale)
        for n, ligne in enumerate(self.lignes):
            ecrire(self.texte, ligne, MARGE, self.regle + n * self.haut + 2, pale if n < self.sautees else encre)
        for c in self.coupes[1:]:
            rect(self._x(c) - 1, 4, 2, h, accent)
            rect(self._x(c) - 4, 4, 8, 8, accent)
        if self.survol > 0 and self.survol not in self.coupes and self.pris is None:
            rect(self._x(self.survol), self.regle, 1, h, pale)
        if self.has_focus():
            rect(self._x(self.curseur) - 3, self.regle - 5, 6, 5, encre)

