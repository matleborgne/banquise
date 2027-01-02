"""Ouverture d'un fichier de données : réglages proposés, puis confirmés."""

from __future__ import annotations

import os
import threading

from gi.repository import Adw, GLib, Gtk

from . import conversion, importer, sources, zoom
from .affichage import numerique, taille
from .choix import elargir
from .decoupe import Decoupe
from .formulaires import FormatDate, _combo
from .importer import IGNORER
from .operations import identifiant, libelle_type
from .outils import FenetreOutil, barre_choix, teinter
from .script import AIDES, nom_libre
from .tableau import Tableau

TYPES = [("String", "Texte"), ("Int64", "Entier"), ("Float64", "Décimal")] + [
    (f"Date|{f}", "Date " + f.replace("%d", "jj").replace("%m", "mm").replace("%Y", "aaaa")) for f, _, _ in importer.FORMATS_DATE
]
AUTRE = "Date|autre"
SAUTER = (IGNORER, "Ne pas importer")
FORMATS = [("csv", "Délimité par un caractère"), ("fixe", "Largeur fixe")]
# Réglages montrés pour chaque genre de fichier, en plus de ceux que tous partagent.
REGLAGES = {
    "csv": {"encodage", "separateur", "virgule", "sauter", "entete"}, "fixe": {"encodage", "virgule", "sauter", "entete"},
    "excel": {"choix", "sauter", "entete"}, "json": {"choix"}, "xml": {"choix", "virgule"}, "sqlite": {"choix"}, "dbf": {"encodage"},
}
CHOIX = {"excel": ("feuille", "Feuille"), "json": ("chemin", "Liste à lire"), "xml": ("balise", "Une ligne par"), "sqlite": ("table", "Table de la base")}
ENCODAGES_DBF = [("cp1252", "Windows (cp1252)"), ("cp850", "DOS (cp850)"), ("cp437", "DOS américain (cp437)"), ("utf-8", "UTF-8")]
LIGNES_DECOUPE = 40


def _spin(titre, detail, rappel):
    ligne = Adw.SpinRow.new_with_range(0, 100_000, 1)
    ligne.set_title(titre)
    ligne.set_subtitle(detail)
    ligne.connect("notify::value", lambda *_: rappel())
    return ligne


class DialogueImport(FenetreOutil):
    """`valider(ligne_de_script, nom)` est appelé quand l'utilisateur confirme.

    `genre` : « texte », ou l'un de ceux de `sources`. `demander(requete, rappel)` interroge le moteur, qui lit tout sauf les CSV.
    `lecture` est la Lecture ou la Source d'une étape à modifier.
    """

    def __init__(self, chemin: str, pris, valider, lecture=None, nom=None, genre="texte", demander=None):
        super().__init__(os.path.basename(chemin), 1240, 820, "import")
        teinter(self, "donnees")
        self.chemin, self.valider, self.demander = chemin, valider, demander
        self.genre = None if genre == "texte" else genre  # None : pas encore deviné
        self.lecture = None
        self.edition = nom is not None
        self.initial = lecture
        self.options: dict = {}
        self.tour, self.attente, self._charge = 0, 0, True
        self.lignes: list[str] = []  # début du fichier, pour la découpe
        self.noms: dict[int, str] = {}  # largeur fixe : début d'une colonne -> nom écrit par l'utilisateur
        self.titres = None  # noms lus sur la première ligne
        self.combos = []

        self.bouton = Gtk.Button(label="Modifier" if self.edition else "Ouvrir", css_classes=["suggested-action"], sensitive=False)
        self.bouton.connect("clicked", self._appliquer)
        barre = barre_choix(self, self.bouton)
        barre.set_title_widget(Adw.WindowTitle(title=os.path.basename(chemin), subtitle=taille(os.path.getsize(chemin))))

        self.corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        base = identifiant(os.path.splitext(os.path.basename(chemin))[0])
        self.nom = Adw.EntryRow(title="Nom de la table", text=nom or nom_libre(base, pris))
        self.nom.connect("changed", self._nom_change)
        self.reglages = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.corps.append(self.reglages)
        self.format = _combo("Format", FORMATS, None, self._changer_format)
        self.encodage = _combo("Encodage", ENCODAGES_DBF if genre == "dbf" else importer.ENCODAGES, None, lambda: self._relire("encodage"))
        self.separateur = _combo("Séparateur", importer.SEPARATEURS, None, lambda: self._relire("separateur"))
        self.virgule = _combo("Décimales", [(True, "Virgule : 1,5"), (False, "Point : 1.5")], None, lambda: self._relire("virgule"))
        self.choix = elargir(Adw.ComboRow(title=CHOIX.get(genre, ("", ""))[1]))
        self.choix.connect("notify::selected", lambda *_: self._relire("choix"))
        self.choix_cles: list = []
        self.sauter = _spin("Lignes à sauter", "Avant les titres", lambda: self._relire("sauter"))
        self.entete = Adw.SwitchRow(title="Titres sur la première ligne lue")
        self.entete.connect("notify::active", lambda *_: self._relire("entete"))
        self.sauter_colonnes = _spin("Colonnes à sauter", "À gauche du tableau", self._sauter_colonnes)
        self.proposees: dict = {}  # premières propositions, rappelées sous les réglages
        for w in (self.nom, self.format, self.choix, self.encodage, self.separateur, self.virgule, self.sauter, self.entete, self.sauter_colonnes):
            self.reglages.append(w)
        self.message = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.corps.append(self.message)
        defil = Gtk.ScrolledWindow(child=self.corps, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False, hexpand=True)

        self.apercu = Tableau(types=False)
        self.apercu.set_size_request(zoom.px(300), zoom.px(160))
        self.decoupe = Decoupe(self._coupes_changees)
        aide = Gtk.Label(label="Cliquez entre deux caractères pour couper, glissez un trait pour le déplacer, cliquez dessus pour le retirer.", xalign=0, ellipsize=3,
                         css_classes=["caption", "dim-label"], margin_start=9, margin_end=9, margin_top=6, margin_bottom=6)
        self.zone_decoupe = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.zone_decoupe.append(aide)
        self.zone_decoupe.append(Gtk.ScrolledWindow(child=self.decoupe, vexpand=True, min_content_height=zoom.px(150), overlay_scrolling=False))
        droite = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, start_child=self.zone_decoupe, end_child=self.apercu, shrink_start_child=False, shrink_end_child=False, position=380)
        # Réglages à gauche, aperçu à droite : les deux profitent d'une grande fenêtre.
        cotes = Gtk.Paned(start_child=defil, end_child=droite, shrink_start_child=False, shrink_end_child=False, position=540)
        vue = Adw.ToolbarView(content=cotes)
        vue.add_top_bar(barre)
        self.set_content(vue)
        self.set_default_widget(self.bouton)

        tete = Gtk.Box(spacing=6)
        tete.append(Gtk.Label(label="Type des champs", xalign=0, hexpand=True, css_classes=["heading"]))
        texte = Gtk.Button(label="Tout en texte", tooltip_text="Garder chaque valeur telle qu'elle est écrite. Vous choisirez les types ensuite, avec le menu « Champ », puis « Changer le type ».")
        texte.connect("clicked", lambda *_: self._types(lambda _c: "String"))
        proposes = Gtk.Button(label="Types proposés", tooltip_text="Revenir aux types devinés d'après le nom et le contenu")
        proposes.connect("clicked", lambda *_: self._types(self._cle_type))
        tete.append(texte)
        tete.append(proposes)
        self.corps.append(tete)
        self.types = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.corps.append(self.types)

        self._montrer_reglages()
        if isinstance(lecture, sources.Source):
            self.genre, self.options = lecture.genre, dict(lecture.options)
            if self.genre == "fixe":
                self._lire_lignes()
            else:
                self._demander_source()
        elif lecture:
            self.genre = "csv"
            self._analyser(lecture.encodage, lecture.separateur, lecture.virgule, lecture.sauter, lecture.entete)
        elif self.genre:
            self._demander_source()
        else:
            self._analyser()

    def _montrer_reglages(self):
        montres = REGLAGES.get("json" if self.genre == "ndjson" else self.genre, set())
        for nom in ("encodage", "separateur", "virgule", "sauter", "entete", "choix"):
            getattr(self, nom).set_visible(nom in montres and (nom != "choix" or len(self.choix_cles) > 1))
        self.format.set_visible(self.genre in ("csv", "fixe") and not self.edition)
        self.zone_decoupe.set_visible(self.genre == "fixe")

    def _nom_change(self, *_):
        self.bouton.set_sensitive(self._nom_valide() and self.lecture is not None and not self.attente)

    def _nom_valide(self):
        n = self.nom.get_text().strip()
        return n.isidentifier() and n not in ("pl", "lf", *AIDES)

    def _dire(self, texte="", erreur=False):
        self.message.set_visible(bool(texte))
        self.message.set_label(texte)
        self.message.set_css_classes(["error"] if erreur else ["dim-label"])

    def close(self):
        self.tour += 1  # une lecture encore en cours n'écrira plus rien
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        super().close()

    # -- lecture du fichier -------------------------------------------------------

    def _changer_format(self):
        if self._charge:
            return
        self.genre, self.options, self.proposees = self.format.valeur(), {}, {}
        if self.genre == "fixe":
            self._lire_lignes()
        else:
            self._analyser()

    def _relire(self, quoi):
        """Un réglage a changé : relire, en gardant les autres."""
        if self._charge:
            return
        if self.attente:
            GLib.source_remove(self.attente)
        self.bouton.set_sensitive(False)
        # Un nombre se change souvent plusieurs fois de suite.
        self.attente = GLib.timeout_add(350 if quoi == "sauter" else 1, self._relu, quoi)

    def _relu(self, quoi):
        self.attente = 0
        if self.genre == "csv":
            # Un autre séparateur change tout le découpage : les lignes à sauter sont devinées de nouveau.
            garder = quoi not in ("separateur", "encodage")
            self._analyser(
                self.encodage.valeur(), self.separateur.valeur(), self.virgule.valeur(),
                int(self.sauter.get_value()) if garder else None, self.entete.get_active() if garder and quoi != "sauter" else None,
            )
            return GLib.SOURCE_REMOVE
        if self.genre == "fixe":
            if quoi == "encodage":
                self._lire_lignes(self.encodage.valeur())
            elif quoi == "virgule":
                self._demander_source(self.virgule.valeur())
            else:
                self._placer_coupes(self.decoupe.coupes)
            return GLib.SOURCE_REMOVE
        if quoi == "choix":
            self.options = {CHOIX["json" if self.genre == "ndjson" else self.genre][0]: self.choix_cles[self.choix.get_selected()]}
            self.proposees = {}
        elif quoi == "encodage":
            self.options["encodage"] = self.encodage.valeur()
        elif quoi in ("sauter", "entete"):
            self.options |= {"sauter": int(self.sauter.get_value()), "entete": self.entete.get_active()}
        self._demander_source(self.virgule.valeur() if quoi == "virgule" else None)
        return GLib.SOURCE_REMOVE

    def _lancer(self, travail, suite):
        """Lit le fichier dans un fil à part ; `suite` reçoit le résultat, sauf si un réglage a encore changé."""
        self.tour += 1
        tour = self.tour
        self.bouton.set_sensitive(False)

        def recevoir(r):
            if tour != self.tour:
                return
            if isinstance(r, Exception):
                self._charge, self.lecture = False, None
                self._dire(str(r), True)
                self._montrer_reglages()
                return
            self._dire()
            suite(r)

        def faire():
            try:
                r = travail()
            except (OSError, UnicodeError, importer.ImportErreur) as e:
                r = e
            GLib.idle_add(recevoir, r)

        threading.Thread(target=faire, daemon=True).start()

    def _analyser(self, *reglages):
        """CSV, ou texte dont le format n'est pas encore connu."""
        def travail():
            if self.genre is None and sources.est_fixe(self.chemin):
                return None
            return importer.analyser(self.chemin, *reglages)

        def suite(r):
            if r is None:
                self.genre = "fixe"
                self._lire_lignes()
                return
            self.genre = "csv"
            if self.initial:
                connus = {c.nom: c for c in self.initial.colonnes}
                r.colonnes = [connus.get(c.nom, c) for c in r.colonnes]
                r.nuls = self.initial.nuls
                self.initial = None
            self._remplir(r, r.encodage, r.separateur, r.virgule, r.sauter, r.entete)

        self._lancer(travail, suite)

    # -- largeur fixe --

    def _lire_lignes(self, encodage=None):
        """Première lecture : elle propose les lignes à sauter, les titres et les coupes."""
        self._charge = True
        s = self.initial
        encodage = encodage or (s.options["encodage"] if s else None)

        def suite(r):
            self.options["encodage"], self.lignes = r
            if s:
                coupes = [a for a, _, _ in s.options["coupes"]]
                self.noms = {a: n for a, _, n in s.options["coupes"]}
                self.sauter.set_value(s.options["sauter"])
                self.entete.set_active(False)
            else:
                saut = sources.deviner_saut(self.lignes)
                coupes = sources.deviner_coupes(self.lignes[saut:])
                self.sauter.set_value(saut)
                self.entete.set_active(sources.titres_fixes(self.lignes[saut:], coupes) is not None)
                self.proposees = {"sauter": saut}
            self._placer_coupes(coupes)

        self._lancer(lambda: sources.lignes_de(self.chemin, encodage), suite)

    def _coupes_changees(self, coupes):
        if self.attente:
            GLib.source_remove(self.attente)
        self.bouton.set_sensitive(False)
        self.attente = GLib.timeout_add(250, lambda: setattr(self, "attente", 0) or self._placer_coupes(coupes) or GLib.SOURCE_REMOVE)

    def _placer_coupes(self, coupes):
        sauter, entete = int(self.sauter.get_value()), self.entete.get_active()
        self.titres = None
        if entete and sauter < len(self.lignes):
            ligne = self.lignes[sauter]
            self.titres = [ligne[a:b].strip() for a, b in zip(coupes, [*coupes[1:], None], strict=True)]
        total = sauter + entete
        self.decoupe.montrer(self.lignes[:LIGNES_DECOUPE], coupes, total)
        noms = sources.noms_fixes([self.noms.get(a) or (self.titres[i] if self.titres else "") for i, a in enumerate(coupes)], len(coupes))
        # La dernière colonne va jusqu'au bout de la ligne, quelle que soit sa longueur.
        self.options |= {"sauter": total, "coupes": [[a, b and b - a, n] for a, b, n in zip(coupes, [*coupes[1:], None], noms, strict=True)]}
        self._demander_source()

    # -- lecture par le moteur --

    def _demander_source(self, virgule=None):
        self.tour += 1
        tour = self.tour
        self.bouton.set_sensitive(False)
        self._dire("Lecture du fichier…")

        def recu(r):
            if tour != self.tour:
                return
            if "echec" in r:
                self._charge, self.lecture = False, None
                self._dire(r["echec"]["message"], True)
                self._montrer_reglages()
                return
            self._dire()
            self.genre, self.options = r["genre"], r["options"]
            colonnes = [importer.Colonne(**c) for c in r["colonnes"]]
            if isinstance(self.initial, sources.Source):
                connus = {c.nom: c for c in self.initial.colonnes}
                for c in colonnes:
                    # Le script ne cite que les colonnes dont le type change.
                    c.type, c.format = (connus[c.nom].type, connus[c.nom].format) if c.nom in connus else ("String" if c.origine == "String" else "", "")
                r["virgule"] = self.initial.virgule or r["virgule"]
                self.initial = None
            s = sources.Source(self.chemin, self.genre, self.options, colonnes, r["virgule"])
            s.apercu = r["lignes"]
            if self.genre != "fixe":
                self._remplir_choix(r["choix"])
            fixe = self.genre == "fixe"
            self._remplir(
                s, self.options.get("encodage"), None, s.virgule, None if fixe else self.options.get("sauter"), None if fixe else self.options.get("entete"),
            )
            if not r["textes"]:
                self.virgule.set_visible(False)

        requete = {"op": "source", "genre": self.genre, "chemin": self.chemin, "options": self.options}
        self.demander(requete | ({} if virgule is None else {"virgule": virgule}), recu)

    def _remplir_choix(self, choix):
        if choix and choix != self.choix_cles:
            self._charge = True
            self.choix_cles = choix
            textes = [(" › ".join(c) or "Tout le fichier") if isinstance(c, list) else c for c in choix]
            self.choix.set_model(Gtk.StringList.new(textes))
        if self.genre in CHOIX and self.choix_cles:
            self._charge = True
            v = self.options.get(CHOIX[self.genre][0])
            self.choix.set_selected(self.choix_cles.index(v) if v in self.choix_cles else 0)

    # -- affichage ----------------------------------------------------------------

    def _remplir(self, r, encodage, separateur, virgule, sauter, entete):
        """Montre ce qui vient d'être lu : réglages, aperçu et types."""
        self.lecture, self._charge = r, True
        encodages = ENCODAGES_DBF if self.genre == "dbf" else importer.ENCODAGES
        for combo, choix, v in (
            (self.format, FORMATS, self.genre), (self.encodage, encodages, encodage), (self.separateur, importer.SEPARATEURS, separateur),
            (self.virgule, [(True, ""), (False, "")], virgule),
        ):
            cles = [c[0] for c in choix]
            if v in cles:
                combo.set_selected(cles.index(v))
        if sauter is not None:
            self.sauter.set_value(sauter)
            self.proposees.setdefault("sauter", sauter)
        if entete is not None:
            self.entete.set_active(entete)
        gauche = next((i for i, c in enumerate(r.colonnes) if c.type != IGNORER), 0)
        self.proposees.setdefault("colonnes", gauche)
        self.sauter_colonnes.set_range(0, max(len(r.colonnes) - 1, 0))
        self.sauter_colonnes.set_value(gauche)
        self.sautees = gauche
        for spin, cle, texte in ((self.sauter, "sauter", "Avant les titres" if self.genre != "fixe" else "En haut du fichier, en gris dans l'aperçu"), (self.sauter_colonnes, "colonnes", "À gauche du tableau")):
            spin.set_subtitle(texte if self.edition or cle not in self.proposees else f"{texte}. Proposition : {self.proposees[cle]}")
        self._montrer_reglages()
        self._montrer_apercu()
        self.types.remove_all()
        self.combos = []
        for i, c in enumerate(r.colonnes):
            cle, choix = self._cle_type(c), self._choix_types(c)
            titre = "" if self.genre == "fixe" else GLib.markup_escape_text(c.nom or "(sans nom)")
            combo = _combo(titre, choix, cle)
            combo.set_subtitle(c.note)
            combo.cles = [x[0] for x in choix]
            if self.genre == "fixe":
                nom = Gtk.Entry(text=c.nom, width_chars=16, valign=Gtk.Align.CENTER, tooltip_text="Nom du champ")
                nom.connect("changed", self._renommer, i)
                combo.add_prefix(nom)
            self.combos.append(combo)
            self.types.append(combo)
            combo.format = None
            combo.connect("notify::selected", self._format_libre, i)
        self._charge = False
        self._nom_change()

    def _montrer_apercu(self):
        r = self.lecture
        n = len(r.colonnes)
        lignes = [(list(x) + [None] * n)[:n] for x in r.apercu[:200]]
        self.apercu.montrer([[c.nom, c.origine] for c in r.colonnes], lignes, masquer=[c.nom for c in r.colonnes if c.type == IGNORER])

    def _renommer(self, champ, i):
        nom = champ.get_text().strip()
        coupe = self.options["coupes"][i]
        self.noms[coupe[0]] = coupe[2] = self.lecture.colonnes[i].nom = nom
        noms = [c.nom for c in self.lecture.colonnes]
        double = next((x for x in noms if not x or noms.count(x) > 1), None)
        self._dire("" if double is None else f"Deux champs s'appellent « {double} »" if double else "Donnez un nom à chaque champ", True)
        if double is None:
            self._montrer_apercu()
        self.bouton.set_sensitive(double is None and self._nom_valide())

    @staticmethod
    def _choix_types(c) -> list[tuple[str, str]]:
        if c.origine != "String":
            choix = [("", f"Tel quel ({libelle_type(c.origine)})"), TYPES[0]]
            choix += [t for t in TYPES[1:3] if numerique(c.origine) and t[0] != c.origine]
            return [*choix, SAUTER]
        choix, cle = [*TYPES], DialogueImport._cle_type(c)
        if c.type == "Datetime":
            choix.append((cle, "Date et heure"))
        elif cle != IGNORER and cle not in dict(choix):
            choix.append((cle, "Date " + conversion.modele(c.format)))
        return [*choix, (AUTRE, "Date, autre format…"), SAUTER]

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
        self.apercu.montrer(self.apercu.colonnes, self.apercu.lignes, masquer=[c.nom for c, w in zip(self.lecture.colonnes, self.combos, strict=True) if w.valeur() == IGNORER])

    def _types(self, choisir):
        """Change le type de toutes les colonnes d'un coup, sauf celles que l'on n'importe pas."""
        if self.lecture:
            for c, combo in zip(self.lecture.colonnes, self.combos, strict=True):
                if combo.valeur() != IGNORER:
                    cle = choisir(c)
                    combo.set_selected(combo.cles.index(cle if cle in combo.cles else "String"))

    def _sauter_colonnes(self):
        """Les premières colonnes ne sont pas importées ; celles que l'on reprend retrouvent leur type."""
        if self._charge or not self.lecture:
            return
        n = int(self.sauter_colonnes.get_value())
        for i, (c, combo) in enumerate(zip(self.lecture.colonnes, self.combos, strict=True)):
            if i < n:
                combo.set_selected(combo.cles.index(IGNORER))
            elif i < self.sautees:
                cle = self._cle_type(c)
                combo.set_selected(combo.cles.index("String" if cle == IGNORER else cle))
        self.sautees = n

    def _appliquer(self, *_):
        nom = self.nom.get_text().strip()
        for c, combo in zip(self.lecture.colonnes, self.combos, strict=True):
            c.type, _, c.format = combo.valeur().partition("|")
            if c.format == "autre":
                try:
                    c.format = conversion.strf(combo.format.valeur())
                except conversion.ConversionErreur as e:
                    self._dire(f"{c.nom} : {e}", True)
                    combo.format.grab_focus()
                    return
                c.type = "Datetime" if "%H" in c.format else "Date"
        try:
            ligne = (importer if self.genre == "csv" else sources).ecrire(nom, self.lecture)
        except importer.ImportErreur as e:
            self._dire(str(e), True)
            return
        self.valider(ligne, nom)
        self.close()
