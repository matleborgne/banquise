"""Tableau croisé, présenté comme dans Excel : une liste de champs et quatre zones, sous les étapes."""

from __future__ import annotations

from datetime import date, datetime

from gi.repository import Gdk, GLib, GObject, Gtk

from . import formats, script
from .affichage import cellule, numerique
from .filtre_colonne import FiltreColonne
from .formule import FormuleErreur, traduire
from .menu_valeur import formule_choix
from .operations import OPERATIONS, SaisieErreur, libelle_type
from .refactoriser import parties

ZONES = [("filtres", "Filtres", "funnel-symbolic"), ("colonnes", "Colonnes", "view-column-symbolic"), ("lignes", "Lignes", "view-list-symbolic"), ("valeurs", "Valeurs", "accessories-calculator-symbolic")]
TITRES = {z: t for z, t, _ in ZONES}
OP = OPERATIONS["croise"]


class Zones:
    """Champs placés dans chaque zone, sans rien savoir de l'écran."""

    def __init__(self, types: dict[str, str], params: dict | None = None):
        p = params or {}
        self.types = types
        self.conditions: dict[str, str] = {}  # colonne -> formule de son filtre
        for f in parties(p["filtre"]) if p.get("filtre") else []:
            citees = script.colonnes_citees(f)
            c = next(iter(citees)) if len(citees) == 1 else ""
            self.conditions[c] = f"ET({self.conditions[c]}; {f})" if c in self.conditions else f
        self.lignes = [c for c in p.get("index", []) if c in types]
        self.colonnes = [c for c in p.get("colonnes", []) if c in types]
        self.valeurs = [{"fonction": self.fonction(v["colonne"]), "nom": ""} | v for v in p.get("valeurs", []) if v["colonne"] in types]
        for v in self.valeurs:
            if v["nom"] == OP.nom_valeur(v | {"nom": ""}):
                v["nom"] = ""  # le nom d'office suit le calcul choisi
        self.filtres = [c for c in self.conditions if c and c not in self.lignes + self.colonnes]

    def fonction(self, c) -> str:
        """Comme Excel : somme pour un nombre, nombre de valeurs pour le reste."""
        return "sum" if numerique(self.types[c]) else "count"

    def noms(self, zone) -> list[str]:
        return [v["colonne"] for v in self.valeurs] if zone == "valeurs" else getattr(self, zone)

    def changer_types(self, types):
        """Les champs disponibles ont changé : ceux qui restent gardent leur place."""
        self.types = types
        for z in ("filtres", "colonnes", "lignes"):
            setattr(self, z, [c for c in getattr(self, z) if c in types])
        self.valeurs = [v for v in self.valeurs if v["colonne"] in types]
        self.conditions = {c: f for c, f in self.conditions.items() if not c or c in types}

    def utilises(self) -> set[str]:
        return {c for z in TITRES for c in self.noms(z)}

    def placer(self, colonne, zone, position=None, depuis=None):
        """Met un champ dans une zone ; `depuis` = (zone, rang) quand il est déplacé."""
        element = {"colonne": colonne, "fonction": self.fonction(colonne), "nom": ""}
        position = len(self.noms(zone)) if position is None else position
        if depuis:
            z, i = depuis
            retire = getattr(self, z).pop(i)
            if z == zone and i < position:
                position -= 1
            if z == "valeurs":
                element = retire
        if zone == "valeurs":
            self.valeurs.insert(position, element)
            return
        # Un champ n'a qu'une place parmi les filtres, les colonnes et les lignes.
        for z in ("filtres", "colonnes", "lignes"):
            liste = getattr(self, z)
            if colonne in liste:
                if z == zone and liste.index(colonne) < position:
                    position -= 1
                liste.remove(colonne)
        getattr(self, zone).insert(position, colonne)

    def cocher(self, colonne, actif):
        """Cocher un champ le place d'office, le décocher le retire partout."""
        if actif:
            self.placer(colonne, "valeurs" if libelle_type(self.types[colonne]) in ("décimal", "entier") else "lignes")
            return
        for z in ("filtres", "colonnes", "lignes"):
            if colonne in getattr(self, z):
                getattr(self, z).remove(colonne)
        self.valeurs = [v for v in self.valeurs if v["colonne"] != colonne]
        self.conditions.pop(colonne, None)

    def retirer(self, zone, i):
        c = self.noms(zone)[i]
        getattr(self, zone).pop(i)
        if zone != "valeurs":
            self.conditions.pop(c, None)

    def filtre(self) -> str:
        f = [x for c in self.conditions.values() for x in parties(c)]
        return f"ET({'; '.join(f)})" if len(f) > 1 else f[0] if f else ""

    def params(self, titres, total) -> dict:
        return {"filtre": self.filtre(), "index": self.lignes, "colonnes": self.colonnes, "titres": titres, "valeurs": self.valeurs, "total": bool(total and self.colonnes)}


def anciens_params(p: dict) -> dict:
    """Paramètres d'un tableau croisé écrit par une version précédente."""
    return {"index": p["index"], "colonnes": [p["colonne"]], "titres": [[t] for t in p["titres"]], "valeurs": [{"colonne": p["valeur"], "fonction": p["fonction"], "nom": ""}]}


class VoletCroise(Gtk.Box):
    """Le menu d'un tableau croisé : chaque changement récrit son étape, et le tableau suit.

    `combinaisons(colonnes, filtre, rappel)` donne les titres des colonnes, `choix(colonne, gardes, recherche, rappel)`
    les valeurs d'un filtre. `ecrire(params)` met l'étape à jour, `actualiser()` reprend les données de départ.
    """

    def __init__(self, combinaisons, choix, ecrire, actualiser, cacher):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["panneau-croise"], width_request=300)
        self.combinaisons, self.choix, self.ecrire, self.sur_actualiser = combinaisons, choix, ecrire, actualiser
        self.source, self.types, self.codes = "", {}, {}
        self.connu = None  # (table de départ, paramètres) de l'étape telle que le script la contient
        self.avant = None  # script qui précède l'étape, d'où viennent les champs
        self.zones = Zones({})
        self.attente, self.tour = 0, 0
        self.connus, self.titres = None, []  # colonnes et filtre dont on connaît les titres, et ces titres
        self.reprise = None
        self.perime = False
        self._muet = False
        self.bulle = None

        tete = Gtk.Box(spacing=6, margin_start=12, margin_end=6, margin_top=4)
        tete.append(Gtk.Label(label="Champs du tableau croisé", xalign=0, hexpand=True, ellipsize=3, css_classes=["heading"]))
        fermer = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular"], tooltip_text="Masquer ce menu. Le bouton à côté de « Afficher les étapes » le fait revenir.")
        fermer.connect("clicked", lambda *_: cacher())
        tete.append(fermer)
        self.append(tete)
        self.append(Gtk.ScrolledWindow(child=self._panneau(), vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False))
        self.note = Gtk.Label(xalign=0, wrap=True, css_classes=["caption", "dim-label"], margin_start=12, margin_end=12)
        self.append(self.note)
        self.differer = Gtk.CheckButton(label="Différer", hexpand=True, tooltip_text="Attendre « Actualiser » pour recalculer : utile quand la table est très grosse")
        self.differer.connect("toggled", lambda c: self.changer() if not c.get_active() else None)
        self.actualise = Gtk.Button(label="Actualiser", tooltip_text="Reprendre les données de départ, avec leurs nouvelles valeurs et leurs nouvelles étapes")
        self.actualise.connect("clicked", lambda *_: self.actualiser())
        bas = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_top=4, margin_bottom=8)
        bas.append(self.differer)
        bas.append(self.actualise)
        self.append(bas)

    # -- lien avec le script --

    def charger(self, source, params):
        """L'étape a été créée, ou changée ailleurs : le menu repart de ce qu'elle dit."""
        self.annuler()
        if source != self.source:
            self.types = {}
        self.connu, self.source = (source, params), source
        self.connus, self.titres, self.reprise = None, [], None
        if "colonne" in params:
            params = anciens_params(params)
            self.reprise = [t[0] for t in params["titres"]]
        self.params = params
        self._reprendre()

    def _reprendre(self):
        p = self.params
        self.zones = Zones(self.types, p)
        self.set_sensitive(bool(self.types))  # rien à choisir avant de connaître les champs
        if self.reprise is None:
            self.connus, self.titres = (list(self.zones.colonnes), self.zones.filtre()), p["titres"]
        self._muet = True
        self.total.set_active(bool(p.get("total")))
        self._muet = False
        self._remplir_zones()
        self._dire()

    def definir_champs(self, colonnes, codes):
        """Colonnes de la table de départ, telles que l'étape les voit."""
        types = dict(colonnes)
        self.codes = codes
        if types == self.types:
            return
        neuf, self.types = not self.types, types
        self._remplir_champs()
        if neuf:
            self._reprendre()
        else:
            self.zones.changer_types(types)
            self._remplir_zones()

    def annuler(self):
        """Une réponse en retard n'écrira plus rien."""
        self.tour += 1
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        self._fermer_bulle()

    def actualiser(self):
        self.connus = None
        if self.sur_actualiser():
            self.changer(True)

    # -- volet « Champs », comme dans Excel ------------------------------

    def _panneau(self):
        dedans = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=4, margin_bottom=6, margin_start=12, margin_end=12, vexpand=True)
        self.recherche = Gtk.SearchEntry(placeholder_text="Rechercher un champ")
        self.recherche.connect("search-changed", lambda *_: self.champs.invalidate_filter())
        dedans.append(self.recherche)
        self.champs = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.champs.set_filter_func(lambda r: self.recherche.get_text().lower() in r.nom.lower())
        self.coches = {}
        self.champs.connect("row-activated", lambda _l, r: self.coches[r.nom].set_active(not self.coches[r.nom].get_active()))
        dedans.append(Gtk.ScrolledWindow(child=self.champs, vexpand=True, min_content_height=112, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False))
        dedans.append(Gtk.Label(label="Faites glisser les champs entre les zones :", xalign=0, css_classes=["caption", "dim-label"]))
        grille = Gtk.Grid(column_spacing=8, row_spacing=6, column_homogeneous=True)
        self.boites = {}
        for n, (zone, titre, icone) in enumerate(ZONES):
            tete = Gtk.Box(spacing=5)
            tete.append(Gtk.Image(icon_name=icone))
            tete.append(Gtk.Label(label=titre, xalign=0, css_classes=["heading"]))
            liste = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            cadre = Gtk.ScrolledWindow(child=liste, min_content_height=78, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False, css_classes=["zone-croise"])
            self._recevoir(cadre, liste, zone)
            tout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            tout.append(tete)
            tout.append(cadre)
            self.boites[zone] = liste
            grille.attach(tout, n % 2, n // 2, 1, 1)
        dedans.append(grille)
        self.total = Gtk.CheckButton(label="Total général de chaque ligne")
        self.total.connect("toggled", lambda *_: None if self._muet else self.changer())
        dedans.append(self.total)
        return dedans

    def _remplir_champs(self):
        self.champs.remove_all()
        self.coches = {}
        for c, t in self.types.items():
            boite = Gtk.Box(spacing=6)
            coche = Gtk.CheckButton()
            coche.connect("toggled", lambda b, c=c: None if self._muet else self._modifier(lambda: self.zones.cocher(c, b.get_active())))
            boite.append(coche)
            boite.append(Gtk.Label(label=c, xalign=0, hexpand=True, ellipsize=3))
            boite.append(Gtk.Label(label=libelle_type(t), css_classes=["dim-label", "caption"]))
            ligne = Gtk.ListBoxRow(child=boite, tooltip_text="Cocher, ou faire glisser dans une zone")
            ligne.nom = c
            self._glisser(ligne, lambda c=c: f"\t0\t{c}")
            self.coches[c] = coche
            self.champs.append(ligne)

    @staticmethod
    def _glisser(widget, contenu):
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect("prepare", lambda *_: Gdk.ContentProvider.new_for_value(contenu()))
        source.connect("drag-begin", lambda d, _x: d.set_icon(Gtk.WidgetPaintable(widget=widget), 0, 0))
        widget.add_controller(source)

    def _recevoir(self, cadre, liste, zone):
        depot = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)

        def rang(y) -> int:
            """Place parmi les champs de la zone, d'après la hauteur du pointeur."""
            for n, w in enumerate(liste):
                ok, r = w.compute_bounds(cadre)
                if ok and y < r.get_y() + r.get_height() / 2:
                    return n
            return len(list(liste))

        def marquer(y=None):
            (cadre.remove_css_class if y is None else cadre.add_css_class)("depot")
            n = None if y is None else rang(y)
            for k, w in enumerate(liste):
                (w.add_css_class if k == n else w.remove_css_class)("depot-avant")

        def bouger(_d, _x, y):
            marquer(y)
            return Gdk.DragAction.MOVE

        def deposer(_d, texte, _x, y):
            marquer()
            depuis, i, colonne = texte.split("\t", 2)
            if colonne not in self.types or depuis and (depuis not in TITRES or colonne != dict(enumerate(self.zones.noms(depuis))).get(int(i))):
                return False
            n = rang(y)
            # Après la fin du glisser : la zone est reconstruite, et le champ glissé disparaît.
            GLib.idle_add(lambda: self._modifier(lambda: self.zones.placer(colonne, zone, n, (depuis, int(i)) if depuis else None)) and False)
            return True

        depot.connect("motion", bouger)
        depot.connect("leave", lambda _d: marquer())
        depot.connect("drop", deposer)
        cadre.add_controller(depot)

    def _remplir_zones(self):
        self._fermer_bulle()
        for zone, liste in self.boites.items():
            while w := liste.get_first_child():
                liste.remove(w)
            for i, c in enumerate(self.zones.noms(zone)):
                liste.append(self._champ(zone, i, c))
        utilises = self.zones.utilises()
        self._muet = True
        for c, coche in self.coches.items():
            coche.set_active(c in utilises)
        self._muet = False
        self.total.set_sensitive(bool(self.zones.colonnes))

    def _champ(self, zone, i, c):
        texte = OP.nom_valeur(self.zones.valeurs[i]) if zone == "valeurs" else c
        boite = Gtk.Box(spacing=4, css_classes=["champ-croise"], focusable=True, tooltip_text="Cliquer pour régler, glisser pour déplacer")
        boite.append(Gtk.Label(label=texte, xalign=0, hexpand=True, ellipsize=3))
        if zone != "valeurs" and c in self.zones.conditions:
            boite.append(Gtk.Image(icon_name="funnel-symbolic", tooltip_text=self.zones.conditions[c]))
        elif zone == "filtres":
            boite.append(Gtk.Label(label="(tous)", css_classes=["dim-label", "caption"]))
        boite.append(Gtk.Image(icon_name="pan-down-symbolic"))
        boite.update_property([Gtk.AccessibleProperty.LABEL], [f"{texte}, dans {TITRES[zone]}"])
        self._glisser(boite, lambda: f"{zone}\t{i}\t{c}")
        clic = Gtk.GestureClick()
        clic.connect("released", lambda *_: self._regler(boite, zone, i, c))
        boite.add_controller(clic)
        touches = Gtk.EventControllerKey()

        def touche(_c, t, _code, _e):
            if t in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
                self._regler(boite, zone, i, c)
            elif t == Gdk.KEY_Delete:
                self._modifier(lambda: self.zones.retirer(zone, i))
            else:
                return False
            return True

        touches.connect("key-pressed", touche)
        boite.add_controller(touches)
        return boite

    # -- réglages d'un champ --

    def _fermer_bulle(self):
        if self.bulle:
            self.bulle.unparent()
            self.bulle = None

    def _montrer_bulle(self, bulle, parent):
        self._fermer_bulle()
        self.bulle = bulle
        bulle.set_parent(parent)
        bulle.popup()

    def _regler(self, parent, zone, i, c):
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        bulle = Gtk.Popover(child=boite, css_classes=["menu-croise"])

        def action(texte, f):
            b = Gtk.Button(child=Gtk.Label(label=texte, xalign=0), css_classes=["flat"])
            b.connect("clicked", lambda *_: (bulle.popdown(), GLib.idle_add(lambda: f() and False)))
            boite.append(b)

        if zone == "valeurs":
            v = self.zones.valeurs[i]
            fonctions = OP.FONCTIONS if numerique(self.types[c]) else [f for f in OP.FONCTIONS if f[0] not in ("sum", "mean", "median", "std")]
            cles = [f[0] for f in fonctions]
            boite.append(Gtk.Label(label="Résumer par", xalign=0, css_classes=["caption", "dim-label"]))
            fonction = Gtk.DropDown.new_from_strings([f[1] for f in fonctions])
            fonction.set_selected(cles.index(v["fonction"]) if v["fonction"] in cles else 0)
            boite.append(fonction)
            boite.append(Gtk.Label(label="Nom", xalign=0, css_classes=["caption", "dim-label"], margin_top=4))
            nom = Gtk.Entry(text=v["nom"], placeholder_text=OP.nom_valeur(v | {"nom": ""}), width_chars=26)
            boite.append(nom)

            def choisir(*_):
                v["fonction"] = cles[fonction.get_selected()]
                nom.set_placeholder_text(OP.nom_valeur(v | {"nom": ""}))

            def fermer(*_):
                if v["nom"] != nom.get_text().strip() or v["fonction"] != avant:
                    v["nom"] = nom.get_text().strip()
                    GLib.idle_add(lambda: self._modifier(lambda: None) and False)

            avant = v["fonction"]
            fonction.connect("notify::selected", choisir)
            nom.connect("activate", lambda *_: bulle.popdown())
            bulle.connect("closed", fermer)
        else:
            action("Choisir les valeurs…", lambda: self._filtrer(zone, i, c))
            if c in self.zones.conditions:
                action("Retirer le filtre", lambda: self._modifier(lambda: self.zones.conditions.pop(c)))
        boite.append(Gtk.Separator(margin_top=4, margin_bottom=4))
        if i:
            action("Monter", lambda: self._modifier(lambda: self.zones.placer(c, zone, i - 1, (zone, i))))
        if i + 1 < len(self.zones.noms(zone)):
            action("Descendre", lambda: self._modifier(lambda: self.zones.placer(c, zone, i + 2, (zone, i))))
        for z, titre, _ in ZONES:
            if z != zone:
                action(f"Déplacer dans {titre}", lambda z=z: self._modifier(lambda: self.zones.placer(c, z, None, (zone, i))))
        action("Supprimer le champ", lambda: self._modifier(lambda: self.zones.retirer(zone, i)))
        self._montrer_bulle(bulle, parent)

    def _filtrer(self, zone, i, c):
        """Cases à cocher, les mêmes que celles de la flèche d'un titre."""
        dtype = self.types[c]
        f = formats.compiler(self.codes.get(c, ""), dtype)

        def appliquer(mode, valeurs, vides):
            def poser():
                if mode == "tout":
                    self.zones.conditions.pop(c, None)
                else:
                    self.zones.conditions[c] = formule_choix(c, dtype, valeurs, mode == "exclure", vides)

            try:
                self._modifier(poser)
            except (FormuleErreur, ValueError) as e:
                self._dire(str(e), True)

        gardes = [traduire(self.zones.conditions[c])] if c in self.zones.conditions else []
        bulle = FiltreColonne(c, lambda v: f(v)[0] if f else cellule(v, dtype), lambda texte, rappel: self.choix(c, gardes, texte, rappel), appliquer)
        self._montrer_bulle(bulle, list(self.boites[zone])[i])

    # -- calcul --

    def _modifier(self, f):
        f()
        self.changer()

    def _dire(self, texte="", erreur=False):
        if not texte and self.zones.colonnes and not self.zones.valeurs:
            texte = "Ajoutez un champ dans Valeurs pour remplir les colonnes"
        elif not texte and self.perime:
            texte = f"{self.source} a changé après ce tableau. « Actualiser » reprend ses nouvelles étapes."
        self.note.set_visible(bool(texte))
        self.note.set_label(texte)
        self.note.set_css_classes(["caption", "error" if erreur else "dim-label"])

    def changer(self, maintenant=False):
        """Un réglage a changé : le tableau suit aussitôt, sauf si l'on préfère attendre."""
        self._remplir_zones()
        self.tour += 1
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        if self.differer.get_active() and not maintenant:
            self.actualise.add_css_class("suggested-action")
            self._dire("Changements en attente : « Actualiser » les applique")
            return
        self.actualise.remove_css_class("suggested-action")
        self.attente = GLib.timeout_add(150, self._calculer)

    def _calculer(self):
        self.attente = 0
        z, tour = self.zones, self.tour
        voulus = (list(z.colonnes), z.filtre())
        if not (z.colonnes and z.valeurs) or self.connus == voulus:
            self._ecrire()
            return GLib.SOURCE_REMOVE
        self._dire("Lecture des valeurs à mettre en colonnes…")

        def recu(r):
            if tour != self.tour:
                return
            if "echec" in r:
                self._dire(r["echec"]["message"], True)
                return
            lire = [date.fromisoformat if t == "Date" else datetime.fromisoformat if t.startswith("Datetime") else (lambda v: v) for t in r["types"]]
            titres = [[f(v) if v is not None else None for f, v in zip(lire, x, strict=True)] for x in r["valeurs"]]
            self.connus, self.titres = voulus, titres
            if self.reprise is not None:
                c, gardes, self.reprise = z.colonnes[0], self.reprise, None
                if any(t[0] not in gardes for t in titres) and c not in z.conditions:
                    # L'ancien réglage ne gardait que certaines valeurs : c'est maintenant un filtre.
                    ecrits = [v.isoformat() if isinstance(v, date) else v for v in gardes]
                    z.conditions[c] = formule_choix(c, self.types[c], ecrits, False, None)
                    self.changer(True)
                    return
            self._ecrire()

        self.combinaisons(list(z.colonnes), z.filtre(), recu)
        return GLib.SOURCE_REMOVE

    def _ecrire(self):
        z = self.zones
        croise = z.colonnes and z.valeurs
        params = z.params(self.titres if croise else [], self.total.get_active())
        try:
            self.ecrire(params if croise else params | {"colonnes": [], "total": False})
        except (FormuleErreur, SaisieErreur) as e:
            self._dire(str(e), True)
            return
        self._dire()
