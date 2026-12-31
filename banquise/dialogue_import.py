"""Ouverture d'un fichier CSV ou Excel : réglages proposés, puis confirmés."""

from __future__ import annotations

import os
import threading

from gi.repository import Adw, GLib, Gtk

from . import conversion, importer
from .affichage import taille
from .formulaires import FormatDate, _combo
from .formule import chaine
from .operations import identifiant
from .outils import FenetreOutil, barre_choix
from .script import nom_libre
from .tableau import Tableau

TYPES = [("String", "Texte"), ("Int64", "Entier"), ("Float64", "Décimal")] + [
    (f"Date|{f}", "Date " + f.replace("%d", "jj").replace("%m", "mm").replace("%Y", "aaaa")) for f, _, _ in importer.FORMATS_DATE
]
AUTRE = "Date|autre"


class DialogueImport(FenetreOutil):
    """`valider(ligne_de_script, nom)` est appelé quand l'utilisateur confirme."""

    def __init__(self, chemin: str, pris, valider, lecture=None, nom=None, feuilles=None):
        super().__init__(os.path.basename(chemin), 1240, 800 if feuilles is None else 440, "import" if feuilles is None else "import_excel")
        self.chemin, self.valider = chemin, valider
        self.lecture, self.feuilles = None, feuilles
        self.edition = nom is not None
        base = identifiant(os.path.splitext(os.path.basename(chemin))[0])
        self.tour = 0

        self.bouton = Gtk.Button(label="Modifier" if self.edition else "Ouvrir", css_classes=["suggested-action"], sensitive=False)
        self.bouton.connect("clicked", self._appliquer)
        barre = barre_choix(self, self.bouton)
        barre.set_title_widget(Adw.WindowTitle(title=os.path.basename(chemin), subtitle=taille(os.path.getsize(chemin))))

        self.corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        self.nom = Adw.EntryRow(title="Nom de la table", text=nom or nom_libre(base, pris))
        self.nom.connect("changed", self._nom_change)
        self.reglages = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.reglages.append(self.nom)
        self.corps.append(self.reglages)
        self.message = Gtk.Label(xalign=0, wrap=True, visible=False, css_classes=["error"])
        self.corps.append(self.message)
        defil = Gtk.ScrolledWindow(child=self.corps, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False, hexpand=True)
        # Réglages à gauche, aperçu à droite : les deux profitent d'une grande fenêtre.
        self.cotes = Gtk.Paned(start_child=defil, shrink_start_child=False, shrink_end_child=False, position=540)
        vue = Adw.ToolbarView(content=self.cotes)
        vue.add_top_bar(barre)
        self.set_content(vue)
        self.set_default_widget(self.bouton)

        if feuilles is not None:
            self.feuille = _combo("Feuille", [(f, f) for f in feuilles])
            self.reglages.append(self.feuille)
            self.tout_texte = Adw.SwitchRow(title="Tout importer en texte", subtitle="Vous choisirez les types ensuite, avec Colonnes puis Convertir")
            self.reglages.append(self.tout_texte)
            self.bouton.set_sensitive(True)
            return
        self.encodage = _combo("Encodage", importer.ENCODAGES, None, self._relire)
        self.separateur = _combo("Séparateur", importer.SEPARATEURS, None, self._relire)
        self.virgule = _combo("Décimales", [(True, "Virgule : 1,5"), (False, "Point : 1.5")], None, self._relire)
        for w in (self.encodage, self.separateur, self.virgule):
            self.reglages.append(w)
        self.apercu = Tableau(types=False)
        self.apercu.set_size_request(300, 200)
        self.cotes.set_end_child(self.apercu)
        tete = Gtk.Box(spacing=6)
        tete.append(Gtk.Label(label="Type des colonnes", xalign=0, hexpand=True, css_classes=["heading"]))
        texte = Gtk.Button(label="Tout en texte", tooltip_text="Garder chaque valeur telle qu'elle est écrite. Vous choisirez les types ensuite, avec Colonnes puis Convertir.")
        texte.connect("clicked", lambda *_: self._types(lambda _c: "String"))
        proposes = Gtk.Button(label="Types proposés", tooltip_text="Revenir aux types devinés")
        proposes.connect("clicked", lambda *_: self._types(self._cle_type))
        tete.append(texte)
        tete.append(proposes)
        self.corps.append(tete)
        self.types = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.corps.append(self.types)
        self.combos = []
        self.initial = lecture
        self._charge = True
        self._analyser(*((lecture.encodage, lecture.separateur, lecture.virgule) if lecture else ()))

    def _nom_change(self, *_):
        self.bouton.set_sensitive(self._nom_valide() and (self.lecture is not None or self.feuilles is not None))

    def _nom_valide(self):
        n = self.nom.get_text().strip()
        return n.isidentifier() and n not in ("pl", "en_utf8")

    def _relire(self):
        if not self._charge:
            self._analyser(self.encodage.valeur(), self.separateur.valeur(), self.virgule.valeur())

    def _analyser(self, *reglages):
        self.tour += 1
        tour = self.tour
        self.bouton.set_sensitive(False)

        def travail():
            try:
                r = importer.analyser(self.chemin, *reglages)
            except (OSError, UnicodeError, importer.ImportErreur) as e:
                r = e
            GLib.idle_add(self._analyse, r, tour)

        threading.Thread(target=travail, daemon=True).start()

    def _analyse(self, r, tour):
        if tour != self.tour:
            return
        self.message.set_visible(isinstance(r, Exception))
        if isinstance(r, Exception):
            self.message.set_label(str(r))
            return
        if self.initial:
            connus = {c.nom: c for c in self.initial.colonnes}
            r.colonnes = [connus.get(c.nom, c) for c in r.colonnes]
            r.nuls = self.initial.nuls
            self.initial = None
        self.lecture, self._charge = r, True
        for combo, choix, v in (
            (self.encodage, importer.ENCODAGES, r.encodage),
            (self.separateur, importer.SEPARATEURS, r.separateur),
            (self.virgule, [(True, ""), (False, "")], r.virgule),
        ):
            combo.set_selected([c[0] for c in choix].index(v))
        self._charge = False
        n = len(r.colonnes)
        self.apercu.montrer([[c.nom, "String"] for c in r.colonnes], [(x + [None] * n)[:n] for x in r.apercu[:200]])
        self.types.remove_all()
        self.combos = []
        for c in r.colonnes:
            choix = list(TYPES)
            cle = self._cle_type(c)
            if c.type == "Datetime":
                choix.append((cle, "Date et heure"))
            elif cle not in dict(choix):
                choix.append((cle, "Date " + conversion.modele(c.format)))
            choix.append((AUTRE, "Date, autre format…"))
            combo = _combo(GLib.markup_escape_text(c.nom or "(sans nom)"), choix, cle)
            combo.set_subtitle(c.note)
            combo.cles = [x[0] for x in choix]
            self.combos.append(combo)
            self.types.append(combo)
            combo.format = None
            combo.connect("notify::selected", self._format_libre, len(self.combos) - 1)
        self._nom_change()

    @staticmethod
    def _cle_type(c) -> str:
        return f"{c.type}|{c.format}" if c.format else c.type

    def _format_libre(self, combo, _p, i):
        """Une ligne pour écrire le format, sous la colonne, seulement si on la demande."""
        if combo.valeur() == AUTRE and not combo.format:
            exemples = [x[i] for x in self.lecture.apercu[:500] if i < len(x) and x[i]]
            combo.format = FormatDate(conversion.deviner(exemples))
            combo.format.set_title(f"Format de la date, écrite {exemples[0][:30]}" if exemples else "Format de la date")
            self.types.insert(combo.format, combo.get_index() + 1)
        if combo.format:
            combo.format.set_visible(combo.valeur() == AUTRE)

    def _types(self, choisir):
        """Change le type de toutes les colonnes d'un coup."""
        if self.lecture:
            for c, combo in zip(self.lecture.colonnes, self.combos, strict=True):
                combo.set_selected(combo.cles.index(choisir(c)))

    def _appliquer(self, *_):
        nom = self.nom.get_text().strip()
        if self.feuilles is not None:
            texte = ", infer_schema_length=0" if self.tout_texte.get_active() else ""
            ligne = f"{nom} = pl.read_excel({chaine(self.chemin)}, sheet_name={chaine(self.feuille.valeur())}{texte}).lazy()"
        else:
            for c, combo in zip(self.lecture.colonnes, self.combos, strict=True):
                c.type, _, c.format = combo.valeur().partition("|")
                if c.format == "autre":
                    try:
                        c.format = conversion.strf(combo.format.valeur())
                    except conversion.ConversionErreur as e:
                        self.message.set_label(f"{c.nom} : {e}")
                        self.message.set_visible(True)
                        combo.format.grab_focus()
                        return
                    c.type = "Datetime" if "%H" in c.format else "Date"
            ligne = importer.ecrire(nom, self.lecture)
        self.valider(ligne, nom)
        self.close()
