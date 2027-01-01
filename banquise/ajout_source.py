"""Ajouter à une totalisation d'autres colonnes de la table de départ."""

from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from .affichage import numerique
from .choix import elargir
from .operations import FONCTIONS_GROUPE, libelle_type
from .outils import FenetreOutil, barre_choix, teinter
from .script import nom_libre

FONCTIONS = [f for f in FONCTIONS_GROUPE if f[0] != "len"]


class AjoutSource(FenetreOutil):
    """Chaque colonne cochée est totalisée ; `valider(calculs)` reçoit les calculs à ajouter."""

    def __init__(self, table, colonnes, pris, calculs, valider):
        super().__init__(f"Ajouter depuis {table}", 560, 620, "ajout_source")
        teinter(self, "calculer")
        self.pris, self.valider = set(pris), valider
        self.choisies: list[str] = []
        self.lignes = {}
        # Le calcul déjà utilisé dans la totalisation est repris pour les nombres.
        connus = [c["fonction"] for c in calculs if c["fonction"] != "len"]
        defaut = connus[0] if connus and len(set(connus)) == 1 else "sum"
        deja = {c["colonne"] for c in calculs}
        self.bouton = Gtk.Button(label="Ajouter", css_classes=["suggested-action"], sensitive=False)
        self.bouton.connect("clicked", lambda *_: (self.valider(self.calculs()), self.close()))
        recherche = Gtk.SearchEntry(placeholder_text="Rechercher un champ")
        recherche.connect("search-changed", lambda *_: self.liste.invalidate_filter())
        self.liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list", "dense"], valign=Gtk.Align.START)
        self.liste.set_filter_func(lambda r: recherche.get_text().lower() in r.nom.lower())
        # Celles qui manquent d'abord, nombres en tête : ce sont elles que l'on vient chercher.
        for c, t in sorted(colonnes, key=lambda x: (x[0] in deja, not numerique(x[1]))):
            coche = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            detail = libelle_type(t) + (", déjà dans la totalisation" if c in deja else "")
            ligne = Adw.ActionRow(title=GLib.markup_escape_text(c), subtitle=detail, activatable_widget=coche)
            ligne.nom = c
            possibles = FONCTIONS if numerique(t) else [f for f in FONCTIONS if f[0] in ("first", "count", "n_unique", "min", "max")]
            fonction = elargir(Gtk.DropDown.new_from_strings([x[1] for x in possibles]))
            fonction.set_valign(Gtk.Align.CENTER)
            fonction.set_sensitive(False)
            cles = [f[0] for f in possibles]
            fonction.set_selected(cles.index(defaut if defaut in cles and numerique(t) else "sum" if numerique(t) else "first"))
            coche.connect("toggled", self._bascule, c)
            ligne.add_prefix(coche)
            ligne.add_suffix(fonction)
            self.lignes[c] = (coche, fonction, cles)
            self.liste.append(ligne)
        corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9, margin_top=12, margin_bottom=12, margin_start=18, margin_end=18)
        corps.append(Gtk.Label(label="Cochez les champs à ajouter, et choisissez leur calcul.", xalign=0, wrap=True))
        corps.append(recherche)
        corps.append(Gtk.ScrolledWindow(child=self.liste, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False))
        vue = Adw.ToolbarView(content=corps)
        vue.add_top_bar(barre_choix(self, self.bouton))
        self.set_content(vue)

    def _bascule(self, coche, c):
        (self.choisies.append if coche.get_active() else self.choisies.remove)(c)
        self.lignes[c][1].set_sensitive(coche.get_active())
        self.bouton.set_sensitive(bool(self.choisies))

    def calculs(self) -> list[dict]:
        pris, sortie = set(self.pris), []
        for c in self.choisies:
            _, fonction, cles = self.lignes[c]
            f = cles[fonction.get_selected()]
            nom = nom_libre(c if c not in pris else f"{c}_{f}", pris)
            pris.add(nom)
            sortie.append({"fonction": f, "colonne": c, "nom": nom})
        return sortie
