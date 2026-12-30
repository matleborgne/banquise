"""Choix du format d'affichage d'une colonne."""

from __future__ import annotations

import datetime as dt

from gi.repository import Adw, GLib, Gtk

from . import formats
from .formulaires import _combo


class DialogueFormat(Adw.Dialog):
    """`valider(code, toutes)` reçoit le format, vide pour revenir à l'automatique."""

    def __init__(self, colonne, dtype, code, exemples, valider):
        super().__init__(title=f"Format de « {colonne} »", content_width=480)
        self.dtype, self.valider = dtype, valider
        self.date = formats.genre(dtype) == "date"
        self._auto = False
        page = Adw.PreferencesPage()
        self.apercu = Gtk.Label(css_classes=["title-3", "numeric"], justify=Gtk.Justification.CENTER, wrap=True, margin_top=6, margin_bottom=6)
        g = Adw.PreferencesGroup()
        g.add(self.apercu)
        page.add(g)
        g = Adw.PreferencesGroup()
        if self.date:
            self.exemples = exemples[:1] or [dt.datetime.now().replace(microsecond=0).isoformat()]
            choix = formats.DATES_HEURES if dtype.startswith("Datetime") else formats.DATES
            initial = code if formats.compiler(code, dtype) else choix[0]
            exemple = dt.datetime.now().isoformat()
            self.modele = _combo("Modèle", [(c, formats.date(c)(exemple)[0]) for c in choix] + [("", "Personnalisé")], initial if initial in choix else "", self._depuis_choix)
            g.add(self.modele)
        else:
            positif = next((v for v in exemples if float(v) > 0), 1234.567)
            negatif = next((v for v in exemples if float(v) < 0), -1000)
            self.exemples = [positif, negatif]
            initial = code if formats.compiler(code, dtype) else formats.composer(0 if "Int" in dtype else 2, True, "", "simple")
            decimales, milliers, symbole, negatifs = formats.decomposer(initial) or (2, True, "", "simple")
            self.decimales = Adw.SpinRow.new_with_range(0, 10, 1)
            self.decimales.set_title("Décimales")
            self.decimales.set_value(decimales)
            self.decimales.connect("notify::value", lambda *_: self._depuis_choix())
            self.milliers = Adw.SwitchRow(title="Séparer les milliers", active=milliers)
            self.milliers.connect("notify::active", lambda *_: self._depuis_choix())
            self.symbole = _combo("Symbole", formats.SYMBOLES, symbole, self._depuis_choix)
            self.negatifs = _combo("Nombres négatifs", formats.NEGATIFS, negatifs, self._depuis_choix)
            for w in (self.decimales, self.milliers, self.symbole, self.negatifs):
                g.add(w)
        page.add(g)
        aide = "j, m, a, h et s, par exemple jjjj j mmmm aaaa" if self.date else 'Comme dans Excel, par exemple # ##0,00 "pièces" ou 0,00E+00'
        g = Adw.PreferencesGroup(description=aide)
        self.code = Adw.EntryRow(title="Code du format", text=initial, activates_default=True)
        self.code.connect("changed", self._depuis_code)
        g.add(self.code)
        page.add(g)
        g = Adw.PreferencesGroup()
        self.toutes = Adw.SwitchRow(title=f"Appliquer à toutes les colonnes de {'dates' if self.date else 'nombres'}", subtitle="De la table affichée")
        g.add(self.toutes)
        page.add(g)

        annuler = Gtk.Button(label="Annuler")
        annuler.connect("clicked", lambda *_: self.close())
        self.bouton = Gtk.Button(label="Appliquer", css_classes=["suggested-action"])
        self.bouton.connect("clicked", lambda *_: self._finir(self.code.get_text().strip()))
        barre = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        barre.pack_start(annuler)
        barre.pack_end(self.bouton)
        vue = Adw.ToolbarView(content=page)
        vue.add_top_bar(barre)
        if code:
            retirer = Gtk.Button(label="Revenir à l'affichage automatique", css_classes=["flat"], margin_top=6, margin_bottom=6, halign=Gtk.Align.CENTER)
            retirer.connect("clicked", lambda *_: self._finir(""))
            vue.add_bottom_bar(retirer)
        self.set_child(vue)
        self.set_default_widget(self.bouton)
        self._montrer()

    def _depuis_choix(self):
        if self._auto:
            return
        if self.date:
            code = self.modele.valeur()
            if not code:
                self.code.grab_focus()
                return
        else:
            code = formats.composer(int(self.decimales.get_value()), self.milliers.get_active(), self.symbole.valeur(), self.negatifs.valeur())
        self._auto = True
        self.code.set_text(code)
        self._auto = False
        self._montrer()

    def _depuis_code(self, *_):
        if self._auto:
            return
        self._auto = True
        code = self.code.get_text().strip()
        if self.date:
            choix = formats.DATES_HEURES if self.dtype.startswith("Datetime") else formats.DATES
            self.modele.set_selected(choix.index(code) if code in choix else len(choix))
        elif d := formats.decomposer(code):
            self.decimales.set_value(d[0])
            self.milliers.set_active(d[1])
            self.symbole.set_selected([s for s, _ in formats.SYMBOLES].index(d[2]))
            self.negatifs.set_selected([n for n, _ in formats.NEGATIFS].index(d[3]))
        self._auto = False
        self._montrer()

    def _montrer(self):
        try:
            f = (formats.date if self.date else formats.nombre)(self.code.get_text().strip())
        except formats.FormatErreur as e:
            self.code.add_css_class("error")
            self.apercu.set_label(str(e))
            self.bouton.set_sensitive(False)
            return
        self.code.remove_css_class("error")
        self.bouton.set_sensitive(True)
        morceaux = []
        for v in self.exemples:
            texte, rouge = f(v)
            texte = GLib.markup_escape_text(texte)
            morceaux.append(f'<span foreground="#c01c28">{texte}</span>' if rouge else texte)
        self.apercu.set_markup("     ".join(morceaux))

    def _finir(self, code):
        self.valider(code, self.toutes.get_active())
        self.close()
