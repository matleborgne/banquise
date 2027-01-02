"""Fenêtre principale : table, étapes et script montrent le même travail."""

from __future__ import annotations

import ast
import os
import shutil

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, GtkSource

from . import (
    actions,
    config,
    dialogue_assemblage,
    extraits,
    formats,
    glisser,
    importer,
    menu_modules,
    menu_valeur,
    menus,
    modules,
    remonter,
    script,
    sources,
    zoom,
)
from .actions import Entree, Menu, trouver
from .affichage import cellule, correspond, duree, nombre, taille, tsv
from .ajout_source import AjoutSource
from .barre_formule import BarreFormule
from .client import Client, Tache
from .croise import VoletCroise
from .dialogue_format import DialogueFormat
from .dialogue_import import DialogueImport
from .filtre_colonne import FiltreColonne
from .formulaires import AGREGATS, Formulaire, ListeCoches, RemplirVides
from .formule import FormuleErreur, chaine, crochets, traduire, valeur
from .onglets import Onglets
from .operations import OPERATIONS, SaisieErreur, identifiant, libelle_type
from .outils import FenetreOutil, barre_choix
from .pied import dire_colonnes, dire_lignes, pluriel
from .plateforme import WINDOWS, chemin_simple
from .statistiques import COLONNES, PageStatistiques, StatistiquesColonne
from .tableau import Tableau
from .travaux import Travail, Travaux

LIGNES = 200  # lignes affichées au départ
RACCOURCIS_OPS = {**OPERATIONS, "remplir": RemplirVides()}


# Actions qui gardent un sens hors du traitement de données ; `travail-1`… `travail-9` suivent l'ordre du menu.
PARTOUT = {"ouvrir", "assembler", "preferences", "travail", *(f"travail-{i}" for i in range(1, 10))}


class Fenetre(Adw.ApplicationWindow):
    def __init__(self, **kw):
        super().__init__(title="Banquise", default_width=1280, default_height=820, width_request=900, height_request=480, **kw)
        self.client = Client(self._activite, self._mots)
        # Les totaux du pied sont comptés à part, quand rien d'autre ne calcule : ils ne ralentissent aucune action.
        self.compteur = Client()
        self.totaux: dict[tuple, dict] = {}  # résultats déjà comptés
        self.montree: dict | None = None  # ce que la grille montre : table, script, lignes…
        self.tables: dict[str, list] = {}
        self.table: str | None = None
        self.etapes: list[script.Etape] = []
        self.outils: list[FenetreOutil] = []  # fenêtres secondaires qui mettent les commandes en pause
        self.pages: dict[str, PageStatistiques] = {}  # onglets de statistiques, hors du script
        self.page: str | None = None  # celui que l'on regarde, sinon une table
        self.croises: dict[str, VoletCroise] = {}  # menu de chaque tableau croisé déjà affiché
        self.volet: VoletCroise | None = None  # celui que l'on voit
        self.recherches: dict[str, str] = {}  # table -> mot cherché dans le nom de ses colonnes ; ce n'est pas une étape
        self.choisies: list[str] = []  # colonnes choisies par leur titre
        self.valeur = ("", "", None)  # colonne, type et valeur du dernier clic droit
        self.table_montree: str | None = None
        self.calculs: dict[str, int] = {}  # colonnes calculées de la table montrée, et leur étape
        self.etape_vue: int | None = None  # indice de l'étape dont on regarde le résultat
        self.limite = LIGNES
        self.conversions: dict[str, Tache] = {}
        self.refusees: dict[str, str] = {}
        self.attente = 0
        # `tampon` est le script entier, caché ; `extrait` en montre les lignes de l'onglet, où la table s'appelle « lf ».
        self.montre, self.montre_table = extraits.Extrait(), None
        self.saisi = False  # texte changé dans l'extrait, pas encore reporté dans le script
        self.brouillon: script.ScriptErreur | None = None  # pourquoi il ne peut pas l'être
        self.projection = False
        self.etapes_montrees: list[tuple[int, bool]] = []
        self.cle_etapes = None
        self.suspendu = False  # script reçu d'ailleurs, pas encore accepté
        self.fichier: str | None = None
        self.erreur: dict | None = None
        self.engagee = None  # (script d'avant, script d'après, table) tant que l'étape ajoutée n'est pas calculée
        self.exports: list[Tache] = []
        self.modules = menu_modules.Modules(self)
        self._actions()
        self._construire()
        self.modules.relire()
        self.connect("close-request", self._fermer)
        zoom.suivre_molette(self)
        depot = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        depot.connect("drop", lambda _d, v, _x, _y: not self.outils and self.travaux.courant == "donnees" and [self.ouvrir(f.get_path()) for f in v.get_files()] and True)
        self.add_controller(depot)
        GLib.timeout_add(500, self._progression)

    # -- construction -------------------------------------------------------

    def _actions(self):
        def action(nom, f, parametre=None):
            a = Gio.SimpleAction.new(nom, GLib.VariantType.new(parametre) if parametre else None)
            a.connect("activate", lambda _a, p: f(p.unpack()) if p else f())
            self.add_action(a)

        action("ouvrir", self.choisir_fichier)
        action("assembler", self.assembler)
        action("enregistrer", self.enregistrer)
        action("exporter", lambda: self.menu_export.popup())
        action("exporter-vers", lambda p: self.exporter(*p), "(ss)")
        action("exporter-classeur", self.exporter_classeur)
        action("copier", lambda: self.copier())
        action("formule", lambda: self.nouvelle_formule())
        action("filtre", lambda: self.nouveau_filtre())
        action("etape", lambda p: self._action_etape(*p), "(si)")
        action("annuler", self.annuler)
        action("retablir", lambda: self.annuler(True))
        action("refactoriser", self.refactoriser)
        action("executer", lambda: self.actualiser(True))
        action("operation", self.operation, "s")
        action("champ", self._action_champ, "s")
        action("entete", self._entete, "(ss)")
        action("preferences", self.preferences)
        action("statistiques", lambda: self.statistiques_vue())
        action("valeur", self._action_valeur, "(ss)")
        action("selection", self._action_selection, "(ss)")
        action("onglet", lambda p: self.onglets.agir(*p), "(ss)")
        action("vue", self._action_vue, "(ss)")
        action("nouveau", self.nouveau)
        action("chercher-colonne", self.chercher_colonne)
        action("travail", lambda ident: self.travaux.montrer(ident), "s")
        for i in range(1, 10):
            action(f"travail-{i}", lambda i=i: self.travaux.montrer(dict(enumerate(self.travaux.connus, 1)).get(i)))
        self.modules.declarer(action)

    def _construire(self):
        """Une vue par type de travail. Les modules peuvent en ajouter d'autres par `self.travaux.ajouter`."""
        self.travaux = Travaux(self, lambda: (self.toasts.dismiss_all(), self._appliquer_verrou()))
        self.travaux.ajouter(Travail(
            "donnees", "Traitement de données", "view-column-symbolic", "Filtrer, calculer, résumer et exporter des tables", "travail", lambda _f, barre: self._construire_donnees(barre),
        ))
        self.travaux.ajouter(Travail(
            "assemblage", "Assemblage de fichiers", "view-continuous-symbolic", "Réunir de nombreux fichiers, même présentés différemment, en une seule table", "donnees",
            dialogue_assemblage.VueAssemblage,
        ))
        self.toasts = Adw.ToastOverlay(child=self.travaux)
        self.travaux.montrer("donnees")
        self.set_content(self.toasts)

    def _construire_donnees(self, entete) -> Gtk.Widget:
        self.titre = Adw.WindowTitle(title="Banquise")
        entete.set_title_widget(self.titre)
        self.menu_fichiers = menus.MenuActions("Fichiers", actions.FICHIERS, tooltip_text="Ouvrir ou assembler des fichiers, enregistrer la trace")
        self.menu_table = menus.MenuActions("Table", actions.TABLE, "win.operation", lambda: f"Agit sur toute la table « {self.table} »", tooltip_text="Actions sur toute la table")
        self.menu_champ = menus.MenuActions("Champ", actions.CHAMP, "win.champ", self._cible_champ, self._etat_champ, tooltip_text="Actions sur un ou plusieurs champs")
        entete.pack_start(self.menu_fichiers)
        self.barre = Gtk.Box(spacing=6)
        self.barre.append(self.menu_table)
        self.barre.append(self.menu_champ)
        entete.pack_start(self.barre)
        entete.pack_start(self.modules.bouton)
        entete.pack_start(Gtk.Button(icon_name="edit-undo-symbolic", action_name="win.annuler", tooltip_text="Annuler (Ctrl+Z)"))
        entete.pack_start(Gtk.Button(icon_name="edit-redo-symbolic", action_name="win.retablir", tooltip_text="Rétablir (Ctrl+Maj+Z)"))
        menu = Gio.Menu()
        rang = Gio.MenuItem.new(None, None)
        rang.set_attribute_value("custom", GLib.Variant("s", "zoom"))
        section = Gio.Menu()
        section.append_item(rang)
        menu.append_section(None, section)
        menu.append("Exécuter à nouveau", "win.executer")
        menu.append("Préférences", "win.preferences")
        menu.append("À propos de Banquise", "app.apropos")
        principal = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu principal", primary=True)
        principal.get_popover().add_child(zoom.reglette(), "zoom")
        entete.pack_end(principal)
        self.voir_script = Gtk.ToggleButton(icon_name="utilities-terminal-symbolic", active=True, tooltip_text="Afficher la trace : chaque étape, écrite en Python")
        self.voir_etapes = Gtk.ToggleButton(icon_name="view-list-symbolic", active=True, tooltip_text="Afficher les étapes")
        self.voir_champs = Gtk.ToggleButton(icon_name="view-grid-symbolic", active=True, visible=False, tooltip_text="Afficher les champs du tableau croisé")
        self.voir_champs.connect("toggled", lambda *_: self._suivre_croise())
        entete.pack_end(self.voir_script)
        entete.pack_end(self.voir_etapes)
        entete.pack_end(self.voir_champs)
        menu = Gio.Menu()
        for titre, choix in (
            ("Table affichée, en entier", [("table", "xlsx", "Excel…"), ("table", "csv", "CSV…"), ("table", "parquet", "Parquet…")]),
            ("Lignes affichées seulement", [("lignes", "xlsx", "Excel…"), ("lignes", "csv", "CSV…")]),
        ):
            s = Gio.Menu()
            for portee, genre, texte in choix:
                item = Gio.MenuItem.new(texte, None)
                item.set_action_and_target_value("win.exporter-vers", GLib.Variant("(ss)", (portee, genre)))
                s.append_item(item)
            if portee == "lignes":
                s.append("Copier, pour coller dans un tableur", "win.copier")
            menu.append_section(titre, s)
        s = Gio.Menu()
        s.append("Un classeur Excel…", "win.exporter-classeur")
        menu.append_section("Plusieurs tables", s)
        self.menu_export = Gtk.MenuButton(
            label="Exporter", menu_model=menu, always_show_arrow=True, sensitive=False, tooltip_text="Enregistrer le résultat dans un fichier (Ctrl+E)"
        )
        entete.pack_end(self.menu_export)

        self.banniere = Adw.Banner(use_markup=False)
        self.banniere.connect("button-clicked", lambda *_: self._action_banniere())
        self._action_banniere = lambda: None

        # Table
        self.onglets = Onglets(self._onglet, self._fermer_onglet, self._deplacer_onglet, self._renommer_table)
        self.tableau = Tableau(
            self._double_clic, self._menu_colonne, self._menu_valeur, self._menu_selection, self._menu_ligne, self._plus, self._selection,
            self._filtre_colonne,
        )
        self.tableau.sur_double_titre = self._double_titre
        self.formule = BarreFormule(
            lambda: (self.table, self.tables.get(self.table, [])), self._verifier_formule, self._formule_validee, self.tableau.capturer
        )
        self.filtres = Adw.WrapBox(child_spacing=6, line_spacing=4, css_classes=["zone-filtres"], visible=False)
        grille = self.contenus = Gtk.Stack(vhomogeneous=False, hhomogeneous=False)
        grille.add_named(self.tableau, "table")
        self.tableau.sur_recherche = self.chercher_colonne
        grille.add_named(Adw.StatusPage(
            title="Tableau croisé vide", description="Dans le menu à droite, cochez des champs ou faites-les glisser dans Lignes, Colonnes et Valeurs.", css_classes=["compact", "vide-croise"],
        ), "vide")
        self.pied = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, css_classes=["caption"])
        self.retour = Gtk.Button(label="Revenir au résultat final", css_classes=["flat"], visible=False)
        self.retour.connect("clicked", lambda *_: self.voir_etape(None))
        self.stop = Gtk.Button(label="Arrêter", css_classes=["flat"], visible=False)
        self.stop.connect("clicked", lambda *_: self.client.annuler())
        self.roue = Adw.Spinner(visible=False)
        self.combien = Gtk.SpinButton.new_with_range(10, 100_000, 100)
        self.combien.set_value(self.limite)
        self.combien.set_width_chars(6)
        self.combien.set_tooltip_text("Nombre de lignes à afficher. Les calculs et les exports portent toujours sur toute la table.")
        self.combien.connect("value-changed", self._changer_limite)
        bas = self.bas = Gtk.Box(spacing=6, css_classes=["pied"])
        self.masquees = Gtk.MenuButton(css_classes=["flat"], visible=False, tooltip_text="Afficher de nouveau des champs")
        self.titre_combien = Gtk.Label(label="Afficher", css_classes=["caption"])
        stats = Gtk.Button(label="Statistiques", action_name="win.statistiques", tooltip_text="Mesures de chaque champ de la vue actuelle")
        excel = Gtk.Button(
            label="Exporter en Excel", action_name="win.exporter-vers", action_target=GLib.Variant("(ss)", ("vue", "xlsx")),
            tooltip_text="Enregistrer la vue actuelle, avec toutes ses lignes et sans les champs masqués, dans un fichier Excel",
        )
        for w in (self.roue, self.pied, self.stop, self.retour, self.masquees, self.titre_combien, self.combien, stats, excel):
            bas.append(w)
        self.commandes_vue = (self.retour, self.masquees, self.combien, stats, excel)
        self.bouton_stats = stats
        zone = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in (self.onglets, self.filtres, self.formule, grille, Gtk.Separator(), bas):
            zone.append(w)

        # Étapes
        self.liste = Gtk.ListBox(css_classes=["navigation-sidebar", "etapes"], selection_mode=Gtk.SelectionMode.SINGLE)
        self.liste.connect("row-activated", lambda _l, r: self.voir_etape(r.indice))
        self.liste.set_placeholder(Gtk.Label(label="Aucune étape", css_classes=["dim-label"], margin_top=18))
        touches = Gtk.EventControllerKey()
        touches.connect("key-pressed", self._touche_etape)
        self.liste.add_controller(touches)
        self.panneau = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["panneau"])
        self.panneau.append(Gtk.Label(label="Étapes", xalign=0, css_classes=["heading"], margin_start=12, margin_top=10, margin_bottom=6))
        self.panneau.append(Gtk.ScrolledWindow(child=self.liste, vexpand=True, overlay_scrolling=False, hscrollbar_policy=Gtk.PolicyType.NEVER))
        haut = self.haut = Gtk.Paned(start_child=zone, end_child=self.panneau, resize_end_child=False, shrink_end_child=False, shrink_start_child=False)

        # Trace : le script, tel qu'il est montré. Sa hauteur au départ est la plus petite, sans `position` : l'utilisateur l'agrandit s'il le veut.
        self.tampon = Gtk.TextBuffer()
        self.tampon.connect("changed", self._script_modifie)
        self.extrait = GtkSource.Buffer(language=GtkSource.LanguageManager.get_default().get_language("python3"))
        self.extrait.connect("changed", self._extrait_modifie)
        self.vue = GtkSource.View(
            buffer=self.extrait, monospace=True, show_line_numbers=True, highlight_current_line=True, auto_indent=True,
            tab_width=4, insert_spaces_instead_of_tabs=True, top_margin=6, bottom_margin=6, left_margin=6,
        )
        self.mots = GtkSource.CompletionWords(title="Polars")
        self.vue.connect("paste-clipboard", self._coller)
        self.mots.register(self.extrait)
        self.vue.get_completion().add_provider(self.mots)
        self.marque = self.extrait.create_tag("erreur", underline=4)  # Pango.Underline.ERROR
        self.message = Gtk.Label(xalign=0, wrap=True, selectable=True, hexpand=True, css_classes=["error"])
        self.corriger = Gtk.Button(visible=False)
        self.corriger.connect("clicked", lambda *_: self._correction())
        self._correction = lambda: None
        self.zone_message = Gtk.Box(spacing=6, visible=False, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.zone_message.append(self.message)
        self.zone_message.append(self.corriger)
        self.sortie = Gtk.Label(xalign=0, yalign=0, selectable=True, css_classes=["monospace"], margin_start=12, margin_top=6, margin_end=12, margin_bottom=6)
        self.zone_sortie = Gtk.ScrolledWindow(child=self.sortie, visible=False, propagate_natural_height=True, max_content_height=zoom.px(140))
        bloc = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bloc.append(Gtk.Separator())
        self.titre_script = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, css_classes=["caption", "dim-label"])
        self.bouton_refactoriser = Gtk.Button(
            label="Refactoriser", action_name="win.refactoriser",
            tooltip_text="Réunir les étapes répétées et retirer celles qui ne servent plus, sans changer le résultat. Ctrl+Z annule.",
        )
        tete = Gtk.Box(spacing=6, css_classes=["tete-script"])
        tete.append(self.titre_script)
        tete.append(self.bouton_refactoriser)
        bloc.append(tete)
        bloc.append(Gtk.ScrolledWindow(child=self.vue, vexpand=True, overlay_scrolling=False, css_classes=["zone-trace"]))
        bloc.append(self.zone_message)
        bloc.append(self.zone_sortie)
        self.paned = Gtk.Paned(
            orientation=Gtk.Orientation.VERTICAL, start_child=haut, end_child=bloc, resize_end_child=False, shrink_end_child=False, shrink_start_child=False
        )
        # Dans un tableau croisé, les étapes et son menu, dessous, prennent toute la hauteur de la fenêtre.
        self.cote = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, visible=False, position=170, resize_start_child=False, shrink_start_child=False, shrink_end_child=False)
        self.travail = Gtk.Paned(start_child=self.paned, end_child=self.cote, resize_end_child=False, shrink_end_child=False, shrink_start_child=False)
        self.voir_script.bind_property("active", bloc, "visible")
        self.voir_etapes.bind_property("active", self.panneau, "visible")

        accueil = Adw.StatusPage(
            icon_name="io.github.banquise.Banquise", title="Ouvrez une table de données",
            description="CSV, Excel, texte à largeur fixe, JSON, XML, Parquet…\nVous pouvez aussi déposer un fichier ici.",
        )
        b = Gtk.Button(label="Ouvrir un fichier", action_name="win.ouvrir", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        ou = Gtk.Button(label="Écrire en Python", halign=Gtk.Align.CENTER, css_classes=["pill"])
        ou.connect("clicked", lambda *_: (self._ecrire_script(script.ENTETE), self.pile.set_visible_child_name("travail"), self.vue.grab_focus()))
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        boite.append(b)
        boite.append(Gtk.Button(label="Assembler des fichiers", action_name="win.assembler", halign=Gtk.Align.CENTER, css_classes=["pill"]))
        boite.append(ou)
        accueil.set_child(boite)
        self.pile = Gtk.Stack()
        self.pile.add_named(accueil, "accueil")
        self.pile.add_named(self.travail, "travail")

        self.avancement = Gtk.ProgressBar(css_classes=["osd"], visible=False)
        vue = VueDonnees(self)
        for w in (self.banniere, self.avancement, self.pile):
            vue.append(w)
        seuil = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 1050px"))
        for w in (self.formule.types, self.titre_combien, self.titre):
            seuil.add_setter(w, "visible", False)
        self.add_breakpoint(seuil)
        style = Adw.StyleManager.get_default()
        style.connect("notify::dark", self._theme)
        self._theme(style)
        self.barre.set_sensitive(False)
        return vue

    def _theme(self, style, *_):
        nom = "Adwaita-dark" if style.get_dark() else "Adwaita"
        self.extrait.set_style_scheme(GtkSource.StyleSchemeManager.get_default().get_scheme(nom))

    def _mots(self, mots):
        reserve = GtkSource.Buffer()
        reserve.set_text(" ".join(mots))
        self.mots.register(reserve)
        self._reserve = reserve

    # -- fenêtres secondaires -------------------------------------------------

    def verrouiller(self, outil):
        """Une fenêtre de réglage est ouverte : la table reste visible, le reste attend."""
        self.outils.append(outil)
        self._appliquer_verrou()

    def deverrouiller(self, outil):
        if outil in self.outils:
            self.outils.remove(outil)
        self.tableau.capturer(None)
        self._appliquer_verrou()

    # -- tableau croisé ---------------------------------------------------------

    def _etape_croise(self, table) -> int | None:
        """Étape qui fait de cette table un tableau croisé."""
        i = None if self.suspendu or self.page else self._totalisation(table)
        return i if i is not None and self.etapes[i].operation in ("croise", "vers_large") else None

    def _suivre_croise(self):
        """Montre le menu du tableau croisé affiché, d'accord avec son étape, ou le retire."""
        if self.brouillon:
            return
        table = self.table
        i = self._etape_croise(table)
        self.voir_champs.set_visible(i is not None)
        if i is None:
            self._montrer_volet(None)
            return
        e, code = self.etapes[i], self._entier()
        v = self.croises.get(table)
        if v is None:
            v = self.croises[table] = self._nouveau_volet()
        v.table = table
        v.perime = extraits.rafraichir(code, table) != code
        avant = "".join(code.splitlines(keepends=True)[: e.debut - 1])
        if v.connu != (e.table, e.params):
            if v.source != e.table:
                v.avant = None
            v.charger(e.table, e.params)
        elif not v.attente and not v.differer.get_active():
            v._dire()
        if v.avant != avant:
            v.avant = avant

            def recu(r):
                colonnes = next((t["colonnes"] for t in r.get("tables", []) if t["nom"] == e.table), None)
                if v.avant == avant and colonnes is not None:
                    v.definir_champs(colonnes, self._formats(e.table, colonnes))

            self.client.demander({"op": "executer", "code": avant, "table": None, "limite": 0}, recu, "champs")
        self._montrer_volet(v if self.voir_champs.get_active() else None)

    def _montrer_volet(self, volet):
        if volet is self.volet:
            return
        if self.volet is None:
            self.haut.set_end_child(None)
            self.cote.set_start_child(self.panneau)
        self.volet = volet
        self.cote.set_end_child(volet)
        self.cote.set_visible(volet is not None)
        if volet is None:
            self.cote.set_start_child(None)
            self.haut.set_end_child(self.panneau)

    def _nouveau_volet(self) -> VoletCroise:
        def combinaisons(colonnes, filtre, rappel):
            code = script.ajouter(v.avant, OPERATIONS["filtrer"].ecrire(v.source, {"formule": filtre})) if filtre else v.avant
            self.client.demander({"op": "combinaisons", "code": code, "table": v.source, "colonnes": colonnes}, rappel, "valeurs")

        def choix(colonne, gardes, recherche, rappel):
            q = {"op": "choix", "code": v.avant, "table": v.source, "colonne": colonne, "gardes": gardes, "recherche": recherche}
            self.client.demander(q, rappel, "choix")

        def ecrire(params):
            i = self._etape_croise(v.table)
            if i is None or self._refuser_brouillon():
                return
            code = OPERATIONS["croise"].ecrire(v.source, params, v.table)
            e = script.etapes(code)[0]
            v.connu = (e.table, e.params)  # la table suivra sans que le menu soit refait
            self._ecrire_script(script.remplacer(self.code, self.etapes[i], code))

        def actualiser() -> bool:
            """Vrai si le menu peut continuer : le tableau voit alors les dernières étapes de ses données."""
            if self._refuser_brouillon():
                return False
            self._ecrire_script(extraits.rafraichir(self.code, v.table))
            self.actualiser(True)
            return True

        v = VoletCroise(combinaisons, choix, ecrire, actualiser, lambda: self.voir_champs.set_active(False))
        return v

    def creer_croise(self, params=None):
        """Un onglet vide, aussitôt : ses champs se choisissent ensuite dans son menu."""
        cible = script.nom_libre(f"{self.table}_croise", script.noms_pris(self.code) | set(self._connues()))
        vide = {"filtre": "", "index": [], "colonnes": [], "titres": [], "valeurs": [], "total": False}
        self.voir_champs.set_active(True)
        self._ajouter(OPERATIONS["croise"].ecrire(self.table, vide | (params or {}), cible), cible)
        self.tableau.montrer([], [])
        self.contenus.set_visible_child_name("table" if params else "vide")
        self.choisies = []

    def _voir_champs(self, table):
        if self.table != table or self.page:
            self._onglet(table)
        self.voir_champs.set_active(True)
        self._suivre_croise()
        if self.volet:
            self.volet.recherche.grab_focus()

    def _appliquer_verrou(self):
        libre = not self.outils
        donnees = self.travaux.courant == "donnees"  # ailleurs, Ctrl+Z et les autres touches sont à la vue affichée
        for nom in self.list_actions():
            self.lookup_action(nom).set_enabled(libre and (donnees or nom in PARTOUT))
        self.travaux.verrouiller(libre)
        for w in (self.onglets, self.formule, self.filtres, self.vue, *self.commandes_vue):
            w.set_sensitive(libre)
        table = libre and not self.page and self.table in self.tables  # ni une page de statistiques, ni une table en erreur
        for w in (self.combien, self.bouton_stats):
            w.set_sensitive(table)
        self.panneau.set_sensitive(libre and not self.suspendu)
        self.cote.set_sensitive(libre)
        self.menu_fichiers.set_sensitive(libre)
        self.modules.bouton.set_sensitive(libre)
        self.barre.set_sensitive(libre and self.table in self.tables)
        self.menu_export.set_sensitive(libre and (bool(self.page) or self.table in self.tables))
        self.bouton_refactoriser.set_sensitive(table and not self.suspendu)

    def dire(self, texte, bouton=None, action=None):
        t = Adw.Toast(title=GLib.markup_escape_text(texte))
        if bouton:
            t.set_button_label(bouton)
            t.connect("button-clicked", lambda *_: action())
        self.toasts.add_toast(t)

    # -- script -------------------------------------------------------------

    @property
    def code(self) -> str:
        """Le script entier, avec ce qui vient d'être tapé dans l'onglet."""
        self._reporter()
        return self._entier()

    def _entier(self) -> str:
        return self.tampon.get_text(*self.tampon.get_bounds(), True)

    def _connues(self) -> list[str]:
        """Tables du script, même celles que le dernier calcul n'a pas pu créer."""
        try:
            ecrites = extraits.tables_ecrites(script.etapes(self._entier()))
        except script.ScriptErreur:
            ecrites = []
        return ecrites + [t for t in self.tables if t not in ecrites] if set(ecrites) - set(self.tables) else list(self.tables)

    def _reporter(self) -> bool:
        """Reporte dans le script entier ce qui a été tapé dans l'onglet, si Python le comprend."""
        if not self.saisi:
            return True
        entier, texte = self._entier(), self.extrait.get_text(*self.extrait.get_bounds(), True)
        try:
            nouveau = extraits.recoller(entier, self.montre_table, self.montre, texte)
        except script.ScriptErreur as e:
            self.brouillon = e
            return False
        self.saisi, self.brouillon = False, None
        self._changer_texte(self.tampon, nouveau)
        self._projeter()
        return True

    def _en_saisie(self) -> bool:
        """Le script vient de changer, ou contient une erreur de saisie : les étapes montrées ne sont plus à jour."""
        return bool(self.attente or self.brouillon)

    def _refuser_brouillon(self) -> bool:
        """Rien ne remplace un texte en cours de frappe que Python ne comprend pas encore."""
        if self._reporter():
            return False
        self.dire("Corrigez d'abord l'erreur dans la trace, ou annulez-la avec Ctrl+Z")
        return True

    def _projeter(self):
        """Montre les lignes du script qui concernent l'onglet."""
        if self.brouillon:
            return
        entier, connues = self._entier(), self._connues()
        table = self.table if self.table in connues and not self.suspendu else None
        try:
            self.montre, self.montre_table = extraits.extraire(entier, table, connues), table
        except script.ScriptErreur:
            self.montre, self.montre_table = extraits.extraire(entier, None, ()), None
        self.projection = True
        # Les annulations passent toutes par le script entier.
        self.extrait.begin_irreversible_action()
        self._changer_texte(self.extrait, self.montre.texte)
        self.extrait.end_irreversible_action()
        self.projection = False
        self.saisi = False
        self.vue.set_editable(not self.suspendu)
        self.titre_script.set_label(f"Trace de {table}, qui s'y appelle « {extraits.GENERIQUE} »" if table else "Trace entière" if entier.strip() else "Trace")

    def _extrait_modifie(self, *_):
        if self.projection:
            return
        self.saisi = True
        if self.attente:
            GLib.source_remove(self.attente)
        self.attente = GLib.timeout_add(600, self.actualiser)

    def _coller(self, vue):
        """Le travail d'une autre table se colle sans remplacer le fichier de celle-ci."""
        vue.stop_emission_by_name("paste-clipboard")

        def recu(presse, resultat):
            try:
                colle = presse.read_text_finish(resultat)
            except GLib.Error:
                return
            if not colle or not vue.get_editable():
                return
            t = self.extrait
            choix = t.get_selection_bounds()
            debut, fin = choix or (t.get_iter_at_mark(t.get_insert()),) * 2
            adapte = extraits.coller(t.get_text(*t.get_bounds(), True), debut.get_offset(), fin.get_offset(), colle.replace("\r\n", "\n")) if self.montre_table else None
            t.begin_user_action()
            t.delete(debut, fin)
            t.insert_at_cursor(adapte[0] if adapte else colle)
            t.end_user_action()
            vue.scroll_mark_onscreen(t.get_insert())
            if adapte:
                self.dire(f"Étapes collées. Cette table garde son propre départ, sans reprendre celui de l'autre ({adapte[1]})")

        self.get_clipboard().read_text_async(None, recu)

    def annuler(self, refaire=False):
        """Annule dans tout le script, et montre l'onglet où cela change quelque chose."""
        def agir(tampon):
            (tampon.redo if refaire else tampon.undo)()

        if self.saisi:
            agir(self.extrait)
            if self.extrait.get_text(*self.extrait.get_bounds(), True) == self.montre.texte:
                self.saisi, self.brouillon = False, None
            self.actualiser()
            return
        avant, connues = self._entier(), self._connues()
        agir(self.tampon)
        apres = self._entier()
        if apres == avant:
            return
        connues += [t for t in self._connues() if t not in connues]

        def change(t):
            return extraits.extraire(avant, t, connues).texte != extraits.extraire(apres, t, connues).texte

        try:
            if self.table and not change(self.table) and (autre := next((t for t in self._connues() if change(t)), None)):
                self._quitter_page()
                self.table, self.choisies = autre, []
                self._fin_vue()
        except script.ScriptErreur:
            pass
        self.actualiser()

    def refactoriser(self):
        """Simplifie le script de l'onglet ; le moteur vérifie que la table reste la même."""
        if self.table not in self.tables or self.suspendu or self._refuser_brouillon():
            return
        avant, table = self.code, self.table

        def pret(r):
            if "echec" in r:
                self.dire(r["echec"]["message"])
            elif self.code != avant:
                self.dire("La trace a changé entre-temps, recommencez")
            elif r["code"] == avant:
                self.dire("Cette trace est déjà aussi simple que possible")
            else:
                self._quitter_page()
                self._fin_vue()
                self._ecrire_script(r["code"])
                self.toasts.dismiss_all()
                texte = f"{table} : {pluriel(r['avant'], 'étape')} avant, {r['apres']} après, même résultat" if r["apres"] < r["avant"] else "Répétitions retirées, même résultat"
                self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(texte), button_label="Annuler", action_name="win.annuler"))

        self.client.demander({"op": "refactoriser", "code": avant, "table": table, "limite": self.limite}, pret, "refactoriser")

    def _ecrire_script(self, nouveau: str):
        if self.brouillon:
            self._refuser_brouillon()
            return
        if nouveau == self._entier():
            return
        self._changer_texte(self.tampon, nouveau)
        if not self.suspendu:
            self.actualiser()

    @staticmethod
    def _changer_texte(tampon, nouveau: str):
        """Change seulement la partie différente : le curseur et l'annulation restent utiles."""
        ancien = tampon.get_text(*tampon.get_bounds(), True)
        if nouveau == ancien:
            return
        d = 0
        while d < min(len(ancien), len(nouveau)) and ancien[d] == nouveau[d]:
            d += 1
        f = 0
        while f < min(len(ancien), len(nouveau)) - d and ancien[-1 - f] == nouveau[-1 - f]:
            f += 1
        tampon.begin_user_action()
        tampon.delete(tampon.get_iter_at_offset(d), tampon.get_iter_at_offset(len(ancien) - f))
        tampon.insert(tampon.get_iter_at_offset(d), nouveau[d : len(nouveau) - f])
        tampon.end_user_action()

    def _script_modifie(self, *_):
        if self.suspendu:
            return
        if self.attente:
            GLib.source_remove(self.attente)
        self.attente = GLib.timeout_add(600, self.actualiser)

    def actualiser(self, forcer=False):
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        if self.suspendu:
            return GLib.SOURCE_REMOVE
        code = self.code
        if self.attente:  # reporter la saisie vient de le relancer
            GLib.source_remove(self.attente)
            self.attente = 0
        if code.strip() or self.saisi:
            self.pile.set_visible_child_name("travail")
        if self.brouillon:
            self._montrer_erreur({"message": str(self.brouillon), "ligne": self.brouillon.ligne, "extrait": True})
            return GLib.SOURCE_REMOVE
        self._projeter()
        try:
            self.etapes = script.etapes(code)
        except script.ScriptErreur as e:
            self._montrer_erreur({"message": str(e), "ligne": e.ligne})
            return GLib.SOURCE_REMOVE
        if self.etape_vue is not None and self.etape_vue >= len(self.etapes):
            self.etape_vue = None
        self._remplir_etapes()
        # Les étapes sont vérifiées sur le script entier, puis l'aperçu demandé.
        self._demander_apercu(forcer)
        return GLib.SOURCE_REMOVE

    def _demander_apercu(self, forcer=False):
        if self.suspendu:
            return
        if forcer:
            self.totaux.clear()
            self.compteur.fermer()  # il relira les fichiers
        complet = self.etape_vue is None
        q = {"op": "executer", "code": self.code, "table": self.table, "limite": self.limite if complet else 0, "strict": self.table in self._connues()}
        self.client.demander(q | {"forcer": True} if forcer else q, self._execute, "script")
        if not complet:
            e = self.etapes[self.etape_vue]
            q = q | {"jusqua": e.fin, "table": e.cible or self.table, "limite": self.limite}
            self.client.demander(q, self._vue_etape, "etape")

    def _execute(self, r):
        if self._refuser_engagee(r.get("echec") or r.get("erreur")):
            return
        if "echec" in r:
            self._montrer_erreur(r["echec"])
            return
        self.tables = {t["nom"]: t["colonnes"] for t in r["tables"]}
        if self.table not in self._connues():
            self.table = r["apercu"]["table"] if r["apercu"] else next(iter(self._connues()), None)
            if self.table and not r["apercu"]:
                self._demander_apercu()
        self._projeter()
        self._montrer_erreur({"message": str(self.brouillon), "ligne": self.brouillon.ligne, "extrait": True} if self.brouillon else r["erreur"])
        self.sortie.set_label(r["sortie"].rstrip())
        self.zone_sortie.set_visible(bool(r["sortie"].strip()))
        self._remplir_onglets()
        self._remplir_etapes()
        self._appliquer_verrou()
        if r["apercu"]:
            self._montrer_apercu(r)
        elif self.etape_vue is None and self.table not in self.tables:
            self.tableau.montrer([], [])
            self._montrer_filtres({})
            self.masquees.set_visible(False)
            self.montree = None
            self._ecrire_pied()
            self.table_montree = None
            self.pied.set_label("Cette table n'a pas pu être calculée" if self.table else "Ouvrez une table avec le « + » en haut")
        self._convertir(r["sources"])
        self.modules.changement()

    def _vue_etape(self, r):
        if "echec" in r or not r["apercu"]:
            self.montree = None
            self._ecrire_pied()
            self.pied.set_label("Rien à montrer à cette étape")
            return
        self._montrer_apercu(r)

    def _montrer_apercu(self, r):
        a = r["apercu"]
        neuf = self.table_montree != a["table"]
        self.table_montree = a["table"]
        self._montrer_table(a["table"], a["colonnes"], a["lignes"], neuf)
        n = len(a["lignes"])
        toutes = n < self.limite
        etape = self.etapes[self.etape_vue] if self.etape_vue is not None else None
        fin = None if etape is None else self.etape_vue + 1
        filtres, _ = script.etat_colonnes(self.etapes[:fin], a["table"])
        self.montree = {
            "table": a["table"], "code": self.code, "jusqua": etape.fin if etape else None, "lignes": n if toutes else None, "affichees": n,
            "avant": self.etapes[min(filtres)].debut - 1 if filtres else None, "duree": r["duree"], "colonnes": a["colonnes"],
            # Compter dans un fichier pas encore préparé le relirait en entier.
            "pret": all(s["pret"] for s in r["sources"]), "debut": any(not s["pret"] and s["encodage"] != "utf-8" for s in r["sources"]),
        }
        self._ecrire_pied()

    # -- totaux sous la table -------------------------------------------------

    def _ecrire_pied(self):
        """Lignes de la table et mesures des colonnes choisies ; ce qui manque est compté en arrière-plan."""
        m = self.montree
        if self.page or not m or m["table"] != self.table_montree:
            return
        requete = {"code": m["code"], "table": m["table"]} | ({"jusqua": m["jusqua"]} if m["jusqua"] is not None else {})
        # Les réglages d'affichage sont des commentaires : ils ne changent aucun total.
        utiles = [x for x in m["code"].splitlines()[: m["jusqua"]] if not x.startswith(script.FORMAT)]
        cle = ("\n".join(utiles), m["table"])
        manquants = []
        filtre, total = m["avant"] is not None, None
        if m["lignes"] is not None and not filtre:
            total = {"lignes": m["lignes"], "avant": None}
        elif m["pret"]:
            total = self.totaux.get(cle)
            if total is None:
                manquants.append((cle, requete | {"op": "total", "avant": m["avant"]}, "total"))
        if m["debut"]:
            texte = "Début du fichier seulement, préparation en cours"
        elif total and "echec" not in total:
            texte = dire_lignes(total["lignes"], total["avant"], filtre)
        elif m["lignes"] is not None:
            texte = dire_lignes(m["lignes"], None, filtre)
        elif manquants:
            texte = "Comptage des lignes…"
        else:
            texte = f"{nombre(m['affichees'])} premières lignes{' filtrées' if filtre else ''}"
        texte += f" · {pluriel(len(m['colonnes']), 'champ')}"
        if self.recherches.get(m["table"], "").strip():
            n = len(self.tableau.affichees)
            texte += f", {n or 'aucune'} pour « {self.recherches[m['table']].strip()} »"
        if m["jusqua"] is not None and self.etape_vue is not None:
            texte = f"Après l'étape {self._numero(self.etape_vue)} · {texte}"

        types = {c: t for c, t in m["colonnes"]}
        noms = [c for c in self.tableau.grille.selection if c in types]
        if noms:
            cle_colonnes = (*cle, *noms)
            r = self.totaux.get(cle_colonnes)
            if not m["pret"]:
                mesures = "mesures après la préparation du fichier"
            elif r is None:
                mesures = "calcul…"
                manquants.append((cle_colonnes, requete | {"op": "resumer", "resumer": noms}, "colonnes"))
            elif "echec" in r:
                mesures = "mesures indisponibles"
            else:
                mesures = dire_colonnes(noms, types, self._formats(m["table"], m["colonnes"]), r)
            texte += f" · {mesures}"
        self.pied.set_label(texte)
        self.pied.set_tooltip_text(f"{texte}\n{pluriel(m['affichees'], 'ligne affichée')} en {duree(m['duree'])}")
        self._compter(manquants)

    def _compter(self, manquants):
        if not manquants:
            return
        if self.client.en_cours or self.client.file:
            return  # `_activite` rappelle dès que le moteur principal a fini

        def recu(r, cle):
            if len(self.totaux) > 200:
                self.totaux.clear()
            self.totaux[cle] = r
            self._ecrire_pied()

        demandes = [self.compteur.en_cours, *self.compteur.file]
        for cle, requete, canal in manquants:
            if not any(d and d["rappel"] and d["requete"] == requete for d in demandes):
                self.compteur.demander(requete, lambda r, cle=cle: recu(r, cle), canal)

    def _montrer_table(self, table, colonnes, lignes, neuf=False):
        """Remplit la grille, avec ce que le script dit de cette table : formats, filtres, calculs, colonnes masquées ou figées."""
        fin = None if self.etape_vue is None else self.etape_vue + 1
        filtres, self.calculs = script.etat_colonnes(self.etapes[:fin], table)
        vue = script.vues(self.code).get(table, {})
        noms = [c for c, _ in colonnes]
        infos = {c: f"= {self.etapes[i].params['formule']}" for c, i in self.calculs.items() if c in noms}
        for i, citees in filtres.items():
            for c in citees:
                infos[c] = "\n".join(filter(None, (infos.get(c), f"Filtre : {self._dire_filtre(i)}")))
        if self.tableau.viser and not correspond(self.tableau.viser, self.recherches.get(table, "")):
            self.recherches.pop(table)  # une colonne que l'on vient de créer doit se voir
        self.tableau.recherche = self.recherches.get(table, "").strip()
        if not self.page:
            self.contenus.set_visible_child_name("vide" if not colonnes and self._etape_croise(table) is not None else "table")
        horsjeu = [c for c in noms if not correspond(c, self.recherches.get(table, ""))]
        self.tableau.montrer(
            colonnes, lignes, self._formats(table, colonnes), masquer=[*vue.get("masquer", ()), *horsjeu], figer=vue.get("figer", ()), lignes_figees=vue.get("lignes", 0),
            filtrees=set().union(*filtres.values()), filtre=bool(filtres), calculees=[c for c in self.calculs if c in noms], infos=infos, neuf=neuf,
        )
        self._montrer_filtres(filtres)
        cachees = [c for c in vue.get("masquer", ()) if c in noms]
        self.masquees.set_visible(bool(cachees))
        if cachees:
            self.masquees.set_label(f"{len(cachees)} masqué{'s' if len(cachees) > 1 else ''}")
            menu = Gio.Menu()
            for liste in ([("", "Tout afficher")], [(c, c.replace("_", "__")) for c in cachees[:40]]):
                s = Gio.Menu()
                for cle, texte in liste:
                    item = Gio.MenuItem.new(texte, None)
                    item.set_action_and_target_value("win.vue", GLib.Variant("(ss)", ("afficher", cle)))
                    s.append_item(item)
                menu.append_section(None, s)
            self.masquees.set_menu_model(menu)
        self._rappeler_calcul()

    # -- recherche de colonnes --

    def chercher_colonne(self):
        """Le champ de recherche, sous la loupe au-dessus des numéros de ligne. Chaque onglet garde sa recherche."""
        t = self.table_montree
        if not t or self.page or self.outils or not self.tableau.colonnes:
            return
        champ = Gtk.SearchEntry(text=self.recherches.get(t, ""), placeholder_text="Chercher un champ", width_chars=24, search_delay=80)
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        boite.append(champ)
        boite.append(Gtk.Label(label="« Date » ne montre que les champs dont le nom contient ce mot.\nUne virgule sépare plusieurs recherches.", xalign=0, css_classes=["caption", "dim-label"]))
        bulle = Gtk.Popover(child=boite)
        champ.connect("search-changed", self._chercher_colonnes)
        champ.connect("activate", lambda e: (self._chercher_colonnes(e), bulle.popdown()))
        champ.connect("stop-search", lambda *_: bulle.popdown())
        bulle.champ = champ
        g = self.tableau.grille
        g.montrer_bulle(bulle, g.num / 2, g.entete)
        champ.grab_focus()

    def _chercher_colonnes(self, champ):
        t = self.table_montree
        if not t or self.page or champ.get_text() == self.recherches.get(t, ""):
            return
        self.recherches[t] = champ.get_text()
        self.tableau.get_hadjustment().set_value(0)
        self._montrer_table(t, self.tableau.colonnes, self.tableau.lignes)
        self.choisies = [c for c in self.choisies if c in self.tableau.affichees]
        self._ecrire_pied()

    def _cachees(self) -> list[str]:
        """Colonnes absentes de l'écran : masquées, ou écartées par la recherche."""
        cachees = self._reglages()["masquer"]
        recherche = self.recherches.get(self.table_montree, "")
        return cachees + [c for c, _ in self.tableau.colonnes if c not in cachees and not correspond(c, recherche)]

    def _dire_filtre(self, i) -> str:
        e = self.etapes[i]
        if e.operation == "filtrer":
            f = e.params["formule"]
            return f if len(f) <= 300 else f[:299] + "…"
        return (", ".join(e.params["colonnes"]) or "aucun champ") + (" non vide" if e.params["colonnes"] else " vide")

    def _montrer_filtres(self, filtres):
        """Une étiquette par filtre actif, à modifier d'un clic ou à retirer."""
        while w := self.filtres.get_first_child():
            self.filtres.remove(w)
        self.filtres.set_visible(bool(filtres) and not self.page)
        if filtres:
            titre = Gtk.Box(spacing=5)
            titre.append(Gtk.Image(icon_name="funnel-symbolic"))
            titre.append(Gtk.Label(label="Filtres actifs", css_classes=["heading"]))
            self.filtres.append(titre)
        for i in filtres:
            boite = Gtk.Box(css_classes=["filtre"])
            texte = Gtk.Button(child=Gtk.Label(label=self._dire_filtre(i), ellipsize=3, max_width_chars=60), css_classes=["flat"], tooltip_text="Modifier ce filtre")
            texte.connect("clicked", lambda _b, i=i: self._modifier_filtre(i))
            x = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular", "fermer"], valign=Gtk.Align.CENTER, tooltip_text="Retirer ce filtre")
            x.connect("clicked", lambda _b, i=i: self._action_etape("supprimer", i))
            boite.append(texte)
            boite.append(x)
            self.filtres.append(boite)

    def _formats(self, table, colonnes) -> dict[str, str]:
        connus = script.formats(self.code)
        return {c: f for c, _ in colonnes if (f := script.format_de(connus, table, c))}

    def _formats_excel(self, table, colonnes) -> dict[str, str]:
        codes = self._formats(table, colonnes)
        return {c: f for c, t in colonnes if c in codes and (f := formats.vers_excel(codes[c], t))}

    def _montrer_erreur(self, e):
        self.erreur = e
        self.extrait.remove_tag(self.marque, *self.extrait.get_bounds())
        self.zone_message.set_visible(bool(e))
        self.corriger.set_visible(False)
        if not e:
            return
        ligne, autre = e.get("ligne"), None
        if ligne and not e.get("extrait"):
            ligne, autre = self._ligne_montree(ligne)
        ou = (f"Onglet {autre}, ligne {ligne} : " if autre else f"Ligne {ligne} : ") if ligne else ""
        self.message.set_label(ou + e["message"])
        self.message.set_tooltip_text(e.get("brut"))
        if autre:
            self.corriger.set_label(f"Voir {autre}")
            self._correction = lambda: self._onglet(autre)
            self.corriger.set_visible(True)
        elif ligne:
            _, debut = self.extrait.get_iter_at_line(max(ligne - 1, 0))
            fin = debut.copy()
            fin.forward_to_line_end()
            self.extrait.apply_tag(self.marque, debut, fin)
        if e.get("lecture"):
            self._proposer_texte(e["colonne"])
        if not autre and not e.get("extrait") and (i := self._etape_croise(self.table)) is not None:
            # Un tri ou un filtre posé sur le tableau croisé peut citer une colonne que son réglage vient d'enlever.
            fautive = next((k for k in range(i + 1, len(self.etapes)) if self.etapes[k].debut <= (e.get("ligne") or 0) <= self.etapes[k].fin), None)
            if fautive is not None and self.etapes[fautive].cible == self.table:
                self.corriger.set_label(f"Retirer l'étape « {self.etapes[fautive].titre} »")
                self._correction = lambda: self._action_etape("supprimer", fautive)
                self.corriger.set_visible(True)

    def _ligne_montree(self, ligne) -> tuple[int | None, str | None]:
        """Une ligne du script entier : sa ligne dans cet onglet, ou celle d'un autre onglet et son nom."""
        if ligne - 1 in self.montre.places:
            return self.montre.places.index(ligne - 1) + 1, None
        connues = self._connues()
        for t in connues:
            places = extraits.extraire(self._entier(), t, connues).places
            if ligne - 1 in places:
                return places.index(ligne - 1) + 1, t
        return None, None

    def _proposer_texte(self, colonne):
        """Une valeur imprévue dans un CSV : proposer de lire la colonne en texte."""
        for etape in self.etapes:
            if etape.genre == "source" and etape.active:
                nouveau = importer.en_texte(self._texte_etape(etape), colonne)
                if nouveau:
                    self.corriger.set_label(f"Lire « {colonne} » en texte")
                    self._correction = lambda e=etape, n=nouveau: self._ecrire_script(script.remplacer(self.code, e, n))
                    self.corriger.set_visible(True)
                    return

    def _texte_etape(self, e) -> str:
        lignes = self.code.splitlines()[e.debut - 1 : e.fin]
        return "\n".join(x if e.active else x[len(script.DESACTIVE):] for x in lignes)

    # -- étapes -------------------------------------------------------------

    def _numero(self, indice):
        """Rang de l'étape dans la liste de l'onglet."""
        return next((n for n, (i, _) in enumerate(self.etapes_montrees, 1) if i == indice), 0)

    def _remplir_etapes(self):
        """Les étapes de l'onglet, et celles des autres tables qui se servent de la sienne."""
        entier, connues = self._entier(), self._connues()
        table = self.table if self.table in connues and not self.suspendu else None
        cle = (entier, table, connues, self.etape_vue)
        self._suivre_croise()
        if cle == self.cle_etapes:
            return  # la liste garde ainsi le clavier
        self.cle_etapes = cle
        self.liste.remove_all()
        self.etapes_montrees = extraits.etapes_de(entier, table, connues) if self.etapes else []
        for i, propre in self.etapes_montrees:
            e = self.etapes[i]
            ligne = Gtk.ListBoxRow(tooltip_text="Voir la table après cette étape. Glisser, ou Alt+↑ et Alt+↓, pour changer l'ordre.")
            if not propre:
                ligne.add_css_class("etape-liee")
                ligne.set_tooltip_text(f"Cette étape de {e.cible or 'une autre table'} se sert de {table}. Cliquer pour la voir dans son onglet.")
            ligne.indice = i
            famille = "donnees" if e.genre == "source" else "modules" if e.operation.startswith("module:") else actions.FAMILLE_DE.get(e.operation)
            if famille:
                ligne.add_css_class(f"famille-{famille}")  # la couleur de l'action dans les menus
            boite = Gtk.Box(spacing=6, margin_top=4, margin_bottom=4)
            boite.append(Gtk.Image(icon_name="list-drag-handle-symbolic", css_classes=["dim-label"], tooltip_text="Glisser pour changer l'ordre"))
            self._glisser(ligne)
            coche = Gtk.CheckButton(active=e.active, valign=Gtk.Align.CENTER, tooltip_text="Activer ou désactiver")
            coche.connect("toggled", lambda _c, e=e: self._ecrire_script(script.basculer(self.code, e)))
            boite.append(coche)
            textes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
            if not propre or not table:
                cible = f" → {e.cible}" if e.cible and (not table or e.cible != table) else ""
            else:
                cible = f" depuis {e.table}" if e.genre == "operation" and e.table != e.cible else ""
            textes.append(Gtk.Label(label=f"{self._numero(i)}. {e.titre}{cible}", xalign=0, ellipsize=3))
            detail = e.detail
            if e.genre == "libre" and table:
                detail = script.renommer_table(self._texte_etape(e), table, extraits.GENERIQUE).splitlines()[0]
            if detail:
                textes.append(Gtk.Label(label=detail, xalign=0, ellipsize=3, css_classes=["dim-label", "caption"]))
            boite.append(textes)
            if e.genre == "operation" or (e.genre == "source" and (importer.lire(texte := self._texte_etape(e)) or sources.lire(texte))):
                modifier = Gtk.Button(icon_name="document-edit-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER, tooltip_text="Modifier", sensitive=e.active)
                modifier.connect("clicked", lambda _b, i=i: self.modifier(i))
                boite.append(modifier)
            retirer = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER, tooltip_text="Supprimer cette étape")
            retirer.connect("clicked", lambda _b, i=i: self._action_etape("supprimer", i))
            boite.append(retirer)
            ligne.set_child(boite)
            self.liste.append(ligne)
            if i == self.etape_vue:
                self.liste.select_row(ligne)
        if self.etape_vue is None:
            self.liste.unselect_all()

    def _glisser(self, ligne):
        """Une étape se déplace à la souris, avant ou après une autre."""
        glisser.source(ligne, lambda: ligne.indice)

        def marquer(y=None):
            milieu = ligne.get_height() / 2
            for nom, actif in (("depot-avant", y is not None and y < milieu), ("depot-apres", y is not None and y >= milieu)):
                (ligne.add_css_class if actif else ligne.remove_css_class)(nom)

        def deposer(i, _x, y):
            marquer()
            self.deplacer_etape(i, ligne.indice, y >= ligne.get_height() / 2)
            return True

        glisser.depot(ligne, int, lambda _x, y: marquer(y), marquer, deposer)

    def _touche_etape(self, _c, touche, _code, etat):
        ligne = self.liste.get_focus_child()
        if ligne and etat & Gdk.ModifierType.ALT_MASK and touche in (Gdk.KEY_Up, Gdk.KEY_Down):
            self._action_etape("monter" if touche == Gdk.KEY_Up else "descendre", ligne.indice)
            return True
        return False

    def _action_etape(self, action, i):
        if self.suspendu or self._en_saisie() or i >= len(self.etapes):
            return  # le script vient de changer, la liste n'est plus à jour
        if action == "supprimer":
            self._fin_vue()
            self._ecrire_script(script.supprimer(self.code, self.etapes[i]))
            return
        visibles = [k for k, _ in self.etapes_montrees]
        rang = visibles.index(i) + (-1 if action == "monter" else 1)
        if 0 <= rang < len(visibles):
            self.deplacer_etape(i, visibles[rang], action == "descendre")

    def _fin_vue(self):
        self.etape_vue = None
        self.retour.set_visible(False)

    def deplacer_etape(self, i, repere, apres):
        """Change l'ordre, seulement si le script fonctionne encore ensuite."""
        avant = self.code
        if self.suspendu or self._en_saisie() or max(i, repere) >= len(self.etapes):
            return
        etape = self.etapes[i]
        texte = self._texte_etape(etape)
        nouveau = script.deplacer(avant, etape, self.etapes[repere], apres)
        if nouveau in (avant, avant + "\n"):
            return

        def pret(r):
            if self.code != avant:
                return
            erreur = r.get("echec") or r.get("erreur")
            if erreur and not self.erreur:
                d = Adw.AlertDialog(
                    heading="Cet ordre n'est pas possible",
                    body=f"« {etape.titre} » ne peut pas aller à cette place, car une étape dépend du résultat d'une autre.\n\n{erreur['message']}",
                )
                d.add_response("ok", "Garder l'ordre actuel")
                d.present(self)
                return
            self._fin_vue()
            self._ecrire_script(nouveau)
            # Le clavier reste sur l'étape, pour la déplacer encore.
            for ligne in list(self.liste):
                if self._texte_etape(self.etapes[ligne.indice]) == texte:
                    ligne.grab_focus()
                    break
            self.liste.unselect_all()

        self.client.demander({"op": "executer", "code": nouveau, "table": None, "limite": 0}, pret, "ordre")

    def voir_etape(self, indice):
        if self._refuser_brouillon():
            return
        self._quitter_page()
        if indice is not None:
            e, connues = self.etapes[indice], self._connues()
            if e.cible in connues and e.cible != self.table:
                self.table, self.choisies = e.cible, []
                self._remplir_onglets()
            siennes = [i for i, propre in extraits.etapes_de(self._entier(), self.table, connues) if propre and self.etapes[i].active]
            if not e.active or indice == siennes[-1]:
                indice = None  # c'est le résultat final
        self.etape_vue = indice
        self.retour.set_visible(indice is not None)
        self._remplir_etapes()
        if indice is None:
            self.liste.unselect_all()
        self._demander_apercu()

    def _ajouter(self, code, table=None, source=False):
        if self._refuser_brouillon():
            return
        self._quitter_page()
        self.etape_vue = None
        self.retour.set_visible(False)
        avant = self.table
        if table:
            self.table = table
        nouveau = script.ajouter(self.code, code)
        if source:
            self._ecrire_script(nouveau)
        else:
            self._engager(nouveau, avant)
        self.extrait.place_cursor(self.extrait.get_end_iter())
        GLib.idle_add(lambda: self.vue.scroll_to_mark(self.extrait.get_insert(), 0, True, 0, 1) and False)

    def _engager(self, nouveau, table):
        """Écrit une étape venue d'un menu. Si le calcul la refuse, le script revient comme il était."""
        ancien = self.code
        self._ecrire_script(nouveau)
        self.engagee = None if self.erreur else (ancien, self.code, table)

    def _refuser_engagee(self, erreur) -> bool:
        """Vrai si l'étape qui vient d'être ajoutée ne peut pas être calculée : elle est retirée, et la table reste affichée."""
        engagee, self.engagee = self.engagee, None
        if not engagee or not erreur or erreur.get("annule") or self.code != engagee[1]:
            return False
        if erreur.get("lecture") and any(importer.en_texte(self._texte_etape(e), erreur["colonne"]) for e in self.etapes if e.genre == "source" and e.active):
            return False  # la valeur vient du fichier : une correction est proposée
        fautive = next((e for e in self.etapes if e.debut <= (erreur.get("ligne") or 0) <= e.fin), None)
        ou = f" (étape « {fautive.titre} »)" if fautive else ""
        self.table = engagee[2] or self.table
        self._ecrire_script(engagee[0])
        self._annoncer_refus(f"Étape refusée{ou} : {erreur['message']}")
        return True

    def _annoncer_refus(self, texte):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(texte), timeout=12, priority=Adw.ToastPriority.HIGH))

    def modifier(self, indice):
        """Rouvre le formulaire d'une étape, avec les colonnes qui existent avant elle."""
        e = self.etapes[indice]
        if e.genre == "source":
            texte = self._texte_etape(e)
            nom, lecture = importer.lire(texte) or sources.lire(texte)
            if not os.path.exists(lecture.chemin):
                self.dire(f"Fichier introuvable : {lecture.chemin}")
                return

            def changer(ligne, _nom):
                self._ecrire_script(script.avec_aides(script.remplacer(self.code, e, ligne), ligne))

            DialogueImport(lecture.chemin, [], changer, lecture, nom, demander=self._lire_source).ouvrir_sur(self)
            return

        if e.operation in ("croise", "vers_large"):
            if self._totalisation(e.cible) == indice:
                self._voir_champs(e.cible)
            else:
                self.dire("Une étape suivante refait cette table : supprimez-la pour régler ce tableau croisé")
            return

        def pret(r):
            if "echec" in r:
                self.dire(r["echec"]["message"])
                return
            tables = {t["nom"]: t["colonnes"] for t in r["tables"]}
            if e.table not in tables:
                self.dire("La table de départ de cette étape n'est pas disponible")
                return
            op = OPERATIONS.get(e.operation) or modules.operation_de(self.code, e.operation)
            self._formulaire(op, e.table, tables, e.params, e)

        self.client.demander({"op": "executer", "code": self.code, "jusqua": e.debut - 1, "limite": 0}, pret)

    # -- opérations ---------------------------------------------------------

    def operation(self, ident, params=None):
        if self.table not in self.tables or self._refuser_brouillon():
            return
        self._quitter_page()
        op = RACCOURCIS_OPS[ident]
        if ident in ("correspondance", "reperer", "joindre", "empiler") and len(self.tables) < 2:
            self.dire({"correspondance": "Ouvrez d'abord la table de correspondance", "reperer": "Ouvrez d'abord la table qui contient la liste à chercher"}.get(ident, "Ouvrez d'abord une deuxième table"))
            return
        if self.etape_vue is not None:
            self.voir_etape(None)
        if ident == "croise":
            self.creer_croise(params)
            return
        self._formulaire(op, self.table, self.tables, params)

    def _formulaire(self, op, table, tables, params, etape=None):
        def proposer(code):
            return script.remplacer(self.code, etape, code) if etape else script.ajouter(self.code, code)

        def fin(code):
            # Dernière ligne de l'étape proposée, dans le script complet.
            return etape.debut + code.count("\n") if etape else proposer(code).count("\n")

        def verifier(code, cible, limite, rappel):
            q = {"op": "executer", "code": proposer(code), "jusqua": fin(code), "table": cible, "limite": limite, "strict": True, "essai": self._essai()}
            self.client.demander(q, rappel, "verification")

        def valeurs(colonne, rappel):
            q = {"op": "valeurs", "code": self.code, "table": table, "colonne": colonne}
            if etape:
                q["jusqua"] = etape.debut - 1
            self.client.demander(q, rappel, "valeurs")

        def repetees(autre, reference, valeur, rappel):
            q = {"op": "repetees", "code": self.code, "table": autre, "colonne": reference, "valeur": valeur}
            if etape:
                q["jusqua"] = etape.debut - 1
            self.client.demander(q, rappel, "valeurs")

        def format_date(colonne, rappel):
            q = {"op": "format_date", "code": self.code, "table": table, "colonne": colonne}
            if etape:
                q["jusqua"] = etape.debut - 1
            self.client.demander(q, rappel, f"format:{colonne}")

        def valider(code, cible):
            if etape:
                self._engager(script.remplacer(self.code, etape, code), self.table)
            else:
                self._ajouter(code, cible)

        f = Formulaire(op, table, tables, params, etape.cible if etape else None, verifier, valeurs, valider, repetees, format_date)
        f.ouvrir_sur(self)
        if f.formule and table == self.table_montree:
            connues = {c for c, _ in tables[table]}

            def inserer(colonne):
                if colonne in connues:
                    f.formule._inserer_colonne((colonne,))
                    f.present()

            self.tableau.capturer(inserer)

    def _double_clic(self, colonne, dtype, v):
        """Garder seulement les lignes qui ont cette valeur, ou les reprendre toutes ; dans une totalisation, aller aux données de départ."""
        if self.outils or self.suspendu:
            return
        i, case = self._totalisation(jusqua=self.etape_vue), self.tableau.grille.case
        if i is not None:
            self._voir_detail(i, colonne, self.tableau.lignes[case[0]])
            return
        try:
            f = remonter.condition(colonne, dtype, v)
            sans = remonter.retirer(self.code, self.table, f) if self.etape_vue is None and not self.brouillon else None
        except FormuleErreur as e:
            self.dire(str(e))
            return
        if sans is None:
            self._filtrer(f)
        elif not self._refuser_brouillon():
            self._ecrire_script(sans)
            self._annoncer_filtre(f"Filtre retiré : {f}")

    def _double_titre(self, colonne):
        i = None if self.outils or self.suspendu else self._totalisation(jusqua=self.etape_vue)
        if i is not None and self.etapes[i].operation != "regrouper" and colonne in OPERATIONS[self.etapes[i].operation].origine(self.etapes[i].params):
            self._voir_detail(i, colonne, None)

    def _voir_detail(self, i, colonne, ligne):
        """Ouvre l'onglet des données de départ, avec les seules lignes de cette case."""
        e, depuis = self.etapes[i], self.table
        if self._refuser_brouillon():
            return
        if e.table == e.cible or e.table not in self.tables:
            self.dire("Les données de départ de ce tableau n'ont pas d'onglet à elles")
            return
        try:
            formules = remonter.conditions(e.operation, e.params, self.tableau.colonnes, ligne, colonne)
            nouveau = remonter.montrer(self.code, e.table, formules)
        except (FormuleErreur, SaisieErreur) as x:
            self.dire(str(x))
            return
        absente = next((c for f in formules for c in script.colonnes_citees(f) if c not in dict(self.tables[e.table])), None)
        if absente:
            self.dire(f"Le champ « {absente} » n'est plus dans {e.table} : impossible de retrouver ces lignes")
            return
        change = nouveau != self.code
        self._onglet(e.table)
        if change:
            self._ecrire_script(nouveau)
            self._annoncer_filtre(f"Détail de {depuis} : {' et '.join(formules) or 'toutes les lignes'}")

    def _annoncer_filtre(self, texte):
        texte = texte if len(texte) <= 90 else texte[:89] + "…"
        self.toasts.dismiss_all()
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(texte), button_label="Annuler", action_name="win.annuler"))

    def _filtrer(self, f):
        table = self.table
        code = OPERATIONS["filtrer"].ecrire(table, {"formule": f})
        self._ajouter(code, table)
        self._annoncer_filtre(f"Filtre : {f}")

    def nouvelle_formule(self, nom="", formule=""):
        if self.table in self.tables and not self.outils and not self.suspendu:
            self._quitter_page()
            self.formule.commencer(nom, formule)

    def nouveau_filtre(self, formule="", etape=None):
        """La ligne de filtre : une condition écrite au-dessus de la table, comme le calcul d'un champ."""
        if self.table in self.tables and not self.outils and not self.suspendu and not self._refuser_brouillon():
            self._quitter_page()
            self.formule.filtrer(formule, etape)

    def _modifier_filtre(self, i):
        """Un filtre de cette table se corrige dans la ligne ; les autres ont leur fenêtre."""
        e = self.etapes[i]
        if e.operation == "filtrer" and e.table == e.cible == self.table and self.etape_vue is None:
            self.nouveau_filtre(e.params["formule"], (i, self._texte_etape(e)))
        else:
            self.modifier(i)

    # -- bouton « + » après la dernière colonne ---------------------------------

    def _totalisation(self, table=None, jusqua=None) -> int | None:
        """Étape qui a regroupé la table affichée, ou celle-ci, si rien ne l'a recréée depuis. `jusqua` : dernière étape à regarder."""
        table = table or self.table
        if self.etape_vue != jusqua or self.brouillon:
            return None
        for i in range(len(self.etapes) - 1 if jusqua is None else jusqua, -1, -1):
            e = self.etapes[i]
            if e.active and e.cible == table:
                if e.operation in ("regrouper", "croise", "vers_large"):
                    return i
                if e.genre == "libre":
                    if table in script.noms(ast.parse(self._texte_etape(e)))[0]:
                        continue  # du code libre qui repart de la table elle-même
                    return None
                if e.genre == "source" or e.table != e.cible or e.operation.startswith("module:"):
                    return None
        return None

    def _plus(self):
        """Une colonne calculée, ou venue d'une autre table ; dans une totalisation, aussi des données de départ."""
        if self.outils or self.suspendu:
            return
        i = self._totalisation()
        calculer = [Entree("Ajouter un champ calculé", trouver("colonne")[1].icone, detail="Une formule sur les champs de cette table", faire=self.nouvelle_formule)]
        if i is not None:
            calculer.insert(0, Entree("Ajouter depuis la source…", trouver("regrouper")[1].icone, detail=f"Un autre champ de {self.etapes[i].table}, calculé de la même façon", faire=self.ajouter_depuis_source))
        combiner = [Entree(trouver("correspondance")[1].titre, trouver("correspondance")[1].icone, detail="Prise dans une autre table, comme RECHERCHEV", faire=lambda: self.operation("correspondance"))]
        combiner.append(Entree(trouver("reperer")[1].titre, trouver("reperer")[1].icone, detail="Tous les textes d'une autre table, trouvés dans des libellés", faire=lambda: self.operation("reperer")))
        bulle = menus.MenuContextuel(Menu("Ajouter un champ", [[("calculer", calculer), ("combiner", combiner)]]))
        g = self.tableau.grille
        g.montrer_bulle(bulle, g._x_plus() + 17, g.entete)

    def ajouter_depuis_source(self):
        i = self._totalisation()
        if i is None or self._refuser_brouillon():
            return
        e = self.etapes[i]
        if e.operation != "regrouper":
            self.modifier(i)  # le tableau croisé a déjà sa liste de champs
            return
        table, avant = self.table, self.code

        def pret(r):
            colonnes = next((t["colonnes"] for t in r.get("tables", []) if t["nom"] == e.table), None)
            if colonnes is None or self.code != avant:
                self.dire("La table de départ de cette étape n'est pas disponible")
                return

            def ajouter(calculs):
                if self.code != avant:
                    self.dire("La trace a changé entre-temps, recommencez")
                    return
                params = e.params | {"calculs": e.params["calculs"] + calculs}
                try:
                    code = OPERATIONS["regrouper"].ecrire(e.table, params, e.cible)
                except SaisieErreur as x:
                    self.dire(str(x))
                    return
                self.tableau.viser = calculs[-1]["nom"]
                self._ecrire_script(script.remplacer(avant, e, code))

            pris = {c for c, _ in self.tables.get(table, [])} | {OPERATIONS["regrouper"]._nom(c) for c in e.params["calculs"]} | set(e.params["cles"])
            AjoutSource(e.table, [c for c in colonnes if c[0] not in e.params["cles"]], pris, e.params["calculs"], ajouter).ouvrir_sur(self)

        self.client.demander({"op": "executer", "code": avant, "jusqua": e.debut - 1, "limite": 0}, pret)

    def _selection(self, noms):
        """Colonnes choisies dans la grille : une colonne calculée rappelle son calcul."""
        self.choisies = noms
        self._rappeler_calcul()
        self._ecrire_pied()

    def _rappeler_calcul(self):
        nom = self.choisies[0] if len(self.choisies) == 1 else None
        i = self.calculs.get(nom)
        if i is None or i >= len(self.etapes) or self.outils or self.page or nom not in self.tableau.affichees:
            self.formule.oublier()
            return
        e = self.etapes[i]
        # Le nom et la formule sont ceux de l'étape, même si la colonne a été renommée ensuite.
        self.formule.rappeler((i, self._texte_etape(e)), e.params)

    def _etape_formule(self, edition):
        """Étape à modifier, ou None si le script a changé depuis son rappel."""
        i, texte = edition
        return self.etapes[i] if i < len(self.etapes) and self._texte_etape(self.etapes[i]) == texte else None

    def _verifier_formule(self, code, limite, rappel, edition=None):
        if self.suspendu:
            return
        q = {"op": "executer", "table": self.table, "limite": limite, "strict": True, "essai": self._essai()}
        if edition:
            e = self._etape_formule(edition)
            if not e:
                rappel({"erreur": {"message": "La trace a changé entre-temps. Fermez la barre et choisissez de nouveau le champ."}})
                return
            q |= {"code": script.remplacer(self.code, e, code), "jusqua": e.debut + code.count("\n")}
        else:
            q["code"] = script.ajouter(self.code, code)
        self.client.demander(q, rappel, "verification")

    def _essai(self) -> int:
        """Lignes sur lesquelles essayer une étape : celles que l'on voit, déjà calculées."""
        return self.limite if self.limite <= 1000 else LIGNES

    def _formule_validee(self, nom, code, edition=None):
        self.tableau.viser = nom or None
        if edition:
            if e := self._etape_formule(edition):
                self._engager(script.remplacer(self.code, e, code), self.table)
            return
        self._ajouter(code, self.table)

    def formater(self, colonne, dtype, plusieurs=None):
        """Change l'affichage d'une colonne, ou de plusieurs, jamais les valeurs."""
        table, colonnes = self.table_montree, self.tableau.colonnes
        i = [c for c, _ in colonnes].index(colonne)
        exemples = [x[i] for x in self.tableau.lignes if x[i] is not None]

        def valider(code, toutes):
            genre = formats.genre(dtype)
            choisies = [c for c, t in colonnes if formats.genre(t) == genre] if toutes else plusieurs or [colonne]
            nouveau = script.changer_formats(self.code, table, choisies, code)
            if not code:
                # Un format repris d'une autre table doit aussi disparaître ici.
                connus = script.formats(nouveau)
                nouveau = script.changer_formats(nouveau, table, [c for c in choisies if script.format_de(connus, table, c)], script.STANDARD)
            self._ecrire_script(nouveau)

        DialogueFormat(", ".join(plusieurs or [colonne]), dtype, script.format_de(script.formats(self.code), table, colonne), exemples, valider).ouvrir_sur(self)

    def _reglages(self) -> dict:
        return {"masquer": [], "figer": [], "lignes": 0} | script.vues(self.code).get(self.table_montree, {})

    def _menu_colonne(self, nom, dtype):
        if self.outils or self.suspendu:
            return None
        self.choisies = [nom]
        self._ecrire_pied()  # le clic droit choisit aussi le champ
        vue = self._reglages()
        return menu_valeur.colonne(nom, dtype, nom in self.tableau.grille.filtrees, nom in vue["figer"], bool(vue["masquer"]), self.tableau.colonnes)

    def _menu_selection(self, noms):
        if self.outils or self.suspendu:
            return None
        self.choisies = noms
        return menu_valeur.selection(noms, self.tableau.colonnes, self._reglages()["figer"])

    def _menu_ligne(self, n):
        if self.outils or self.suspendu:
            return None
        self.tableau.grille.case = (n, 0)
        vue = self._reglages()
        return menu_valeur.figer(False, bool(vue["lignes"] or vue["figer"]))

    def _changer_vue(self, **reglages):
        self._ecrire_script(script.changer_vue(self.code, self.table_montree, **reglages))

    def _action_vue(self, p):
        action, c = p
        if action == "afficher":
            self._changer_vue(masquer=[x for x in self._reglages()["masquer"] if c and x != c])
        elif action == "rouvrir" and c in self.tables and not self.suspendu:
            self._ecrire_script(script.changer_vue(self.code, c, ferme=False))
            self._onglet(c)

    def _masquer(self, noms):
        cachees = self._reglages()["masquer"]
        cachees = cachees + [c for c in noms if c not in cachees]
        if {c for c, _ in self.tableau.colonnes} <= set(cachees):
            self.dire("Il faut garder au moins un champ visible")
            return
        self._changer_vue(masquer=cachees)

    def _figer(self, noms=None, lignes=None):
        vue = self._reglages()
        self._changer_vue(figer=vue["figer"] if noms is None else noms, lignes=vue["lignes"] if lignes is None else lignes)

    # -- menu « Champ » -------------------------------------------------------

    def _champs_choisis(self) -> list[str]:
        connues = dict(self.tableau.colonnes)
        return [] if self.page else [c for c in self.choisies if c in connues]

    def _cible_champ(self) -> str:
        noms = self._champs_choisis()
        if not noms:
            return "Cliquez d'abord sur le titre d'un champ pour agir sur lui, sinon il vous sera demandé."
        return f"Agit sur le champ « {noms[0]} »" if len(noms) == 1 else f"Agit sur les {len(noms)} champs choisis"

    def _etat_champ(self, a):
        """Titre et disponibilité d'une action, d'après les colonnes choisies."""
        noms, types = self._champs_choisis(), dict(self.tableau.colonnes)
        if a.id == "figer" and noms and set(noms) <= set(self._reglages()["figer"]):
            return "Ne plus figer", True
        if a.id == "supprimer" and noms:
            return "Supprimer", True
        if a.id == "format":
            genres = {formats.genre(types[c]) for c in noms}
            return None, len(genres) == 1 and bool(genres.pop())
        return None, bool(noms) or not a.choix

    def _action_champ(self, action):
        noms = self._champs_choisis()
        if action == "figer" and noms and set(noms) <= set(self._reglages()["figer"]):
            action = "liberer"
        if not noms:
            if action in RACCOURCIS_OPS:
                self.operation(action)
        elif action == "colonne":
            self.operation("colonne", {"formule": crochets(noms[0])} if len(noms) == 1 else None)
        elif action in ("remplir", "correspondance") or len(noms) == 1:
            self._entete((action, noms[0]))
        else:
            self._action_selection((action, ""))

    def _action_selection(self, p):
        """Action sur les colonnes choisies ensemble."""
        action, t = p[0], self.table
        noms, types = list(self.choisies), dict(self.tableau.colonnes)
        noms = [c for c in noms if c in types]
        if not noms:
            return
        ecran = [c for c in self.tableau.affichees if c in noms]
        nombres = [c for c in ecran if formats.genre(types[c]) == "nombre"]
        directes = {
            "asc": ("trier", {"cles": [{"colonne": c, "sens": "asc"} for c in noms]}), "desc": ("trier", {"cles": [{"colonne": c, "sens": "desc"} for c in noms]}),
            "doublons": ("dedoublonner", {"colonnes": ecran}), "pleines": ("retirer_vides", {"colonnes": ecran}),
            "garder": ("garder", {"colonnes": ecran}), "supprimer": ("supprimer", {"colonnes": ecran}),
        }
        # Tout va en lignes, dans l'ordre du choix ; seuls les décimaux, que l'on ne regroupe pas, vont dans les valeurs.
        mesures = [c for c in noms if libelle_type(types[c]) == "décimal"]
        fenetres = {
            "renommer": ("renommer", {"noms": [{"colonne": c, "nouveau": c} for c in ecran]}), "convertir": ("convertir", {"types": [{"colonne": c} for c in ecran]}),
            "long": ("vers_long", {"colonnes": ecran}), "reperer": ("reperer", {"dans": ecran}),
            "croise": ("croise", {"index": [c for c in noms if c not in mesures], "valeurs": [{"colonne": c, "fonction": "sum"} for c in mesures]}),
        }
        if action in directes:
            op, params = directes[action]
            self._ajouter(OPERATIONS[op].ecrire(t, params), t)
        elif action in fenetres:
            self.operation(*fenetres[action])
        elif action in ("somme", "moyenne"):
            fonction = "SOMME" if action == "somme" else "MOYENNE"
            self.nouvelle_formule("total" if action == "somme" else "moyenne", f"{fonction}({'; '.join(map(crochets, nombres))})")
        elif action == "assembler":
            self.nouvelle_formule("_".join(noms[:3]), ' & " " & '.join(map(crochets, noms)))
        elif action == "masquer":
            self._masquer(noms)
        elif action == "isoler":
            self._masquer([c for c in types if c not in noms])
        elif action == "figer":
            fixes = self._reglages()["figer"]
            self._figer(fixes + [c for c in ecran if c not in fixes])
        elif action == "liberer":
            self._figer([c for c in self._reglages()["figer"] if c not in noms])
        elif action == "format":
            self.formater(noms[0], types[noms[0]], noms)
        elif action == "stats":
            self.statistiques_vue(colonnes=ecran)
        elif action == "copier":
            self.copier(ecran)
        elif action == "excel":
            self.exporter("vue", "xlsx", ecran)

    def _entete(self, p):
        action, c = p
        t = self.table
        directes = {
            "asc": ("trier", {"cles": [{"colonne": c, "sens": "asc"}]}), "desc": ("trier", {"cles": [{"colonne": c, "sens": "desc"}]}),
            "supprimer": ("supprimer", {"colonnes": [c]}), "pleines": ("retirer_vides", {"colonnes": [c]}), "doublons": ("dedoublonner", {"colonnes": [c]}),
        }
        fenetres = {
            "filtrer": ("filtrer", {"formule": f"{crochets(c)} "}), "renommer": ("renommer", {"noms": [{"colonne": c, "nouveau": c}]}),
            "convertir": ("convertir", {"types": [{"colonne": c}]}), "remplir": ("remplir", {"colonne": c}), "correspondance": ("correspondance", {"cle": c}), "reperer": ("reperer", {"dans": [c]}),
            "regrouper": ("regrouper", {"cles": [c]}),
        }
        if action in directes:
            op, params = directes[action]
            self._ajouter(OPERATIONS[op].ecrire(t, params), t)
        elif action in fenetres:
            self.operation(*fenetres[action])
        elif action == "formule":
            self.nouvelle_formule(formule=crochets(c))
        elif action == "filtre":
            self.nouveau_filtre(crochets(c))
        elif action == "defiltrer":
            self._defiltrer(c)
        elif action == "masquer":
            self._masquer([c])
        elif action == "demasquer":
            self._changer_vue(masquer=[])
        elif action == "figer":
            self._figer([*self._reglages()["figer"], c])
        elif action == "figer-jusqu":
            self._figer(self._jusqua(c))
        elif action == "liberer":
            self._figer([x for x in self._reglages()["figer"] if x != c])
        elif action == "format":
            self.formater(c, dict(self.tableau.colonnes)[c])
        elif action == "stats":
            self.statistiques(c)

    def _jusqua(self, c) -> list[str]:
        affichees = self.tableau.affichees
        return affichees[: affichees.index(c) + 1]

    def _defiltrer(self, c):
        """Retire les filtres qui portent sur cette colonne, en partant de la fin."""
        fin = None if self.etape_vue is None else self.etape_vue + 1
        filtres, _ = script.etat_colonnes(self.etapes[:fin], self.table)
        code = self.code
        for i in sorted((i for i, citees in filtres.items() if c in citees), reverse=True):
            code = script.supprimer(code, self.etapes[i])
        self._fin_vue()
        self._ecrire_script(code)

    # -- filtre à cases à cocher -----------------------------------------------

    def _filtres_de(self, c) -> list[int]:
        """Étapes de filtre qui ne parlent que de cette colonne, et que l'on peut donc remplacer."""
        trouves = []
        for i in range(len(self.etapes) - 1, -1, -1):
            e = self.etapes[i]
            if e.cible != self.table or not e.active:
                if e.active and e.genre == "libre":
                    break  # du code libre a pu lire ou changer cette table
                continue
            p = e.params
            if e.operation == "filtrer":
                if script.colonnes_citees(p["formule"]) == {c} and not AGREGATS.search(self._texte_etape(e)):
                    trouves.append(i)
            elif e.table != e.cible or not (
                e.operation in ("trier", "correspondance", "reperer", "retirer_vides") or (e.operation == "colonne" and p["nom"] != c)
                or (e.operation == "convertir" and c not in [t["colonne"] for t in p["types"]])
            ):
                break
        return trouves[::-1]

    def _filtre_colonne(self, c, dtype):
        """La bulle ouverte par la flèche d'un titre."""
        if self.outils or self.suspendu or self._en_saisie() or self.table not in self.tables:
            return None
        table, avant = self.table, self.code
        siens = self._filtres_de(c) if self.etape_vue is None else []
        base, gardes = avant, [traduire(self.etapes[i].params["formule"]) for i in siens]
        for i in reversed(siens):
            base = script.supprimer(base, self.etapes[i])
        # Une autre table a pu être calculée avec ces filtres : elle ne sert pas ici, seule la nôtre est lue.
        requete = {"op": "choix", "code": base, "table": table, "colonne": c, "gardes": gardes}
        if self.etape_vue is not None:
            requete["jusqua"] = self.etapes[self.etape_vue].fin
        f = formats.compiler(self._formats(table, self.tableau.colonnes).get(c, ""), dtype)

        def appliquer(mode, valeurs, vides):
            if self.code != avant:
                self.dire("La trace a changé entre-temps, rouvrez le filtre")
                return
            if mode == "tout":
                if siens:
                    self._ecrire_script(base)
                return
            try:
                formule = menu_valeur.formule_choix(c, dtype, valeurs, mode == "exclure", vides)
                code = OPERATIONS["filtrer"].ecrire(table, {"formule": formule})
            except (FormuleErreur, SaisieErreur, ValueError) as e:
                self.dire(str(e))
                return
            if not siens:
                self._filtrer(formule)
                return
            nouveau = script.remplacer(avant, self.etapes[siens[-1]], code)
            for i in reversed(siens[:-1]):
                nouveau = script.supprimer(nouveau, self.etapes[i])
            self._ecrire_script(nouveau)

        return FiltreColonne(
            c, lambda v: f(v)[0] if f else cellule(v, dtype),
            lambda texte, rappel: self.client.demander(requete | {"recherche": texte}, rappel, "valeurs"),
            appliquer, lambda sens: self._entete((sens, c)), lambda: self._entete(("filtrer", c)),
            (lambda: self._defiltrer(c)) if c in self.tableau.grille.filtrees else None,
        )

    # -- clic droit sur une valeur --------------------------------------------

    def _menu_valeur(self, nom, dtype, v):
        if self.outils or self.suspendu:
            return None
        self.valeur, self.choisies = (nom, dtype, v), [nom]
        vue = self._reglages()
        return menu_valeur.construire(nom, dtype, v, self.tableau.colonnes, self._menu_colonne(nom, dtype), bool(vue["lignes"] or vue["figer"]))

    def _action_valeur(self, p):
        action, argument = p
        c, dtype, v = self.valeur
        if action == "filtre":
            self._filtrer(argument)
        elif action == "ouvrir":
            self.operation("filtrer", {"formule": argument})
        elif action == "copier":
            self.get_clipboard().set("" if v is None else cellule(v, dtype))
        elif action in ("figer-lignes", "figer-colonnes", "figer-deux", "liberer"):
            case = self.tableau.grille.case
            lignes = case[0] + 1 if case else 0
            if action == "liberer":
                self._figer([], 0)
            elif action == "figer-lignes":
                self._figer(None, lignes)
            else:
                self._figer(self._jusqua(c), lignes if action == "figer-deux" else None)
        elif action == "stats":
            self.statistiques_vue(menu_valeur.filtres(c, dtype, v)[0][0][2])
        elif action == "remplacer" and v is None:
            self.operation("remplir", {"colonne": c})
        elif action == "remplacer":
            f = valeur(float(v) if dtype.startswith("Decimal") else v, dtype)
            self.operation("colonne", {"nom": c, "formule": f"SI({crochets(c)} = {f}; {f}; {crochets(c)})"})
        elif action == "regrouper":
            self.operation("regrouper", {"cles": self.choisies})
        else:
            nombres = [n for n, t in self.tableau.colonnes if formats.genre(t) == "nombre" and n not in self.choisies]
            choisies = [argument] if action == "somme" else nombres
            calculs = [{"fonction": "len", "colonne": ""}] if action == "nombre" else [{"fonction": "sum", "colonne": n, "nom": n} for n in choisies]
            op, params = OPERATIONS["regrouper"], {"cles": self.choisies, "calculs": calculs}
            nom = script.nom_libre(op.nom_propose(self.table, params), self._connues())
            self._ajouter(op.ecrire(self.table, params, nom), nom)

    def _requete_table(self, **q):
        q |= {"code": self.code, "table": self.table}
        if self.etape_vue is not None:
            q["jusqua"] = self.etapes[self.etape_vue].fin
        return q

    def statistiques(self, colonne, requete=None, dtype=None, code=None):
        requete = requete or self._requete_table()
        if dtype is None:
            dtype, code = dict(self.tableau.colonnes).get(colonne, ""), self._formats(self.table_montree, self.tableau.colonnes).get(colonne, "")

        def pret(r):
            if "echec" in r:
                self.dire(r["echec"]["message"])
                return
            StatistiquesColonne(colonne, r, dtype, code).ouvrir_sur(self)

        self.client.demander(requete | {"op": "statistiques", "colonne": colonne}, pret, "mesure")

    def statistiques_vue(self, formule=None, colonnes=None):
        """Ouvre un onglet avec les mesures de chaque colonne de la vue, ou des seules lignes qui vérifient une formule."""
        if self.table not in self.tables or self.suspendu or self.page:
            return
        table, etat = self.table, {"table": self.table}
        titre = f"{table} : {formule}" if formule else f"{table} : {', '.join(colonnes)}" if colonnes else table
        cle = next((k for k, p in self.pages.items() if p.titre == titre), None) or f"stats:{max([0, *(int(k[6:]) for k in self.pages)]) + 1}"
        sauf = self._cachees()
        jusqua = self.etapes[self.etape_vue].fin if self.etape_vue is not None else None

        def requete():
            """Toujours sur le script actuel : « Actualiser » suit donc les changements."""
            table = etat["table"]  # la table a pu être renommée
            q = {"code": self.code, "table": table}
            if jusqua is not None:
                q["jusqua"] = jusqua
            if formule:
                code = "\n".join(q["code"].splitlines()[: q.pop("jusqua", None)])
                q["code"] = script.ajouter(code, OPERATIONS["filtrer"].ecrire(table, {"formule": formule}))
            connues = [c for c, _ in self.tables.get(table, [])] if jusqua is None else [c for c, _ in self.tableau.colonnes]
            q["colonnes"] = [c for c in connues if (c in colonnes if colonnes else c not in sauf)]
            return q

        def pret(r):
            if "echec" in r:
                self.dire(r["echec"]["message"])
                return
            codes = self._formats(etat["table"], [(c["nom"], c["type"]) for c in r["colonnes"]])
            etat["types"] = {c["nom"]: c["type"] for c in r["colonnes"]}
            if cle not in self.pages:
                page = self.pages[cle] = PageStatistiques(titre, detail, calculer, lambda: self.get_clipboard().set(page.texte()))
                page.table = etat["table"]
                page.renommee = lambda nom: etat.update(table=nom)
                self.contenus.add_named(page, cle)
            self.pages[cle].montrer(r, codes)
            self._ouvrir_page(cle)

        def detail(c):
            self.statistiques(c, etat["requete"], etat["types"][c], self._formats(etat["table"], [(c, "")]).get(c, ""))

        def calculer():
            etat["requete"] = requete()
            self.client.demander(etat["requete"] | {"op": "statistiques_vue"}, pret, "mesure")

        calculer()

    def _ouvrir_page(self, cle):
        self.formule.abandonner()
        self.page = cle
        self.contenus.set_visible_child_name(cle)
        self.filtres.set_visible(False)
        self._ecrire_pied()
        self.pied.set_label("Page de statistiques")
        self._remplir_onglets()
        self._appliquer_verrou()

    def _quitter_page(self):
        """Revient à la table, si l'on regardait une page de statistiques."""
        if not self.page:
            return
        self.page = None
        self.contenus.set_visible_child_name("table")
        self.pied.set_label("")
        self._remplir_onglets()
        self._appliquer_verrou()

    def _fermer_page(self, cle):
        regardee = self.page == cle
        self.contenus.remove(self.pages.pop(cle))
        if regardee:
            self._quitter_page()
            self._demander_apercu()
        else:
            self._remplir_onglets()

    def _fermer_pages(self):
        for cle in list(self.pages):
            self.contenus.remove(self.pages.pop(cle))
        self._quitter_page()

    def _changer_limite(self, bouton):
        self.limite = bouton.get_value_as_int()
        self._demander_apercu()

    # -- onglets ------------------------------------------------------------

    def _remplir_onglets(self):
        visibles = self._tables_visibles()
        self._projeter()
        self._remplir_etapes()
        contenu = [(nom, nom, "x-office-spreadsheet-symbolic", True) for nom in visibles]
        contenu += [(cle, f"Statistiques : {page.titre}", "view-list-symbolic", True) for cle, page in self.pages.items()]
        self.onglets.montrer(contenu, self.page or self.table, [t for t in self._connues() if t not in visibles])

    def _tables_visibles(self) -> list[str]:
        """Tables qui ont un onglet : une table fermée n'en a plus, sauf pendant qu'on la regarde."""
        code = self.code
        vues, rangs = script.vues(code), script.ordre(code)
        tables = sorted(self._connues(), key=lambda t: rangs.index(t) if t in rangs else len(rangs))
        return [t for t in tables if t == self.table or not vues.get(t, {}).get("ferme")]

    def _deplacer_onglet(self, table, repere, apres):
        if self.outils or self.suspendu or self._en_saisie():
            return
        rangs = script.ordre(self.code)
        tables = sorted(self._connues(), key=lambda t: rangs.index(t) if t in rangs else len(rangs))
        if table not in tables or repere not in tables:
            return
        tables.remove(table)
        tables.insert(tables.index(repere) + apres, table)
        # L'ordre de création se passe de réglage.
        self._ecrire_script(script.changer_ordre(self.code, [] if tables == self._connues() else tables))
        self._remplir_onglets()

    def _renommer_table(self, ancien, texte) -> str | None:
        """Rend un message si le nom ne convient pas."""
        if self.outils or self.suspendu or self._en_saisie() or ancien not in self._connues():
            return "La trace vient de changer, réessayez dans un instant"
        if not texte.strip():
            return "Écrivez un nom"
        nouveau = identifiant(texte)
        if nouveau == ancien:
            return None
        if nouveau in script.noms_pris(self.code) | set(self._connues()):
            return f"« {nouveau} » est déjà utilisé"
        code = script.renommer_table(self.code, ancien, nouveau)
        if ancien in self.croises:
            self.croises[nouveau] = self.croises.pop(ancien)
        if self.table == ancien:
            self.table = nouveau
        if self.table_montree == ancien:
            self.table_montree = nouveau
        for page in self.pages.values():
            if page.table == ancien:
                page.renommer(ancien, nouveau)
        self.formule.abandonner()
        self._ecrire_script(code)
        self.actualiser()
        if nouveau != texte.strip():
            self.dire(f"Table renommée {nouveau} : son nom n'a que des lettres sans accent, des chiffres et _")
        return None

    def _fermer_onglet(self, cle):
        if cle in self.pages:
            self._fermer_page(cle)
        else:
            self._fermer_table(cle)

    def _fermer_table(self, table):
        """Retire la table et ses étapes, ou ferme seulement son onglet si d'autres tables s'en servent."""
        if self.outils or self.suspendu or self._en_saisie() or table not in self._connues():
            self.dire("La trace vient de changer ou contient une erreur, réessayez ensuite" if self._en_saisie() else "Impossible de fermer une table pour le moment")
            return
        try:
            nouveau, dependants = script.fermer(self.code, table)
        except script.ScriptErreur as e:
            self.dire(str(e))
            return
        visibles = self._tables_visibles()
        i = visibles.index(table) if table in visibles else 0
        reste = [t for t in visibles if t != table]
        if dependants:
            if not reste:
                self.dire(f"{table} sert encore à calculer {', '.join(dependants)} : rouvrez d'abord un autre onglet")
                return
            nouveau = script.changer_vue(self.code, table, ferme=True)
            texte = f"Onglet fermé. {table} reste dans la trace, car elle sert à {', '.join(dependants[:3])}"
        else:
            texte = f"Table {table} fermée, avec ses étapes. Le fichier n'est pas touché"
            for cle in [k for k, p in self.pages.items() if p.table == table]:
                self._fermer_page(cle)
        self.formule.abandonner()
        self._fin_vue()
        if self.table == table:
            cachees = [t for t in self._connues() if t != table]
            self.table, self.choisies = (reste[max(i - 1, 0)] if reste else cachees[-1] if cachees else None), []
        self._ecrire_script(nouveau)
        self.toasts.dismiss_all()  # « Annuler » ne vaut que pour la dernière fermeture
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(texte), button_label="Annuler", action_name="win.annuler", timeout=8))

    def _onglet(self, cle):
        if cle in self.pages:
            self._ouvrir_page(cle)
            return
        if cle != self.table and self._refuser_brouillon():
            self._remplir_onglets()
            return
        self._quitter_page()
        self.table, self.etape_vue, self.choisies = cle, None, []
        self.formule.abandonner()
        self.retour.set_visible(False)
        self.liste.unselect_all()
        self._remplir_onglets()
        self._demander_apercu()

    # -- fichiers -----------------------------------------------------------

    def choisir_fichier(self):
        filtre = Gtk.FileFilter(name="Données et traces")
        for s in (*sources.TEXTES, *sources.GENRES, *sources.DIRECTS, ".py"):
            filtre.add_suffix(s[1:])
        tout = Gtk.FileFilter(name="Tous les fichiers")
        tout.add_pattern("*")
        filtres = Gio.ListStore(item_type=Gtk.FileFilter)
        filtres.append(filtre)
        filtres.append(tout)

        def choisi(d, res):
            try:
                fichiers = d.open_multiple_finish(res)
            except GLib.Error:
                return
            for f in fichiers:
                self.ouvrir(f.get_path())

        Gtk.FileDialog(title="Ouvrir", filters=filtres).open_multiple(self, None, choisi)

    def assembler(self):
        """De nombreux fichiers des mêmes données deviennent un seul Parquet, ouvert comme une table ordinaire."""
        self.travaux.montrer("assemblage")

    def ouvrir(self, chemin: str | None):
        if chemin and self.modules.prendre(chemin):
            return
        self.travaux.montrer("donnees")
        if not chemin or not os.path.isfile(chemin):
            self.dire("Ce fichier n'est pas accessible")
            return
        chemin = chemin_simple(chemin)
        genre = os.path.splitext(chemin)[1].lower()
        if self.suspendu and genre != ".py":
            self.dire("Acceptez ou fermez d'abord la trace ouverte")
            return
        if genre == ".py":
            self._ouvrir_script(chemin)
            return
        genre_lu = sources.genre_de(chemin)
        if genre_lu == "direct":
            nom = script.nom_libre(identifiant(os.path.splitext(os.path.basename(chemin))[0]), self._connues())
            self._ajouter(f"{nom} = pl.{sources.DIRECTS.get(genre, 'scan_parquet')}({chaine(chemin)})", nom, source=True)
        else:
            DialogueImport(chemin, self._connues(), self._ajouter, genre=genre_lu, demander=self._lire_source).ouvrir_sur(self)

    def _lire_source(self, requete, rappel):
        self.client.demander(requete, rappel, "source")

    def _ouvrir_script(self, chemin):
        try:
            with open(chemin, encoding="utf-8") as f:
                texte = f.read()
        except (OSError, UnicodeError) as e:
            self.dire(str(e))
            return

        def faire():
            self.client.annuler()
            self.suspendu = True
            self.panneau.set_sensitive(False)
            self.barre.set_sensitive(False)
            self.menu_export.set_sensitive(False)
            self.formule.vider()
            self.saisi, self.brouillon = False, None
            self._fermer_pages()
            self.tables, self.table, self.etape_vue = {}, None, None
            self._montrer_erreur(None)
            self.zone_sortie.set_visible(False)
            self.retour.set_visible(False)
            self.pied.set_label("")
            try:
                self.etapes = script.etapes(texte)  # simple lecture, sans exécuter
            except script.ScriptErreur:
                self.etapes = []
            self.tableau.montrer([], [])
            self.tampon.begin_irreversible_action()
            self.tampon.set_text(texte)
            self.tampon.end_irreversible_action()
            self.tampon.set_modified(False)
            self._remplir_onglets()
            self.fichier = chemin
            self.titre.set_subtitle(os.path.basename(chemin))
            self.pile.set_visible_child_name("travail")
            self._dire_banniere("Une trace peut agir sur tous vos fichiers. Lisez-la avant de l'exécuter.", "Exécuter", self._accepter)

        self._proteger(faire)

    def _accepter(self):
        self.suspendu = False
        self.panneau.set_sensitive(True)
        self.banniere.set_revealed(False)
        try:
            entier = self._entier()
            if (nomme := extraits.sans_generique(entier)) != entier:
                self._changer_texte(self.tampon, nomme)
        except script.ScriptErreur:
            pass  # l'erreur est montrée avec sa ligne
        self.actualiser()

    def nouveau(self):
        def faire():
            self.client.annuler()
            self.saisi, self.brouillon = False, None
            self.suspendu, self.fichier, self.table, self.etape_vue = False, None, None, None
            self._fermer_pages()
            self.formule.vider()
            self.banniere.set_revealed(False)
            self.panneau.set_sensitive(True)
            self.titre.set_subtitle("")
            self.tampon.set_text("")
            self.tampon.set_modified(False)
            self.actualiser()
            self.pile.set_visible_child_name("accueil")

        self._proteger(faire)

    def enregistrer(self, ensuite=None):
        """Le fichier contient toujours le script entier, avec le nom de chaque table."""
        if self._refuser_brouillon():
            return

        def ecrire(chemin):
            try:
                with open(chemin + ".tmp", "w", encoding="utf-8") as f:
                    f.write(self.code)
                os.replace(chemin + ".tmp", chemin)
            except OSError as e:
                self.dire(str(e))
                return
            self.fichier = chemin
            self.tampon.set_modified(False)
            self.titre.set_subtitle(os.path.basename(chemin))
            self.dire("Trace enregistrée")
            if ensuite:
                ensuite()

        if self.fichier:
            ecrire(self.fichier)
            return

        def choisi(d, res):
            try:
                ecrire(d.save_finish(res).get_path())
            except GLib.Error:
                pass

        Gtk.FileDialog(title="Enregistrer la trace", initial_name=f"{self.table or 'trace'}.py").save(self, None, choisi)

    def _reste_a_enregistrer(self) -> bool:
        self._reporter()
        return bool(self.brouillon) or self.tampon.get_modified() and bool(self._entier().strip())

    def _proteger(self, faire):
        """Propose d'enregistrer un script modifié avant de le perdre."""
        if not self._reste_a_enregistrer():
            faire()
            return
        d = Adw.AlertDialog(heading="Enregistrer la trace ?", body="Le travail non enregistré sera perdu.")
        d.add_response("annuler", "Annuler")
        d.add_response("perdre", "Ne pas enregistrer")
        d.add_response("garder", "Enregistrer")
        d.set_response_appearance("perdre", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_response_appearance("garder", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("annuler")

        def reponse(_d, r):
            if r == "perdre":
                faire()
            elif r == "garder":
                self.enregistrer(faire)

        d.connect("response", reponse)
        d.present(self)

    def exporter(self, portee="table", genre="csv", colonnes=None):
        """La table entière, la vue sans ses colonnes masquées, ou les seules lignes montrées."""
        if self.page:
            page = self.pages[self.page]
            requete = {"op": "exporter", "contenu": page.brut, "titres": COLONNES, "francais": config.lire("csv_francais")}
            self._demander_fichier("Exporter les statistiques", f"statistiques_{self.table}", genre, requete)
            return
        if not self.table:
            return
        table = self.table_montree or self.table
        requete = self._requete_table(op="exporter", francais=config.lire("csv_francais"), formats=self._formats_excel(table, self.tableau.colonnes))
        if portee == "lignes":
            requete["lignes"] = self.limite
        if portee != "table":
            requete["colonnes"] = colonnes or self.tableau.affichees
            if not requete["colonnes"]:
                self.dire("Aucun champ n'est affiché : effacez la recherche de champs")
                return
        self._demander_fichier(f"Exporter {table}", f"{table}{'_extrait' if portee == 'lignes' else ''}", genre, requete)

    def _demander_fichier(self, titre, nom, genre, requete):
        filtres = Gio.ListStore(item_type=Gtk.FileFilter)
        f = Gtk.FileFilter(name={"csv": "CSV", "xlsx": "Excel", "parquet": "Parquet"}[genre])
        f.add_suffix(genre)
        filtres.append(f)

        def choisi(d, res):
            try:
                chemin = d.save_finish(res).get_path()
            except GLib.Error:
                return
            if not chemin.lower().endswith(f".{genre}"):
                chemin += f".{genre}"
                if os.path.exists(chemin):
                    self.dire(f"{os.path.basename(chemin)} existe déjà : choisissez un autre nom")
                    return
            self.exporter_vers(chemin, requete)

        Gtk.FileDialog(title=titre, initial_name=f"{nom}.{genre}", filters=filtres).save(self, None, choisi)

    def exporter_classeur(self):
        """Plusieurs tables dans un classeur, une feuille par table."""
        if not self.tables:
            return
        d = FenetreOutil("Classeur Excel", 620, 560, "classeur")
        bouton = Gtk.Button(label="Choisir le fichier", css_classes=["suggested-action"])
        choix = ListeCoches(
            "Une feuille par table", [(t, t, f"{len(c)} champs") for t, c in self.tables.items()], list(self.tables),
            lambda: bouton.set_sensitive(bool(choix.valeur())),
        )

        def suite(*_):
            tables = [t for t in self.tables if t in choix.valeur()]
            d.close()
            q = {"op": "exporter", "code": self.code, "tables": tables, "formats": {t: self._formats_excel(t, self.tables[t]) for t in tables}}
            self._demander_fichier("Enregistrer le classeur", "classeur", "xlsx", q)

        bouton.connect("clicked", suite)
        for cote in ("top", "bottom", "start", "end"):
            getattr(choix, f"set_margin_{cote}")(18)
        vue = Adw.ToolbarView(content=choix)
        vue.add_top_bar(barre_choix(d, bouton))
        d.set_content(vue)
        d.ouvrir_sur(self)

    def copier(self, noms=None):
        """Copie les lignes affichées, avec des valeurs qu'un tableur français relit."""
        if self.page:
            self.get_clipboard().set(self.pages[self.page].texte())
            self.dire("Statistiques copiées")
            return
        toutes = [c for c, _ in self.tableau.colonnes]
        places = [toutes.index(c) for c in noms or self.tableau.affichees]
        if not places:
            return
        colonnes, lignes = [self.tableau.colonnes[i] for i in places], [[x[i] for i in places] for x in self.tableau.lignes]
        self.get_clipboard().set(tsv(colonnes, lignes))
        self.dire(f"{nombre(len(lignes))} ligne{'s' if len(lignes) > 1 else ''} copiée{'s' if len(lignes) > 1 else ''}")

    def exporter_vers(self, chemin, requete):
        lus = [s for s in (script.chemin_source(n) for n in script.analyser_python(self.code).body) if s]
        if any(os.path.exists(s) and os.path.exists(chemin) and os.path.samefile(s, chemin) for s in lus):
            self.dire("Ce fichier est une source de la trace : choisissez un autre nom")
            return

        def fini(r):
            self.exports.remove(tache)
            self._etat_taches()
            if "echec" in r:
                if not r["echec"].get("annule"):
                    d = Adw.AlertDialog(heading="L'export a échoué", body=r["echec"]["message"])
                    d.add_response("ok", "Fermer")
                    d.present(self)
            else:
                self.dire(f"{os.path.basename(chemin)} : {taille(r['taille'])}")

        tache = Tache(requete | {"chemin": chemin}, fini)
        self.exports.append(tache)
        self._etat_taches()

    # -- conversion en arrière-plan ------------------------------------------

    def _convertir(self, sources):
        utiles = {s["cle"] for s in sources}
        for cle, tache in list(self.conversions.items()):
            if cle not in utiles:
                tache.annuler()
        for s in sources:
            cle = s["cle"]
            if s["pret"] or cle in self.conversions or cle in self.refusees:
                continue
            dossier = config.lire("cache") or os.path.join(GLib.get_user_cache_dir(), "banquise")
            dossier = os.environ.get("BANQUISE_CACHE") if os.environ.get("BANQUISE_CACHE") and not config.lire("cache") else dossier
            os.makedirs(dossier, exist_ok=True)
            besoin = s["taille"] * (0.5 if s["encodage"] == "utf-8" else 1.6)
            libre = shutil.disk_usage(dossier).free
            if besoin > libre:
                self.refusees[cle] = "disque"
                suite = "Le fichier sera relu en entier à chaque calcul, plus lentement." if s["encodage"] == "utf-8" else "Seul le début du fichier est lisible."
                self._dire_banniere(
                    f"Il faudrait environ {taille(besoin)} libres dans le cache, et il reste {taille(libre)}. {suite}", "Changer de disque", self.preferences
                )
                continue
            self.conversions[cle] = tache = Tache({"op": "convertir", **s}, lambda r, s=s: self._converti(r, s))
            tache.total = s["taille"] * (1 if s["encodage"] == "utf-8" else 2)
        self._etat_taches()

    def _converti(self, r, s):
        self.conversions.pop(s["cle"], None)
        self._etat_taches()
        if "echec" in r:
            if not r["echec"].get("annule"):
                self.refusees[s["cle"]] = "erreur"
                self._montrer_erreur(r["echec"])
            return
        garder = [s["cle"], *self.conversions]
        self.client.demander({"op": "cache", "garder": garder, "maximum": int(config.lire("cache_max_go") * 1e9)}, lambda _r: None)
        self.actualiser()

    def _etat_taches(self):
        self.avancement.set_visible(bool(self.conversions or self.exports))

    def _progression(self):
        if self.conversions:
            total = sum(t.total for t in self.conversions.values())
            fait = sum(min(t.lus(), t.total) for t in self.conversions.values())
            self.avancement.set_fraction(min(fait / total, 0.99) if total else 0)
            self.avancement.set_tooltip_text(f"Préparation du fichier : {taille(fait)} sur {taille(total)}")
        elif self.exports:
            self.avancement.pulse()
            self.avancement.set_tooltip_text("Export en cours")
        return GLib.SOURCE_CONTINUE

    def _activite(self, actif):
        if not hasattr(self, "roue"):
            return
        if actif:
            self.compteur.oublier()  # toute la mémoire pour ce que l'utilisateur demande
            # Ne rien montrer pour un calcul instantané.
            GLib.timeout_add(400, self._montrer_activite)
        else:
            self.roue.set_visible(False)
            self.stop.set_visible(False)
            GLib.idle_add(lambda: self._ecrire_pied())

    def _montrer_activite(self):
        actif = self.client.en_cours is not None
        self.roue.set_visible(actif)
        self.stop.set_visible(actif)
        return GLib.SOURCE_REMOVE

    def _dire_banniere(self, texte, bouton=None, action=None):
        self.banniere.set_title(texte)
        self.banniere.set_button_label(bouton)
        self._action_banniere = action or (lambda: self.banniere.set_revealed(False))
        self.banniere.set_revealed(True)

    # -- préférences et fermeture ---------------------------------------------

    def preferences(self):
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Copies de travail", description="Chaque CSV ou Excel est copié une fois dans un format rapide. Prévoyez jusqu'à la moitié de la taille du CSV.")
        dossier = Adw.ActionRow(title="Dossier", subtitle=GLib.markup_escape_text(config.lire("cache") or (os.path.join(GLib.get_user_cache_dir(), "banquise") if WINDOWS else "~/.cache/banquise")))
        changer = Gtk.Button(label="Changer", valign=Gtk.Align.CENTER)
        dossier.add_suffix(changer)
        g.add(dossier)
        maximum = Adw.SpinRow.new_with_range(1, 10_000, 10)
        maximum.set_title("Espace maximal, en Go")
        maximum.set_value(config.lire("cache_max_go"))
        maximum.connect("notify::value", lambda w, _p: config.ecrire("cache_max_go", int(w.get_value())))
        g.add(maximum)
        occupe = Adw.ActionRow(title="Espace occupé", subtitle="…")
        vider = Gtk.Button(label="Vider", valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
        occupe.add_suffix(vider)
        g.add(occupe)
        page.add(g)
        g2 = Adw.PreferencesGroup(title="Export")
        fr = Adw.SwitchRow(title="CSV à la française", subtitle="Point-virgule et virgule décimale, pour Excel en français", active=config.lire("csv_francais"))
        fr.connect("notify::active", lambda w, _p: config.ecrire("csv_francais", w.get_active()))
        g2.add(fr)
        page.add(g2)
        d = FenetreOutil("Préférences", 720, 560, "preferences")
        vue = Adw.ToolbarView(content=page)
        vue.add_top_bar(Adw.HeaderBar())
        d.set_content(vue)

        def montrer(r):
            occupe.set_subtitle(r["echec"]["message"] if "echec" in r else taille(r["taille"]))

        self.client.demander({"op": "cache"}, montrer)

        def vide(r):
            montrer(r)
            self.actualiser()

        vider.connect("clicked", lambda *_: self.client.demander({"op": "cache", "maximum": 0}, vide))

        def choisi(f, res):
            try:
                chemin = f.select_folder_finish(res).get_path()
            except GLib.Error:
                return
            config.ecrire("cache", os.path.join(chemin, "banquise-cache"))
            dossier.set_subtitle(GLib.markup_escape_text(config.lire("cache")))
            self.refusees.clear()
            self.banniere.set_revealed(False)
            self.client.annuler()  # le prochain processus utilisera ce dossier
            self.compteur.fermer()
            self.actualiser()

        changer.connect("clicked", lambda *_: Gtk.FileDialog(title="Dossier des copies de travail").select_folder(self, None, choisi))
        d.ouvrir_sur(self)

    def _fermer(self, *_):
        def quitter():
            self.client.fermer()
            self.compteur.fermer()
            self.travaux.fermer()
            self.modules.fermer()
            for t in (*self.conversions.values(), *self.exports):
                t.client.fermer()
            self.tampon.set_modified(False)
            self.destroy()

        if self._reste_a_enregistrer():
            self._proteger(quitter)
            return True
        quitter()
        return True


class VueDonnees(Gtk.Box):
    """Le traitement de données, vu par le bouton qui change de type de travail."""

    def __init__(self, fenetre):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.fenetre = fenetre

    def etat(self) -> str:
        n = len(self.fenetre.tables)
        return f"{pluriel(n, 'table')} ouverte{'s' if n > 1 else ''}" if n else ""
