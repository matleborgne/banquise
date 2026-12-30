"""Fenêtre principale : table, étapes et script montrent le même travail."""

from __future__ import annotations

import os
import shutil

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, GtkSource

from . import config, importer, script
from .affichage import duree, nombre, taille
from .client import Client, Tache
from .dialogue_import import DialogueImport
from .formulaires import Formulaire, RemplirVides
from .formule import FormuleErreur, chaine, crochets, valeur
from .operations import OPERATIONS, SaisieErreur
from .tableau import Tableau

BARRE = [
    ("Filtrer", "funnel-symbolic", ["filtrer"]),
    ("Trier", "view-sort-ascending-symbolic", ["trier"]),
    ("Regrouper", "view-grid-symbolic", ["regrouper"]),
    ("Joindre", "insert-link-symbolic", ["joindre"]),
    ("Colonnes", "view-column-symbolic", ["colonne", "garder", "supprimer", "renommer", "convertir"]),
    ("Nettoyer", "edit-clear-all-symbolic", ["dedoublonner", "retirer_vides", "remplir", "limiter"]),
    ("Restructurer", "object-rotate-right-symbolic", ["vers_large", "vers_long", "empiler"]),
]
RACCOURCIS_OPS = {**OPERATIONS, "remplir": RemplirVides()}


class Fenetre(Adw.ApplicationWindow):
    def __init__(self, **kw):
        super().__init__(title="Banquise", default_width=1280, default_height=820, **kw)
        self.client = Client(self._activite, self._mots)
        self.tables: dict[str, list] = {}
        self.table: str | None = None
        self.etapes: list[script.Etape] = []
        self.etape_vue: int | None = None  # indice de l'étape dont on regarde le résultat
        self.limite = 100
        self.conversions: dict[str, Tache] = {}
        self.refusees: dict[str, str] = {}
        self.attente = 0
        self.suspendu = False  # script reçu d'ailleurs, pas encore accepté
        self.fichier: str | None = None
        self.erreur: dict | None = None
        self.exports: list[Tache] = []
        self._actions()
        self._construire()
        self.connect("close-request", self._fermer)
        depot = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        depot.connect("drop", lambda _d, v, _x, _y: [self.ouvrir(f.get_path()) for f in v.get_files()] and True)
        self.add_controller(depot)
        GLib.timeout_add(500, self._progression)

    # -- construction -------------------------------------------------------

    def _actions(self):
        def action(nom, f, parametre=None):
            a = Gio.SimpleAction.new(nom, GLib.VariantType.new(parametre) if parametre else None)
            a.connect("activate", lambda _a, p: f(p.unpack()) if p else f())
            self.add_action(a)

        action("ouvrir", self.choisir_fichier)
        action("enregistrer", self.enregistrer)
        action("exporter", self.exporter)
        action("annuler", lambda: self.tampon.undo())
        action("retablir", lambda: self.tampon.redo())
        action("executer", self.actualiser)
        action("operation", self.operation, "s")
        action("entete", self._entete, "(ss)")
        action("preferences", self.preferences)
        action("compter", self.compter)
        action("nouveau", self.nouveau)

    def _construire(self):
        entete = Adw.HeaderBar()
        self.titre = Adw.WindowTitle(title="Banquise")
        entete.set_title_widget(self.titre)
        entete.pack_start(Gtk.Button(label="Ouvrir", action_name="win.ouvrir", tooltip_text="Ouvrir un CSV, un Excel, un Parquet ou un script (Ctrl+O)"))
        entete.pack_start(Gtk.Button(icon_name="edit-undo-symbolic", action_name="win.annuler", tooltip_text="Annuler (Ctrl+Z)"))
        entete.pack_start(Gtk.Button(icon_name="edit-redo-symbolic", action_name="win.retablir", tooltip_text="Rétablir (Ctrl+Maj+Z)"))
        menu = Gio.Menu()
        menu.append("Nouveau", "win.nouveau")
        menu.append("Enregistrer le script…", "win.enregistrer")
        menu.append("Exécuter à nouveau", "win.executer")
        menu.append("Préférences", "win.preferences")
        menu.append("À propos de Banquise", "app.apropos")
        entete.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu principal", primary=True))
        self.voir_script = Gtk.ToggleButton(icon_name="utilities-terminal-symbolic", active=True, tooltip_text="Afficher le script")
        self.voir_etapes = Gtk.ToggleButton(icon_name="view-list-symbolic", active=True, tooltip_text="Afficher les étapes")
        entete.pack_end(self.voir_script)
        entete.pack_end(self.voir_etapes)
        entete.pack_end(Gtk.Button(label="Exporter", action_name="win.exporter", tooltip_text="Enregistrer la table entière dans un fichier (Ctrl+E)"))

        self.barre = Gtk.Box(spacing=3, margin_start=6, margin_end=6, margin_bottom=6)
        for titre, icone, ops in BARRE:
            contenu = Adw.ButtonContent(icon_name=icone, label=titre)
            if len(ops) == 1:
                b = Gtk.Button(child=contenu, action_name="win.operation", action_target=GLib.Variant("s", ops[0]))
            else:
                m = Gio.Menu()
                for o in ops:
                    m.append(RACCOURCIS_OPS[o].titre, f"win.operation::{o}")
                b = Gtk.MenuButton(child=contenu, menu_model=m)
            b.add_css_class("flat")
            self.barre.append(b)

        self.banniere = Adw.Banner(use_markup=False)
        self.banniere.connect("button-clicked", lambda *_: self._action_banniere())
        self._action_banniere = lambda: None

        # Table
        self.onglets = Adw.ToggleGroup(css_classes=["flat"], halign=Gtk.Align.START)
        self.onglets.connect("notify::active-name", self._onglet)
        defil = Gtk.ScrolledWindow(child=self.onglets, vscrollbar_policy=Gtk.PolicyType.NEVER, margin_start=6, margin_top=4, margin_bottom=4)
        self.formule = Gtk.Entry(
            placeholder_text="Nouvelle colonne : nom = formule, par exemple  ttc = [montant] * 1,2", css_classes=["monospace"], hexpand=True,
            margin_start=6, margin_end=6, margin_bottom=6,
        )
        self.formule.connect("activate", self._formule_rapide)
        self.formule.connect("changed", lambda *_: self.formule.remove_css_class("error"))
        self.tableau = Tableau(self._double_clic, self._menu_colonne)
        plus = Gtk.Button(
            icon_name="list-add-symbolic", action_name="win.operation", action_target=GLib.Variant("s", "colonne"),
            tooltip_text="Ajouter une colonne", valign=Gtk.Align.START, css_classes=["flat", "bouton-plus"],
        )
        grille = Gtk.Box()
        grille.append(self.tableau)
        grille.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        grille.append(plus)
        self.pied = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, css_classes=["dim-label", "caption"])
        self.retour = Gtk.Button(label="Revenir au résultat final", css_classes=["flat"], visible=False)
        self.retour.connect("clicked", lambda *_: self.voir_etape(None))
        self.stop = Gtk.Button(label="Arrêter", css_classes=["flat"], visible=False)
        self.stop.connect("clicked", lambda *_: self.client.annuler())
        self.roue = Adw.Spinner(visible=False)
        self.plus_de_lignes = Gtk.Button(label="Plus de lignes", css_classes=["flat"], tooltip_text="Afficher dix fois plus de lignes")
        self.plus_de_lignes.connect("clicked", self._plus_de_lignes)
        bas = Gtk.Box(spacing=6, margin_start=9, margin_end=6, margin_top=2, margin_bottom=2)
        for w in (self.roue, self.pied, self.stop, self.retour, self.plus_de_lignes,
                  Gtk.Button(label="Compter les lignes", action_name="win.compter", css_classes=["flat"])):
            bas.append(w)
        zone = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in (defil, self.formule, Gtk.Separator(), grille, Gtk.Separator(), bas):
            zone.append(w)

        # Étapes
        self.liste = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.SINGLE)
        self.liste.connect("row-activated", lambda _l, r: self.voir_etape(r.indice))
        self.liste.set_placeholder(Gtk.Label(label="Aucune étape", css_classes=["dim-label"], margin_top=18))
        self.panneau = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=290)
        self.panneau.append(Gtk.Label(label="Étapes", xalign=0, css_classes=["heading"], margin_start=12, margin_top=10, margin_bottom=6))
        self.panneau.append(Gtk.ScrolledWindow(child=self.liste, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        haut = Gtk.Paned(start_child=zone, end_child=self.panneau, resize_end_child=False, shrink_end_child=False, shrink_start_child=False)

        # Script
        self.tampon = GtkSource.Buffer(language=GtkSource.LanguageManager.get_default().get_language("python3"))
        self.tampon.connect("changed", self._script_modifie)
        self.vue = GtkSource.View(
            buffer=self.tampon, monospace=True, show_line_numbers=True, highlight_current_line=True, auto_indent=True,
            tab_width=4, insert_spaces_instead_of_tabs=True, top_margin=6, bottom_margin=6, left_margin=6,
        )
        self.mots = GtkSource.CompletionWords(title="Polars")
        self.mots.register(self.tampon)
        self.vue.get_completion().add_provider(self.mots)
        self.marque = self.tampon.create_tag("erreur", underline=4)  # Pango.Underline.ERROR
        self.message = Gtk.Label(xalign=0, wrap=True, selectable=True, hexpand=True, css_classes=["error"])
        self.corriger = Gtk.Button(visible=False)
        self.corriger.connect("clicked", lambda *_: self._correction())
        self._correction = lambda: None
        self.zone_message = Gtk.Box(spacing=6, visible=False, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.zone_message.append(self.message)
        self.zone_message.append(self.corriger)
        self.sortie = Gtk.Label(xalign=0, yalign=0, selectable=True, css_classes=["monospace"], margin_start=12, margin_top=6, margin_end=12, margin_bottom=6)
        self.zone_sortie = Gtk.ScrolledWindow(child=self.sortie, visible=False, propagate_natural_height=True, max_content_height=140)
        bloc = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bloc.append(Gtk.Separator())
        bloc.append(Gtk.ScrolledWindow(child=self.vue, vexpand=True, min_content_height=90))
        bloc.append(self.zone_message)
        bloc.append(self.zone_sortie)
        self.paned = Gtk.Paned(
            orientation=Gtk.Orientation.VERTICAL, start_child=haut, end_child=bloc, position=520, shrink_end_child=False, shrink_start_child=False
        )
        self.voir_script.bind_property("active", bloc, "visible")
        self.voir_etapes.bind_property("active", self.panneau, "visible")

        accueil = Adw.StatusPage(
            icon_name="io.github.banquise.Banquise", title="Ouvre une table de données",
            description="CSV, Excel ou Parquet, même plus gros que la mémoire.\nTu peux aussi déposer un fichier ici.",
        )
        b = Gtk.Button(label="Ouvrir un fichier", action_name="win.ouvrir", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        ou = Gtk.Button(label="Écrire un script", halign=Gtk.Align.CENTER, css_classes=["pill"])
        ou.connect("clicked", lambda *_: (self._ecrire_script(script.ENTETE), self.pile.set_visible_child_name("travail"), self.vue.grab_focus()))
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        boite.append(b)
        boite.append(ou)
        accueil.set_child(boite)
        self.pile = Gtk.Stack()
        self.pile.add_named(accueil, "accueil")
        self.pile.add_named(self.paned, "travail")

        self.avancement = Gtk.ProgressBar(css_classes=["osd"], visible=False)
        self.toasts = Adw.ToastOverlay(child=self.pile)
        vue = Adw.ToolbarView(content=self.toasts)
        vue.add_top_bar(entete)
        vue.add_top_bar(self.barre)
        vue.add_top_bar(self.banniere)
        vue.add_top_bar(self.avancement)
        self.set_content(vue)
        style = Adw.StyleManager.get_default()
        style.connect("notify::dark", self._theme)
        self._theme(style)
        self.barre.set_sensitive(False)

    def _theme(self, style, *_):
        nom = "Adwaita-dark" if style.get_dark() else "Adwaita"
        self.tampon.set_style_scheme(GtkSource.StyleSchemeManager.get_default().get_scheme(nom))

    def _mots(self, mots):
        reserve = GtkSource.Buffer()
        reserve.set_text(" ".join(mots))
        self.mots.register(reserve)
        self._reserve = reserve

    def dire(self, texte):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(texte)))

    # -- script -------------------------------------------------------------

    @property
    def code(self) -> str:
        return self.tampon.get_text(*self.tampon.get_bounds(), True)

    def _ecrire_script(self, nouveau: str):
        """Change seulement la partie différente : le curseur et l'annulation restent utiles."""
        ancien = self.code
        if nouveau == ancien:
            return
        d = 0
        while d < min(len(ancien), len(nouveau)) and ancien[d] == nouveau[d]:
            d += 1
        f = 0
        while f < min(len(ancien), len(nouveau)) - d and ancien[-1 - f] == nouveau[-1 - f]:
            f += 1
        self.tampon.begin_user_action()
        self.tampon.delete(self.tampon.get_iter_at_offset(d), self.tampon.get_iter_at_offset(len(ancien) - f))
        self.tampon.insert(self.tampon.get_iter_at_offset(d), nouveau[d : len(nouveau) - f])
        self.tampon.end_user_action()
        if not self.suspendu:
            self.actualiser()

    def _script_modifie(self, *_):
        if self.suspendu:
            return
        if self.attente:
            GLib.source_remove(self.attente)
        self.attente = GLib.timeout_add(600, self.actualiser)

    def actualiser(self):
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        if self.suspendu:
            return GLib.SOURCE_REMOVE
        code = self.code
        if code.strip():
            self.pile.set_visible_child_name("travail")
        try:
            self.etapes = script.etapes(code)
        except script.ScriptErreur as e:
            self._montrer_erreur({"message": str(e), "ligne": e.ligne})
            return GLib.SOURCE_REMOVE
        if self.etape_vue is not None and self.etape_vue >= len(self.etapes):
            self.etape_vue = None
        self._remplir_etapes()
        # Les étapes sont vérifiées sur le script entier, puis l'aperçu demandé.
        self._demander_apercu()
        return GLib.SOURCE_REMOVE

    def _demander_apercu(self):
        if self.suspendu:
            return
        complet = self.etape_vue is None
        q = {"op": "executer", "code": self.code, "table": self.table, "limite": self.limite if complet else 0}
        self.client.demander(q, self._execute, "script")
        if not complet:
            e = self.etapes[self.etape_vue]
            q = q | {"jusqua": e.fin, "table": e.cible or self.table, "limite": self.limite}
            self.client.demander(q, self._vue_etape, "etape")

    def _execute(self, r):
        if "echec" in r:
            self._montrer_erreur(r["echec"])
            return
        self.tables = {t["nom"]: t["colonnes"] for t in r["tables"]}
        self._montrer_erreur(r["erreur"])
        self.sortie.set_label(r["sortie"].rstrip())
        self.zone_sortie.set_visible(bool(r["sortie"].strip()))
        if self.table not in self.tables:
            self.table = r["apercu"]["table"] if r["apercu"] else next(reversed(self.tables), None)
        self._remplir_onglets()
        self.barre.set_sensitive(bool(self.tables))
        if r["apercu"]:
            self._montrer_apercu(r)
        elif not self.tables:
            self.tableau.montrer([], [])
            self.pied.set_label("")
        self._convertir(r["sources"])

    def _vue_etape(self, r):
        if "echec" in r or not r["apercu"]:
            self.pied.set_label("Rien à montrer à cette étape")
            return
        self._montrer_apercu(r)

    def _montrer_apercu(self, r):
        a = r["apercu"]
        self.tableau.montrer(a["colonnes"], a["lignes"])
        n = len(a["lignes"])
        toutes = n < self.limite
        texte = f"{nombre(n)} ligne{'s' if n > 1 else ''}, table complète" if toutes else f"{nombre(n)} premières lignes"
        texte += f"  ·  {len(a['colonnes'])} colonnes  ·  {duree(r['duree'])}"
        if any(not s["pret"] and s["encodage"] != "utf-8" for s in r["sources"]):
            texte = f"Début du fichier seulement, préparation en cours  ·  {len(a['colonnes'])} colonnes"
        if self.etape_vue is not None:
            texte = f"Après l'étape {self._numero(self.etape_vue)}  ·  {texte}"
        self.pied.set_label(texte)
        self.plus_de_lignes.set_visible(not toutes and self.limite < 10_000)

    def _montrer_erreur(self, e):
        self.erreur = e
        self.tampon.remove_tag(self.marque, *self.tampon.get_bounds())
        self.zone_message.set_visible(bool(e))
        self.corriger.set_visible(False)
        if not e:
            return
        ligne = e.get("ligne")
        self.message.set_label((f"Ligne {ligne} : " if ligne else "") + e["message"])
        self.message.set_tooltip_text(e.get("brut"))
        if ligne:
            _, debut = self.tampon.get_iter_at_line(max(ligne - 1, 0))
            fin = debut.copy()
            fin.forward_to_line_end()
            self.tampon.apply_tag(self.marque, debut, fin)
        if e.get("lecture"):
            self._proposer_texte(e["colonne"])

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
        return sum(e.genre != "preparation" for e in self.etapes[: indice + 1])

    def _remplir_etapes(self):
        self.liste.remove_all()
        for i, e in enumerate(self.etapes):
            if e.genre == "preparation":
                continue
            ligne = Gtk.ListBoxRow(tooltip_text="Voir la table après cette étape")
            ligne.indice = i
            boite = Gtk.Box(spacing=6, margin_top=4, margin_bottom=4)
            coche = Gtk.CheckButton(active=e.active, valign=Gtk.Align.CENTER, tooltip_text="Activer ou désactiver")
            coche.connect("toggled", lambda _c, e=e: self._ecrire_script(script.basculer(self.code, e)))
            boite.append(coche)
            textes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
            cible = f" → {e.cible}" if e.cible and e.cible != e.table and e.genre == "operation" else ""
            textes.append(Gtk.Label(label=f"{self._numero(i)}. {e.titre}{cible}", xalign=0, ellipsize=3))
            if e.detail:
                textes.append(Gtk.Label(label=e.detail, xalign=0, ellipsize=3, css_classes=["dim-label", "caption"]))
            boite.append(textes)
            if e.genre == "operation" or (e.genre == "source" and importer.lire(self._texte_etape(e))):
                modifier = Gtk.Button(icon_name="document-edit-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER, tooltip_text="Modifier", sensitive=e.active)
                modifier.connect("clicked", lambda _b, i=i: self.modifier(i))
                boite.append(modifier)
            retirer = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER, tooltip_text="Supprimer cette étape")
            retirer.connect("clicked", lambda _b, e=e: self._ecrire_script(script.supprimer(self.code, e)))
            boite.append(retirer)
            ligne.set_child(boite)
            self.liste.append(ligne)
            if i == self.etape_vue:
                self.liste.select_row(ligne)

    def voir_etape(self, indice):
        if indice is not None and (not self.etapes[indice].active or indice == len(self.etapes) - 1):
            indice = None
        self.etape_vue = indice
        self.retour.set_visible(indice is not None)
        if indice is None:
            self.liste.unselect_all()
        elif self.etapes[indice].cible in self.tables:
            self.table = self.etapes[indice].cible
            self._remplir_onglets()
        self._demander_apercu()

    def _ajouter(self, code, table=None):
        self.etape_vue = None
        self.retour.set_visible(False)
        if table:
            self.table = table
        self._ecrire_script(script.ajouter(self.code, code))
        self.tampon.place_cursor(self.tampon.get_end_iter())
        GLib.idle_add(lambda: self.vue.scroll_to_mark(self.tampon.get_insert(), 0, True, 0, 1) and False)

    def modifier(self, indice):
        """Rouvre le formulaire d'une étape, avec les colonnes qui existent avant elle."""
        e = self.etapes[indice]
        if e.genre == "source":
            nom, lecture = importer.lire(self._texte_etape(e))
            if not os.path.exists(lecture.chemin):
                self.dire(f"Fichier introuvable : {lecture.chemin}")
                return
            DialogueImport(lecture.chemin, [], lambda ligne, _n: self._ecrire_script(script.remplacer(self.code, e, ligne)), lecture, nom).present(self)
            return

        def pret(r):
            if "echec" in r:
                self.dire(r["echec"]["message"])
                return
            tables = {t["nom"]: t["colonnes"] for t in r["tables"]}
            if e.table not in tables:
                self.dire("La table de départ de cette étape n'est pas disponible")
                return
            self._formulaire(OPERATIONS[e.operation], e.table, tables, e.params, e)

        self.client.demander({"op": "executer", "code": self.code, "jusqua": e.debut - 1, "limite": 0}, pret)

    # -- opérations ---------------------------------------------------------

    def operation(self, ident, params=None):
        if not self.table:
            return
        op = RACCOURCIS_OPS[ident]
        if ident in ("joindre", "empiler") and len(self.tables) < 2:
            self.dire("Ouvre d'abord une deuxième table")
            return
        if self.etape_vue is not None:
            self.voir_etape(None)
        self._formulaire(op, self.table, self.tables, params)

    def _formulaire(self, op, table, tables, params, etape=None):
        def proposer(code):
            return script.remplacer(self.code, etape, code) if etape else script.ajouter(self.code, code)

        def fin(code):
            # Dernière ligne de l'étape proposée, dans le script complet.
            return etape.debut + code.count("\n") if etape else proposer(code).count("\n")

        def verifier(code, cible, limite, rappel):
            q = {"op": "executer", "code": proposer(code), "jusqua": fin(code), "table": cible, "limite": limite, "strict": True}
            self.client.demander(q, rappel, "verification")

        def valeurs(colonne, rappel):
            q = {"op": "valeurs", "code": self.code, "table": table, "colonne": colonne}
            if etape:
                q["jusqua"] = etape.debut - 1
            self.client.demander(q, rappel, "valeurs")

        def valider(code, cible):
            if etape:
                self._ecrire_script(script.remplacer(self.code, etape, code))
            else:
                self._ajouter(code, cible)

        Formulaire(op, table, tables, params, etape.cible if etape else None, verifier, valeurs, valider).present(self)

    def _double_clic(self, colonne, dtype, v):
        """Garder seulement les lignes qui ont cette valeur."""
        try:
            if v is None:
                f = f"ESTVIDE({crochets(colonne)})"
            elif isinstance(v, str) and (len(v) > 2000 or not dtype.startswith(("String", "Date", "Categorical", "Enum"))) or v != v:
                self.dire("Le filtre par double clic n'existe pas pour ce type de valeur")
                return
            else:
                f = f"{crochets(colonne)} = {valeur(v, dtype)}"
            table = self.table
            code = OPERATIONS["filtrer"].ecrire(table, {"formule": f})
        except FormuleErreur as e:
            self.dire(str(e))
            return
        self._ajouter(code, table)
        t = Adw.Toast(title=GLib.markup_escape_text(f"Filtre : {f}"), button_label="Annuler", action_name="win.annuler")
        self.toasts.add_toast(t)

    def _formule_rapide(self, entree):
        nom, egal, f = entree.get_text().partition("=")
        if not self.table:
            return
        try:
            if not egal or not nom.strip():
                raise SaisieErreur("Écris un nom, puis « = », puis la formule")
            code = OPERATIONS["colonne"].ecrire(self.table, {"nom": nom.strip().strip("[]"), "type": "auto", "formule": f})
        except (FormuleErreur, SaisieErreur) as e:
            entree.add_css_class("error")
            self.dire(str(e))
            return
        entree.set_text("")
        self._ajouter(code, self.table)

    def _menu_colonne(self, nom):
        menu = Gio.Menu()
        for section in (
            [("asc", "Trier par ordre croissant"), ("desc", "Trier par ordre décroissant")],
            [("filtrer", "Filtrer…"), ("renommer", "Renommer…"), ("convertir", "Changer le type…"), ("remplir", "Remplir les vides…")],
            [("stats", "Statistiques")],
            [("supprimer", "Supprimer la colonne")],
        ):
            s = Gio.Menu()
            for cle, titre in section:
                item = Gio.MenuItem.new(titre, None)
                item.set_action_and_target_value("win.entete", GLib.Variant("(ss)", (cle, nom)))
                s.append_item(item)
            menu.append_section(None, s)
        return menu

    def _entete(self, p):
        action, c = p
        t = self.table
        if action in ("asc", "desc"):
            self._ajouter(OPERATIONS["trier"].ecrire(t, {"cles": [{"colonne": c, "sens": action}]}), t)
        elif action == "supprimer":
            self._ajouter(OPERATIONS["supprimer"].ecrire(t, {"colonnes": [c]}), t)
        elif action == "filtrer":
            self.operation("filtrer", {"formule": f"[{c}] "})
        elif action == "renommer":
            self.operation("renommer", {"noms": [{"colonne": c, "nouveau": c}]})
        elif action == "convertir":
            self.operation("convertir", {"types": [{"colonne": c}]})
        elif action == "remplir":
            self.operation("remplir", {"colonne": c})
        elif action == "stats":
            self.statistiques(c)

    def _requete_table(self, **q):
        q |= {"code": self.code, "table": self.table}
        if self.etape_vue is not None:
            q["jusqua"] = self.etapes[self.etape_vue].fin
        return q

    def statistiques(self, colonne):
        from .affichage import cellule

        def pret(r):
            if "echec" in r:
                self.dire(r["echec"]["message"])
                return
            page = Adw.PreferencesPage()
            for titre, lignes in (("Mesures", r["mesures"]), ("Valeurs les plus fréquentes", r["frequentes"])):
                if not lignes:
                    continue
                g = Adw.PreferencesGroup(title=titre)
                for a, b in lignes:
                    genre = "Date" if isinstance(b, str) and len(b) == 10 else ""
                    ligne = Adw.ActionRow(title=GLib.markup_escape_text(cellule(a, "")))
                    ligne.add_suffix(Gtk.Label(label=nombre(b) if isinstance(b, int) else cellule(b, genre), selectable=True, css_classes=["numeric"]))
                    g.add(ligne)
                page.add(g)
            vue = Adw.ToolbarView(content=page)
            vue.add_top_bar(Adw.HeaderBar())
            Adw.Dialog(title=colonne, content_width=460, content_height=620, child=vue).present(self)

        self.client.demander(self._requete_table(op="statistiques", colonne=colonne), pret, "mesure")

    def compter(self):
        if not self.table:
            return

        def pret(r):
            self.dire(r["echec"]["message"] if "echec" in r else f"{self.table} : {nombre(r['lignes'])} lignes")

        self.client.demander(self._requete_table(op="compter"), pret, "mesure")

    def _plus_de_lignes(self, *_):
        self.limite = min(self.limite * 10, 10_000)
        self._demander_apercu()

    # -- onglets ------------------------------------------------------------

    def _remplir_onglets(self):
        self._onglets_en_cours = True
        noms = [self.onglets.get_toggle(i).get_name() for i in range(self.onglets.get_n_toggles())]
        if noms != list(self.tables):
            self.onglets.remove_all()
            for nom in self.tables:
                self.onglets.add(Adw.Toggle(name=nom, label=nom))
        if self.table in self.tables:
            self.onglets.set_active_name(self.table)
        self._onglets_en_cours = False

    def _onglet(self, *_):
        nom = self.onglets.get_active_name()
        if getattr(self, "_onglets_en_cours", False) or not nom or nom == self.table:
            return
        self.table, self.etape_vue, self.limite = nom, None, 100
        self.retour.set_visible(False)
        self.liste.unselect_all()
        self._demander_apercu()

    # -- fichiers -----------------------------------------------------------

    def choisir_fichier(self):
        filtre = Gtk.FileFilter(name="Données et scripts")
        for s in ("csv", "tsv", "txt", "xlsx", "xls", "xlsb", "ods", "parquet", "py"):
            filtre.add_suffix(s)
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

    def ouvrir(self, chemin: str | None):
        if not chemin or not os.path.isfile(chemin):
            self.dire("Ce fichier n'est pas accessible")
            return
        genre = os.path.splitext(chemin)[1].lower()
        if self.suspendu and genre != ".py":
            self.dire("Accepte ou ferme d'abord le script ouvert")
            return
        if genre == ".py":
            self._ouvrir_script(chemin)
        elif genre == ".parquet":
            from .operations import identifiant

            nom = script.nom_libre(identifiant(os.path.splitext(os.path.basename(chemin))[0]), self.tables)
            self._ajouter(f"{nom} = pl.scan_parquet({chaine(chemin)})", nom)
        elif genre in (".xlsx", ".xls", ".xlsb", ".ods"):
            def feuilles(r):
                if "echec" in r:
                    self.dire(r["echec"]["message"])
                else:
                    DialogueImport(chemin, self.tables, self._ajouter, feuilles=r["feuilles"]).present(self)

            self.client.demander({"op": "feuilles", "chemin": chemin}, feuilles)
        else:
            DialogueImport(chemin, self.tables, self._ajouter).present(self)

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
            self.tables, self.table, self.etape_vue = {}, None, None
            self._montrer_erreur(None)
            self.zone_sortie.set_visible(False)
            self.retour.set_visible(False)
            self.pied.set_label("")
            try:
                self.etapes = script.etapes(texte)  # simple lecture, sans exécuter
            except script.ScriptErreur:
                self.etapes = []
            self._remplir_etapes()
            self._remplir_onglets()
            self.tableau.montrer([], [])
            self.tampon.begin_irreversible_action()
            self.tampon.set_text(texte)
            self.tampon.end_irreversible_action()
            self.tampon.set_modified(False)
            self.fichier = chemin
            self.titre.set_subtitle(os.path.basename(chemin))
            self.pile.set_visible_child_name("travail")
            self._dire_banniere("Un script peut agir sur tous tes fichiers. Lis-le avant de l'exécuter.", "Exécuter", self._accepter)

        self._proteger(faire)

    def _accepter(self):
        self.suspendu = False
        self.panneau.set_sensitive(True)
        self.banniere.set_revealed(False)
        self.actualiser()

    def nouveau(self):
        def faire():
            self.client.annuler()
            self.suspendu, self.fichier, self.table, self.etape_vue = False, None, None, None
            self.banniere.set_revealed(False)
            self.panneau.set_sensitive(True)
            self.titre.set_subtitle("")
            self.tampon.set_text("")
            self.tampon.set_modified(False)
            self.actualiser()
            self.pile.set_visible_child_name("accueil")

        self._proteger(faire)

    def enregistrer(self, ensuite=None):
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
            self.dire("Script enregistré")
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

        Gtk.FileDialog(title="Enregistrer le script", initial_name=f"{self.table or 'script'}.py").save(self, None, choisi)

    def _proteger(self, faire):
        """Propose d'enregistrer un script modifié avant de le perdre."""
        if not self.tampon.get_modified() or not self.code.strip():
            faire()
            return
        d = Adw.AlertDialog(heading="Enregistrer le script ?", body="Le travail non enregistré sera perdu.")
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

    def exporter(self):
        if not self.table:
            return
        table, requete = self.table, self._requete_table(op="exporter", francais=config.lire("csv_francais"))
        filtres = Gio.ListStore(item_type=Gtk.FileFilter)
        for nom, s in (("CSV", "csv"), ("Excel", "xlsx"), ("Parquet", "parquet")):
            f = Gtk.FileFilter(name=nom)
            f.add_suffix(s)
            filtres.append(f)

        def choisi(d, res):
            try:
                chemin = d.save_finish(res).get_path()
            except GLib.Error:
                return
            if not os.path.splitext(chemin)[1]:
                chemin += ".csv"
            self.exporter_vers(chemin, requete)

        Gtk.FileDialog(title=f"Exporter {table} (.csv, .xlsx ou .parquet)", initial_name=f"{table}.csv", filters=filtres).save(self, None, choisi)

    def exporter_vers(self, chemin, requete):
        lus = [s for s in (script.chemin_source(n) for n in script.analyser_python(self.code).body) if s]
        if any(os.path.exists(s) and os.path.exists(chemin) and os.path.samefile(s, chemin) for s in lus):
            self.dire("Ce fichier est une source du script : choisis un autre nom")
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
            # Ne rien montrer pour un calcul instantané.
            GLib.timeout_add(400, self._montrer_activite)
        else:
            self.roue.set_visible(False)
            self.stop.set_visible(False)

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
        g = Adw.PreferencesGroup(title="Copies de travail", description="Chaque CSV ou Excel est copié une fois dans un format rapide. Prévois jusqu'à la moitié de la taille du CSV.")
        dossier = Adw.ActionRow(title="Dossier", subtitle=GLib.markup_escape_text(config.lire("cache") or "~/.cache/banquise"))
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
        d = Adw.PreferencesDialog()
        d.add(page)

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
            self.actualiser()

        changer.connect("clicked", lambda *_: Gtk.FileDialog(title="Dossier des copies de travail").select_folder(self, None, choisi))
        d.present(self)

    def _fermer(self, *_):
        def quitter():
            self.client.fermer()
            for t in (*self.conversions.values(), *self.exports):
                t.client.fermer()
            self.tampon.set_modified(False)
            self.destroy()

        if self.tampon.get_modified() and self.code.strip():
            self._proteger(quitter)
            return True
        quitter()
        return True
