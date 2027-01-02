"""Assembler des fichiers : choisir un dossier, confirmer ce qui a été deviné, obtenir une table Parquet.

`VueAssemblage` est un type de travail de la fenêtre (voir travaux.py). Quitter cette vue n'arrête rien.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import config, zoom
from .affichage import cellule, nombre, taille
from .choix import elargir
from .client import Client
from .plateforme import chemin_simple
from .rapprocher import IGNORE, Plan
from .tableau import Tableau

TYPES = [("String", "Texte"), ("Date", "Date"), ("Datetime", "Date et heure"), ("Int64", "Entier"), ("Float64", "Décimal")]
LISTE_MAX = 300  # lignes montrées dans une liste
ECARTES = "écartés"
SENS = [("", "Deviné dans chaque fichier"), ("jma", "Jour en premier : 31/12/2024"), ("mja", "Mois en premier : 12/31/2024")]


def _lancer() -> Gio.Subprocess:
    lanceur = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE)
    lanceur.setenv("PYTHONPATH", os.pathsep.join(p for p in sys.path if p), True)
    if cache := config.lire("cache"):
        lanceur.setenv("BANQUISE_CACHE", cache, True)
    return lanceur.spawnv([sys.executable, "-P", "-m", "banquise.assemblage"])


class ClientAssemblage(Client):
    """Le même dialogue que le moteur, avec le processus d'assemblage. `sur_mots` reçoit l'avancement."""

    def _avancer(self):
        if self.processus is None and self.file and not self.en_cours:
            self.processus = _lancer()
            self._lire(self.processus, Gio.DataInputStream.new(self.processus.get_stdout_pipe()))
        super()._avancer()


def pluriel(n: int, mot: str) -> str:
    return f"{nombre(n)} {mot}{'' if n < 2 or mot.endswith('s') else 'x' if mot.endswith('eau') else 's'}"


def _etiquette(texte, *classes, **plus):
    return Gtk.Label(label=texte, xalign=0, wrap=True, css_classes=list(classes), **plus)


def _vider(boite):
    while x := boite.get_first_child():
        boite.remove(x)


def _ligne(titre, detail="", **plus) -> Adw.ActionRow:
    return Adw.ActionRow(title=GLib.markup_escape_text(titre), subtitle=GLib.markup_escape_text(detail), **plus)


def _liste() -> Gtk.ListBox:
    return Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"], valign=Gtk.Align.START)


def _defilant(enfant, **plus) -> Gtk.ScrolledWindow:
    return Gtk.ScrolledWindow(child=enfant, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False, **plus)


class VueAssemblage(Adw.Bin):
    """`fenetre.ouvrir(chemin)` reçoit la table obtenue. Les boutons vont dans `barre`, la barre de titre de la vue."""

    def __init__(self, fenetre, barre):
        super().__init__()
        self.fenetre, self.barre = fenetre, barre
        self.client = ClientAssemblage(sur_mots=self._avancement)
        self.chemins: list[str] = []
        self.analyse: dict | None = None
        self.plan: Plan | None = None
        self.avant: list = []  # états précédents, pour annuler
        self.choisi: str | None = None  # champ regardé, ou ECARTES
        self.presentation: str | None = None
        self.copies = False
        self._charge = False
        self.attente_apercu = self.attente_brouillon = 0
        self.montre_pour = None
        self.bilan: dict | None = None

        self.pile = Gtk.Stack()
        self.toasts = Adw.ToastOverlay(child=self.pile)
        self.titre = barre.get_title_widget()
        self.bouton_annuler = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="Annuler la dernière correction (Ctrl+Z)", visible=False, sensitive=False)
        self.bouton_annuler.connect("clicked", lambda *_: self._annuler())
        barre.pack_start(self.bouton_annuler)
        self.assembler = Adw.SplitButton(label="Assembler…", css_classes=["suggested-action"], visible=False, popover=self._options(), dropdown_tooltip="Champs à ajouter")
        self.assembler.connect("clicked", lambda *_: self._choisir_destination())
        barre.pack_end(self.assembler)
        menu = Gio.Menu()
        menu.append("Reprendre un modèle…", "assemblage.reprendre")
        menu.append("Enregistrer le modèle…", "assemblage.enregistrer")
        menu.append("Revenir à ce qui a été deviné", "assemblage.repartir")
        menu.append("Choisir d'autres fichiers", "assemblage.recommencer")
        self.menu = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, tooltip_text="Modèle et fichiers", visible=False)
        barre.pack_end(self.menu)
        actions = Gio.SimpleActionGroup()
        for nom, f in (("reprendre", self._reprendre), ("enregistrer", self._enregistrer_modele), ("repartir", self._repartir), ("recommencer", self._recommencer)):
            a = Gio.SimpleAction.new(nom, None)
            a.connect("activate", lambda _a, _p, f=f: f())
            actions.add_action(a)
        self.insert_action_group("assemblage", actions)
        touches = Gtk.EventControllerKey()
        touches.connect("key-pressed", self._touche)
        self.add_controller(touches)

        self.set_child(self.toasts)
        barre.insert_action_group("assemblage", actions)
        self.pile.add_named(self._page_choix(), "choix")
        self.pile.add_named(self._page_attente(), "attente")
        self.pile.add_named(self._page_revue(), "revue")
        self.page_bilan = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=24, margin_bottom=24, margin_start=18, margin_end=18)
        self.pile.add_named(_defilant(Adw.Clamp(child=self.page_bilan, maximum_size=760)), "bilan")
        depot = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        depot.connect("drop", lambda _d, v, _x, _y: self._analyser([f.get_path() for f in v.get_files() if f.get_path()]) or True)
        self.pile.get_child_by_name("choix").add_controller(depot)
        self._montrer("choix")

    # -- pages --------------------------------------------------------------------

    def _options(self):
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=zoom.px(380))
        self.options = {}
        liste = _liste()
        for cle, titre, detail in (("fichier", "Nom du fichier d'origine", "Un champ « fichier », pour retrouver d'où vient une ligne"), ("ligne", "Numéro de ligne", "Un champ « ligne », le rang dans le fichier d'origine")):
            s = self.options[cle] = Adw.SwitchRow(title=titre, subtitle=detail)
            s.connect("notify::active", self._option_changee, cle)
            liste.append(s)
        boite.append(_etiquette("Champs à ajouter", "heading"))
        boite.append(liste)
        return Gtk.Popover(child=boite)

    def _page_choix(self):
        page = Adw.StatusPage(
            icon_name="folder-open-symbolic", title="Réunissez des fichiers présentés différemment",
            description="Les titres, l'ordre des champs, les dates et les nombres peuvent changer d'un fichier à l'autre. Banquise propose les correspondances, vous les confirmez.",
        )
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        dossier = Gtk.Button(label="Choisir un dossier", css_classes=["pill", "suggested-action"], halign=Gtk.Align.CENTER)
        dossier.connect("clicked", lambda *_: self._choisir(True))
        fichiers = Gtk.Button(label="Choisir des fichiers", css_classes=["pill"], halign=Gtk.Align.CENTER)
        fichiers.connect("clicked", lambda *_: self._choisir(False))
        self.sous_dossiers = Adw.SwitchRow(title="Avec ses sous-dossiers", active=True)
        reglages = _liste()
        reglages.append(self.sous_dossiers)
        self.erreur = _etiquette("", "error", visible=False, justify=Gtk.Justification.CENTER)
        for w in (dossier, fichiers, reglages, self.erreur, _etiquette("Vos fichiers ne sont jamais modifiés.", "dim-label", "caption", halign=Gtk.Align.CENTER)):
            boite.append(w)
        page.set_child(boite)
        return page

    def _page_attente(self):
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, width_request=zoom.px(460))
        self.etape = Gtk.Label(css_classes=["title-2"])
        self.progres = Gtk.ProgressBar()
        self.detail = Gtk.Label(css_classes=["dim-label", "numeric"])
        arreter = Gtk.Button(label="Arrêter", css_classes=["pill"], halign=Gtk.Align.CENTER)
        arreter.connect("clicked", lambda *_: self.client.annuler())
        for w in (self.etape, self.progres, self.detail, arreter):
            boite.append(w)
        return boite

    def _page_revue(self):
        self.onglets = Adw.ViewStack()
        self.banniere = Adw.Banner(use_markup=False, button_label="Voir")
        self.banniere.connect("button-clicked", lambda *_: self._suivant())
        # Colonnes
        self.liste = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.liste.connect("row-selected", lambda _l, r: r and self._regarder(r.cle))
        recherche = Gtk.SearchEntry(placeholder_text="Chercher un champ ou un titre", margin_start=9, margin_end=9, margin_top=9, margin_bottom=3)
        recherche.connect("search-changed", lambda *_: self.liste.invalidate_filter())
        self.liste.set_filter_func(lambda r: recherche.get_text().casefold() in r.mots)
        gauche = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["panneau"], width_request=zoom.px(300))
        gauche.append(recherche)
        gauche.append(_defilant(self.liste, vexpand=True))
        self.fiche = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15, margin_top=15, margin_bottom=15, margin_start=18, margin_end=18)
        self.tableau = Tableau()
        self.note_apercu = Gtk.Label(xalign=0, ellipsize=3, css_classes=["caption", "dim-label"], margin_start=9, margin_top=5, margin_bottom=5)
        bas = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bas.append(self.note_apercu)
        bas.append(self.tableau)
        self.defil_fiche = _defilant(self.fiche, vexpand=True)
        droite = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, start_child=self.defil_fiche, end_child=bas, position=440, shrink_start_child=False, shrink_end_child=False)
        colonnes = Gtk.Paned(start_child=gauche, end_child=droite, position=350, resize_start_child=False, shrink_start_child=False, shrink_end_child=False)
        self.onglets.add_titled_with_icon(colonnes, "colonnes", "Champs", "view-column-symbolic")
        # Fichiers
        self.liste_fichiers = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.liste_fichiers.connect("row-selected", lambda _l, r: r and self._regarder_fichiers(r.cle))
        gauche = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["panneau"], width_request=zoom.px(300))
        gauche.append(_defilant(self.liste_fichiers, vexpand=True))
        self.fiche_fichiers = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15, margin_top=15, margin_bottom=15, margin_start=18, margin_end=18)
        fichiers = Gtk.Paned(start_child=gauche, end_child=_defilant(self.fiche_fichiers), position=350, resize_start_child=False, shrink_start_child=False, shrink_end_child=False)
        self.onglets.add_titled_with_icon(fichiers, "fichiers", "Fichiers", "folder-symbolic")
        self.commutateur = Adw.ViewSwitcher(stack=self.onglets, policy=Adw.ViewSwitcherPolicy.WIDE)
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        boite.append(self.banniere)
        boite.append(self.onglets)
        return boite

    def _montrer(self, page):
        self.toasts.dismiss_all()
        self.pile.set_visible_child_name(page)
        revue = page == "revue"
        for w in (self.assembler, self.menu, self.bouton_annuler):
            w.set_visible(revue)
        self.barre.set_title_widget(self.commutateur if revue else self.titre)

    def _touche(self, _c, touche, _code, etat):
        if touche in (Gdk.KEY_z, Gdk.KEY_Z) and etat & Gdk.ModifierType.CONTROL_MASK and not isinstance(self.fenetre.get_focus(), Gtk.Text) and self.avant:
            self._annuler()
            return True
        return False

    def dire(self, texte, bouton=None, action=None):
        t = Adw.Toast(title=GLib.markup_escape_text(texte))
        if bouton:
            t.set_button_label(bouton)
            t.connect("button-clicked", lambda *_: action())
        self.toasts.add_toast(t)

    def etat(self) -> str:
        page = self.pile.get_visible_child_name()
        if page == "attente":
            return f"{self.etape.get_label()} en cours…"
        if page == "revue":
            return f"{pluriel(len(self.plan.champs), 'champ')} en cours de vérification"
        return "Assemblage terminé" if page == "bilan" else ""

    def _prevenir(self, texte):
        """Le calcul s'est fini pendant que l'on travaillait ailleurs."""
        if not self.get_mapped():
            self.fenetre.dire(texte, "Voir", lambda: self.fenetre.travaux.montrer("assemblage"))

    def fermer(self):
        for a in (self.attente_apercu, self.attente_brouillon):
            if a:
                GLib.source_remove(a)
        if self.attente_brouillon:
            self._garder_brouillon()
        self.attente_apercu = self.attente_brouillon = 0
        self.client.oublier()
        self.client.fermer()
        self._oublier_analyse()

    def _oublier_analyse(self):
        if self.analyse:
            try:
                os.remove(self.analyse["etat"])
            except OSError:
                pass
        self.analyse = None

    # -- fichiers à lire ------------------------------------------------------------

    def _choisir(self, dossier):
        def choisi(d, res):
            try:
                r = d.select_folder_finish(res) if dossier else d.open_multiple_finish(res)
            except GLib.Error:
                return
            self._analyser([f.get_path() for f in ([r] if dossier else r) if f.get_path()])

        d = Gtk.FileDialog(title="Dossier à assembler" if dossier else "Fichiers à assembler")
        d.select_folder(self.fenetre, None, choisi) if dossier else d.open_multiple(self.fenetre, None, choisi)

    def _analyser(self, chemins):
        if not chemins:
            return
        if self.attente_brouillon:  # avant de changer de dossier
            GLib.source_remove(self.attente_brouillon)
            self._garder_brouillon()
        self._oublier_analyse()
        self.chemins = chemins
        self.erreur.set_visible(False)
        self.etape.set_label("Lecture des fichiers")
        self.detail.set_label("")
        self.progres.set_fraction(0)
        self._montrer("attente")
        self.client.demander({"op": "analyser", "chemins": chemins, "sous_dossiers": self.sous_dossiers.get_active(), "copies": self.copies}, self._analyse)

    def _avancement(self, a):
        noms = {"analyse": "Lecture des fichiers", "assemblage": "Assemblage", "ecriture": "Écriture de la table"}
        self.etape.set_label(noms[a["etape"]])
        if a["etape"] == "ecriture":
            self.progres.pulse()
            self.detail.set_label("")
            return
        self.progres.set_fraction(a["fait"] / a["total"])
        self.detail.set_label(f"{nombre(a['fait'])} sur {pluriel(a['total'], 'fichier')}")

    def _analyse(self, r):
        if not r.get("echec", {}).get("annule"):
            self._prevenir("La lecture des fichiers à assembler est finie")
        if "echec" in r:
            self.erreur.set_label(r["echec"]["message"])
            self.erreur.set_visible(not r["echec"].get("annule"))
            self._montrer("choix")
            return
        self.analyse, self.plan, self.avant = r, Plan(r), []
        self.presentations = {p["id"]: p for p in r["presentations"]}
        self.choisi = self.presentation = self.montre_pour = None
        if brouillon := self._lire_brouillon():
            try:
                self.plan.reprendre(brouillon)
                self.dire("Vos corrections précédentes sur ces fichiers sont reprises", "Repartir de zéro", self._repartir)
            except (ValueError, KeyError):
                self.plan = Plan(r)
        self._montrer("revue")
        self.onglets.set_visible_child_name("colonnes")
        self._rafraichir()
        douteux = self.plan.a_verifier()
        self._choisir_champ(self.plan.titres[douteux[0]]["champ"] if douteux else self.plan.champs[0]["id"] if self.plan.champs else ECARTES)

    # -- brouillon et modèle ------------------------------------------------------------

    def _chemin_brouillon(self) -> str:
        cle = hashlib.blake2b("\n".join(sorted(map(os.path.abspath, self.chemins))).encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()
        return os.path.join(os.path.dirname(config._chemin()), "assemblages", f"{cle}.json")

    def _lire_brouillon(self):
        try:
            with open(self._chemin_brouillon(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _garder_brouillon(self):
        self.attente_brouillon = 0
        chemin = self._chemin_brouillon()
        try:
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.plan.modele(), f, ensure_ascii=False)
            os.replace(chemin + ".tmp", chemin)
        except OSError:
            pass  # le travail continue, il ne sera pas repris à la prochaine ouverture
        return GLib.SOURCE_REMOVE

    def _filtre_modele(self):
        f = Gtk.FileFilter(name="Modèles d'assemblage")
        f.add_suffix("json")
        filtres = Gio.ListStore(item_type=Gtk.FileFilter)
        filtres.append(f)
        return filtres

    def _reprendre(self):
        def choisi(d, res):
            try:
                chemin = d.open_finish(res).get_path()
            except GLib.Error:
                return
            try:
                with open(chemin, encoding="utf-8") as f:
                    modele = json.load(f)
                self._changer(lambda: self.plan.reprendre(modele))
                self.dire("Modèle repris")
            except (OSError, ValueError) as e:
                self.dire(str(e) if "modèle" in str(e) else "Ce fichier n'est pas un modèle d'assemblage de Banquise")

        Gtk.FileDialog(title="Reprendre un modèle", filters=self._filtre_modele()).open(self.fenetre, None, choisi)

    def _enregistrer_modele(self):
        def choisi(d, res):
            try:
                chemin = d.save_finish(res).get_path()
            except GLib.Error:
                return
            try:
                with open(chemin, "w", encoding="utf-8") as f:
                    json.dump(self.plan.modele(), f, ensure_ascii=False, indent=1)
                self.dire("Modèle enregistré")
            except OSError as e:
                self.dire(f"Le modèle n'a pas pu être enregistré : {e.strerror}")

        Gtk.FileDialog(title="Enregistrer le modèle", initial_name="assemblage.modele.json", filters=self._filtre_modele()).save(self.fenetre, None, choisi)

    def _repartir(self):
        if self.plan:
            self._changer(lambda: self.plan.proposer())

    def _recommencer(self):
        self._montrer("choix")

    # -- corrections --------------------------------------------------------------------

    def _etat(self):
        p = self.plan
        return copy.deepcopy((p.champs, p.titres, p.exceptions, p.exclus, p.sens, p.options, p.suivant))

    def _changer(self, action, tout=True):
        """Fait une correction que l'on peut annuler, puis remet l'écran d'accord avec elle."""
        avant = self._etat()
        try:
            r = action()
        except ValueError:
            self._remettre(avant)
            raise
        if self._etat() == avant:
            return r
        self.avant = [*self.avant[-49:], avant]
        self._apres(tout)
        return r

    def _apres(self, tout=True):
        if not self.attente_brouillon:
            self.attente_brouillon = GLib.timeout_add(800, self._garder_brouillon)
        self._rafraichir(tout)

    def _remettre(self, etat):
        p = self.plan
        p.champs, p.titres, p.exceptions, p.exclus, p.sens, p.options, p.suivant = etat

    def _annuler(self):
        if self.avant:
            self._remettre(self.avant.pop())
            self._apres()

    def _option_changee(self, ligne, _p, cle):
        if self.plan and not self._charge:
            self._changer(lambda: self.plan.options.update({cle: ligne.get_active()}))

    # -- affichage ------------------------------------------------------------------------

    def _rafraichir(self, tout=True):
        """`tout` : refaire aussi la fiche affichée, sauf quand on écrit dedans."""
        self._charge = True
        self.bouton_annuler.set_sensitive(bool(self.avant))
        for cle, s in self.options.items():
            s.set_active(self.plan.options[cle])
        self._banniere()
        self._remplir_champs()
        self._remplir_fichiers()
        self._charge = False
        if tout:
            self._montrer_fiche()
            self._montrer_fiche_fichiers()
        self._demander_apercu()

    def _banniere(self):
        douteux = self.plan.a_verifier()
        self.banniere.set_revealed(bool(douteux))
        if douteux:
            self.banniere.set_title(f"{pluriel(len(douteux), 'titre')} à confirmer, dans {pluriel(len({self.plan.titres[t]['champ'] for t in douteux}), 'champ')}")
        a = self.analyse
        self.titre.set_subtitle(pluriel(a["fichiers"], "fichier"))

    def _suivant(self):
        """Va au prochain titre à confirmer, après la colonne regardée."""
        douteux = {self.plan.titres[t]["champ"] for t in self.plan.a_verifier()}
        ordre = [c["id"] for c in self.plan.champs]
        if not douteux:
            return
        depart = ordre.index(self.choisi) + 1 if self.choisi in ordre else 0
        self.onglets.set_visible_child_name("colonnes")
        self._choisir_champ(next(c for c in ordre[depart:] + ordre[:depart] if c in douteux))

    def _feuilles(self) -> bool:
        """Des classeurs ont-ils plusieurs feuilles utiles ? On compte alors les tableaux, et non les fichiers."""
        a = self.analyse
        return self.plan.fichiers > a["fichiers"] - len(a["copies"]) - len(a["illisibles"])

    def _remplir_champs(self):
        garde = self.choisi
        _vider(self.liste)
        douteux = {self.plan.titres[t]["champ"] for t in self.plan.a_verifier()}
        total, groupes = self.plan.fichiers, self.plan.par_champ()
        mot = "tableau" if self._feuilles() else "fichier"
        for c in self.plan.champs:
            titres = groupes.get(c["id"], [])
            couverts = self.plan.couverture(c["id"], titres)
            coche = Gtk.CheckButton(active=c["garder"], valign=Gtk.Align.CENTER, tooltip_text="Garder ce champ dans la table")
            coche.connect("toggled", self._garder, c["id"])
            textes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            textes.append(Gtk.Label(label=c["nom"], xalign=0, ellipsize=3, css_classes=[] if c["garder"] else ["dim-label"]))
            presence = f"tous les {mot}{'x' if mot == 'tableau' else 's'}" if couverts == total else f"{pluriel(couverts, mot)} sur {nombre(total)}"
            textes.append(Gtk.Label(label=f"{dict(TYPES)[c['type']]} · {presence}", xalign=0, ellipsize=3, css_classes=["caption", "dim-label"]))
            boite = Gtk.Box(spacing=9, margin_top=5, margin_bottom=5)
            boite.append(coche)
            boite.append(textes)
            if c["id"] in douteux or c["garder"] and self.plan.alertes(c["id"], titres):
                boite.append(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"], tooltip_text="À vérifier"))
            ligne = Gtk.ListBoxRow(child=boite)
            ligne.cle, ligne.mots = c["id"], " ".join([c["nom"], *(self.plan.infos[t]["titre"] for t in titres)]).casefold()
            self.liste.append(ligne)
        ecartes = self.plan.titres_de(IGNORE)
        if ecartes:
            ligne = Gtk.ListBoxRow(child=_etiquette(f"Titres écartés ({len(ecartes)})", "dim-label", margin_top=9, margin_bottom=9))
            ligne.cle, ligne.mots = ECARTES, " ".join(self.plan.infos[t]["titre"] for t in ecartes).casefold()
            self.liste.append(ligne)
        if garde and not self._selectionner(garde) and self.plan.champs:
            self.choisi = self.plan.champs[0]["id"]
            self._selectionner(self.choisi)

    def _selectionner(self, cle) -> bool:
        i = 0
        while r := self.liste.get_row_at_index(i):
            if r.cle == cle:
                self.liste.select_row(r)
                return True
            i += 1
        return False

    def _choisir_champ(self, cle):
        self.choisi = None
        if self._selectionner(cle):
            self._regarder(cle)

    def _regarder(self, cle):
        if self._charge or cle == self.choisi:
            return
        self.choisi = cle
        self.defil_fiche.get_vadjustment().set_value(0)
        self._montrer_fiche()
        champ = self.plan.champ(cle)
        if champ:
            self.tableau.viser = champ["nom"]
        self._demander_apercu()

    def _garder(self, coche, ident):
        if not self._charge:
            self._changer(lambda: self.plan.champ(ident).update(garder=coche.get_active()))

    def _choix_champs(self, sauf=None):
        return [(c["nom"], ", ".join(self.plan.infos[t]["titre"] for t in self.plan.titres_de(c["id"])[:4]), c["id"]) for c in self.plan.champs if c["id"] != sauf]

    def _menu_champs(self, titre, choix, action, icone=None):
        """Bouton dont la liste ne se remplit qu'à l'ouverture : il peut y en avoir des centaines à l'écran."""
        bouton = Gtk.MenuButton(valign=Gtk.Align.CENTER, css_classes=["flat"])
        bouton.set_icon_name(icone) if icone else bouton.set_label(titre)
        bouton.set_tooltip_text(titre)

        def remplir(b):
            bulle = Gtk.Popover()
            liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
            recherche = Gtk.SearchEntry(placeholder_text="Chercher un champ")
            boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=zoom.px(340))
            boite.append(recherche)
            boite.append(_defilant(liste, min_content_height=zoom.px(340)))
            for nom, detail, cle in choix():
                contenu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                contenu.append(Gtk.Label(label=nom, xalign=0, ellipsize=3))
                if detail:
                    contenu.append(Gtk.Label(label=detail, xalign=0, ellipsize=3, css_classes=["caption", "dim-label"]))
                r = Gtk.ListBoxRow(child=contenu)
                r.cle, r.mots = cle, f"{nom} {detail}".casefold()
                liste.append(r)
            liste.set_filter_func(lambda r: recherche.get_text().casefold() in r.mots)
            recherche.connect("search-changed", lambda *_: liste.invalidate_filter())
            liste.connect("row-activated", lambda _l, r: (bulle.popdown(), GLib.idle_add(lambda: action(r.cle) and False)))
            bulle.set_child(boite)
            b.set_popover(bulle)

        bouton.set_create_popup_func(remplir)
        return bouton

    def _montrer_fiche(self):
        _vider(self.fiche)
        if self.choisi == ECARTES:
            self.fiche.append(_etiquette("Titres écartés", "title-3"))
            self.fiche.append(_etiquette("Le contenu de ces titres n'entre pas dans la table."))
            self._lister_titres(self.plan.titres_de(IGNORE))
            return
        c = self.plan.champ(self.choisi)
        if c is None:
            return
        ident = c["id"]
        reglages = _liste()
        nom = Adw.EntryRow(title="Nom du champ", text=c["nom"], show_apply_button=True)

        def nommer(ligne):
            erreur = []
            self._changer(lambda: erreur.append(self.plan.nommer(ident, ligne.get_text())), tout=False)
            if erreur[0]:
                self.dire(erreur[0])
                ligne.add_css_class("error")
            else:
                ligne.remove_css_class("error")

        nom.connect("apply", nommer)
        reglages.append(nom)
        genre = elargir(Adw.ComboRow(title="Type", model=Gtk.StringList.new([t for _, t in TYPES]), selected=[t for t, _ in TYPES].index(c["type"])))
        genre.connect("notify::selected", lambda g, _p: self._changer(lambda: self.plan.champ(ident).update(type=TYPES[g.get_selected()][0]), tout=False))
        reglages.append(genre)
        self.fiche.append(reglages)
        actions = Gtk.Box(spacing=6)
        actions.append(self._menu_champs("Réunir avec…", lambda: self._choix_champs(ident), lambda cible: self._fusionner(ident, cible)))
        for icone, aide, de in (("go-up-symbolic", "Plus à gauche dans la table", -1), ("go-down-symbolic", "Plus à droite dans la table", 1)):
            b = Gtk.Button(icon_name=icone, tooltip_text=aide, css_classes=["flat"])
            b.connect("clicked", lambda _b, de=de: self._changer(lambda: self.plan.monter(ident, de)))
            actions.append(b)
        titres = self.plan.titres_de(ident)
        douteux = [t for t in titres if self.plan.titres[t]["confiance"] == "douteux"]
        if len(douteux) > 1:
            b = Gtk.Button(label="Tout confirmer", hexpand=True, halign=Gtk.Align.END)
            b.connect("clicked", lambda *_: self._confirmer(douteux))
            actions.append(b)
        self.fiche.append(actions)
        for a in self.plan.alertes(ident):
            boite = Gtk.Box(spacing=9)
            boite.append(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"], valign=Gtk.Align.START))
            boite.append(_etiquette(a, hexpand=True))
            self.fiche.append(boite)
        self.fiche.append(_etiquette("Titres réunis dans ce champ", "heading"))
        self._lister_titres(sorted(titres, key=lambda t: t not in douteux))

    def _lister_titres(self, titres):
        liste, mot = _liste(), "tableau" if self._feuilles() else "fichier"
        for t in titres[:LISTE_MAX]:
            i, v = self.plan.infos[t], self.plan.titres[t]
            genre = {"date": "des dates", "chiffres": "des chiffres", "mots": "des mots"}.get(i.get("variante", ""))
            exemples = "   ".join(x if len(x) <= 40 else x[:40] + "…" for x in i["exemples"][:4]) or "toujours vide"
            ligne = _ligne(i["titre"] + (f" (quand il contient {genre})" if genre else ""), f"{pluriel(i['fichiers'], mot)} · {exemples}", subtitle_lines=2)
            if v["confiance"] == "douteux":
                ligne.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"]))
                ligne.set_subtitle(GLib.markup_escape_text(f"{pluriel(i['fichiers'], mot)} · {exemples}\nProposé : {v['raison']}"))
                ligne.set_subtitle_lines(3)
                b = Gtk.Button(label="Confirmer", valign=Gtk.Align.CENTER)
                b.connect("clicked", lambda _b, t=t: self._confirmer([t]))
                ligne.add_suffix(b)
            else:
                ligne.set_tooltip_text(v["raison"].capitalize())
            ligne.add_suffix(self._menu_champs("Déplacer", lambda t=t: self._destinations(t), lambda cible, t=t: self._deplacer(t, cible)))
            liste.append(ligne)
        self.fiche.append(liste)
        if len(titres) > LISTE_MAX:
            self.fiche.append(_etiquette(f"Et {pluriel(len(titres) - LISTE_MAX, 'autre titre')}".replace("autre titres", "autres titres"), "dim-label"))

    def _destinations(self, titre):
        actuel = self.plan.titres[titre]["champ"]
        seul = actuel != IGNORE and len(self.plan.titres_de(actuel)) == 1
        sortie = [] if seul else [("Nouveau champ", "Ce titre aura son propre champ", None)]
        if actuel != IGNORE:
            sortie.append(("Écarter", "Ne pas mettre ce contenu dans la table", IGNORE))
        return sortie + self._choix_champs(actuel)

    def _confirmer(self, titres):
        self._changer(lambda: self.plan.valider(titres))
        if not [t for t in self.plan.a_verifier() if self.plan.titres[t]["champ"] == self.choisi]:
            self._suivant()

    def _deplacer(self, titre, cible):
        regarde = self.choisi
        r = self._changer(lambda: self.plan.deplacer(titre, cible))
        if r != IGNORE and regarde != ECARTES and self.plan.champ(regarde) is None:
            self._choisir_champ(r)

    def _fusionner(self, source, cible):
        self._changer(lambda: self.plan.fusionner(source, cible))
        self._choisir_champ(cible)

    # -- onglet Fichiers ---------------------------------------------------------------------

    def _remplir_fichiers(self):
        garde = self.presentation
        _vider(self.liste_fichiers)
        a = self.analyse

        def ajouter(cle, titre, detail, icone=None, pale=False):
            textes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            textes.append(Gtk.Label(label=titre, xalign=0, ellipsize=3, css_classes=["dim-label"] if pale else []))
            textes.append(Gtk.Label(label=detail, xalign=0, ellipsize=3, css_classes=["caption", "dim-label"]))
            boite = Gtk.Box(spacing=9, margin_top=5, margin_bottom=5)
            boite.append(textes)
            if icone:
                boite.append(Gtk.Image(icon_name=icone, css_classes=["warning"]))
            r = Gtk.ListBoxRow(child=boite)
            r.cle = cle
            self.liste_fichiers.append(r)
            if cle == garde:
                self.liste_fichiers.select_row(r)

        if a["illisibles"]:
            ajouter("illisibles", "Fichiers illisibles", pluriel(len(a["illisibles"]), "fichier"), "dialog-warning-symbolic")
        if a["copies"] or self.copies:
            ajouter("copies", "Copies identiques", "gardées" if self.copies else f"{pluriel(len(a['copies']), 'fichier')} écarté{'s' if len(a['copies']) > 1 else ''}")
        for n, p in enumerate(a["presentations"][:LISTE_MAX], 1):
            exclue = p["id"] in self.plan.exclus
            ajouter(p["id"], f"Présentation {n}", ("écartée · " if exclue else "") + f"{pluriel(p['fichiers'], 'fichier')} · {p['noms'][0]}", pale=exclue)
        if garde is None:
            premiere = self.liste_fichiers.get_row_at_index(0)
            if premiere:
                self.presentation = premiere.cle
                self.liste_fichiers.select_row(premiere)

    def _regarder_fichiers(self, cle):
        if not self._charge and cle != self.presentation:
            self.presentation = cle
            self._montrer_fiche_fichiers()

    def _montrer_fiche_fichiers(self):
        f = self.fiche_fichiers
        _vider(f)
        a, cle = self.analyse, self.presentation
        if cle in ("illisibles", "copies"):
            if cle == "copies":
                f.append(_etiquette("Copies identiques", "title-3"))
                liste = _liste()
                s = Adw.SwitchRow(title="Assembler aussi les copies", subtitle="Leurs lignes seront en double dans la table. Les fichiers sont relus.", active=self.copies)
                s.connect("notify::active", lambda s, _p: self._garder_copies(s.get_active()))
                liste.append(s)
                f.append(liste)
                lignes = [(c, f"même contenu que {d}") for c, d, _ in a["copies"]]
            else:
                f.append(_etiquette("Fichiers illisibles", "title-3"))
                f.append(_etiquette("Ils ne seront pas dans la table."))
                lignes = [(c, raison) for c, raison, _ in a["illisibles"]]
            liste = _liste()
            for c, detail in lignes[:LISTE_MAX]:
                liste.append(_ligne(c, detail))
            if lignes:
                f.append(liste)
            return
        p = self.presentations.get(cle)
        if p is None:
            return
        f.append(_etiquette(", ".join(p["noms"][:3]) + (f" et {nombre(p['fichiers'] - 3)} de plus" if p["fichiers"] > 3 else ""), "title-4"))
        details = [", ".join(p["genres"])]
        if p["lignes_titres"]:
            l = p["lignes_titres"]
            details.append(f"titres à la ligne {l[0]}" if len(l) == 1 else f"titres entre les lignes {l[0]} et {l[-1]}")
        if p["sans_titres"]:
            details.append("sans ligne de titres")
        if p["couches"]:
            details.append("titres dans la première colonne" if p["couches"] == p["fichiers"] else f"titres dans la première colonne pour {pluriel(p['couches'], 'fichier')}")
        f.append(_etiquette(" · ".join(details), "dim-label"))
        reglages = _liste()
        s = Adw.SwitchRow(title="Assembler ces fichiers", active=cle not in self.plan.exclus)
        s.connect("notify::active", lambda s, _p: self._changer(lambda: self.plan.exclus.discard(cle) if s.get_active() else self.plan.exclus.add(cle)))
        reglages.append(s)
        if any(self.plan.infos[t]["famille"] == "date" for t in p["titres"]):
            sens = elargir(Adw.ComboRow(title="Ordre des dates", model=Gtk.StringList.new([x for _, x in SENS]), selected=[x for x, _ in SENS].index(self.plan.sens.get(cle, ""))))

            def choisir(ligne, _p):
                v = SENS[ligne.get_selected()][0]
                self._changer(lambda: self.plan.sens.update({cle: v}) if v else self.plan.sens.pop(cle, None), tout=False)

            sens.connect("notify::selected", choisir)
            reglages.append(sens)
        f.append(reglages)
        f.append(_etiquette("Où va chaque titre, pour ces fichiers seulement", "heading"))
        liste = _liste()
        exceptions = self.plan.exceptions.get(cle, {})
        for t in p["titres"][:LISTE_MAX]:
            if t not in self.plan.titres:
                continue
            i, commun = self.plan.infos[t], self.plan.titres[t]["champ"]
            champ = self.plan.champ(exceptions.get(t, commun))
            ligne = _ligne(i["titre"], "   ".join(x[:40] for x in i["exemples"][:3]) or "toujours vide")
            ligne.add_suffix(Gtk.Label(label=("" if t not in exceptions else "ici : ") + (champ["nom"] if champ and champ["garder"] else "écarté"), css_classes=[] if t in exceptions else ["dim-label"]))

            def choix(t=t, commun=commun):
                nom = self.plan.champ(commun)
                return [("Comme les autres fichiers", nom["nom"] if nom else "écarté", ""), ("Écarter", "Seulement dans ces fichiers", IGNORE), *self._choix_champs(commun)]

            def changer(cible, t=t):
                def faire():
                    e = self.plan.exceptions.setdefault(cle, {})
                    e.update({t: cible}) if cible else e.pop(t, None)
                    if not e:
                        del self.plan.exceptions[cle]

                self._changer(faire)

            ligne.add_suffix(self._menu_champs("Changer", choix, changer))
            liste.append(ligne)
        f.append(liste)

    def _garder_copies(self, garder):
        if garder != self.copies:
            self.copies = garder
            self._analyser(self.chemins)

    # -- aperçu ---------------------------------------------------------------------------------

    def _requete(self, **plus):
        return {"etat": self.analyse["etat"], "plan": self.plan.donnees(), "exclus": sorted(self.plan.exclus), **plus}

    def _demander_apercu(self):
        if not self.attente_apercu:
            self.attente_apercu = GLib.timeout_add(60, self._apercu)

    def _apercu(self):
        self.attente_apercu = 0
        if not self.analyse:
            return GLib.SOURCE_REMOVE
        douteux = [t for t in self.plan.a_verifier() if self.plan.titres[t]["champ"] == self.choisi]
        q = self._requete(op="apercu", titres=douteux)
        cle = json.dumps(q, sort_keys=True)
        if cle == self.montre_pour:
            if self.tableau.viser and self.tableau.colonnes:  # les mêmes lignes, à une autre colonne
                self.tableau.montrer(self.tableau.colonnes, self.tableau.lignes)
            return GLib.SOURCE_REMOVE
        self.montre_pour = cle

        def recu(r):
            if "echec" in r:
                self.tableau.montrer([], [])
                self.note_apercu.set_label("" if r["echec"].get("annule") else r["echec"]["message"])
                return
            colonnes, lignes = r["colonnes"], r["lignes"]
            if not self.plan.options["fichier"]:
                colonnes, lignes = [["(fichier)", "String"], *colonnes[1:]], lignes
            self.tableau.montrer(colonnes, lignes, figer=[colonnes[0][0]])
            self.note_apercu.set_label("Aperçu de la table : les premières lignes de plusieurs fichiers, déjà converties")

        self.client.demander(q, recu, "apercu")
        return GLib.SOURCE_REMOVE

    # -- assemblage -------------------------------------------------------------------------------

    def _choisir_destination(self):
        douteux = self.plan.a_verifier()
        if not douteux:
            self._demander_destination()
            return
        d = Adw.AlertDialog(
            heading=f"{pluriel(len(douteux), 'titre')} à confirmer",
            body="Banquise a proposé un champ sans certitude. Vous pouvez assembler quand même, et corriger ensuite si le résultat ne convient pas.",
        )
        d.add_response("voir", "Vérifier d'abord")
        d.add_response("oui", "Assembler quand même")
        d.set_default_response("voir")
        d.set_close_response("voir")
        d.choose(self, None, lambda d, res: self._demander_destination() if d.choose_finish(res) == "oui" else self._suivant())

    def _demander_destination(self):
        f = Gtk.FileFilter(name="Parquet")
        f.add_suffix("parquet")
        filtres = Gio.ListStore(item_type=Gtk.FileFilter)
        filtres.append(f)
        dossier = self.chemins[0] if os.path.isdir(self.chemins[0]) else os.path.dirname(self.chemins[0])

        def choisi(d, res):
            try:
                chemin = d.save_finish(res).get_path()
            except GLib.Error:
                return
            if not chemin.lower().endswith(".parquet"):
                chemin += ".parquet"
                if os.path.exists(chemin):
                    self.dire(f"{os.path.basename(chemin)} existe déjà : choisissez un autre nom")
                    return
            self._assembler(chemin)

        nom = os.path.basename(os.path.normpath(dossier)) or "table"
        Gtk.FileDialog(title="Enregistrer la table", initial_name=f"{nom}.parquet", initial_folder=Gio.File.new_for_path(os.path.dirname(os.path.normpath(dossier)) or dossier), filters=filtres).save(self.fenetre, None, choisi)

    def _assembler(self, chemin):
        self.etape.set_label("Assemblage")
        self.detail.set_label("")
        self.progres.set_fraction(0)
        self._montrer("attente")
        self.montre_pour = None
        self.client.demander(self._requete(op="assembler", destination=chemin, options=self.plan.options, modele=self.plan.modele()), self._assemble)

    def _assemble(self, r):
        if "echec" in r:
            self._montrer("revue")
            self._demander_apercu()
            if not r["echec"].get("annule"):
                self._prevenir("L'assemblage a échoué")
                d = Adw.AlertDialog(heading="L'assemblage a échoué", body=r["echec"]["message"])
                d.add_response("ok", "Fermer")
                d.present(self)
            return
        self.bilan = r
        self._montrer_bilan(r)
        self._montrer("bilan")
        self._prevenir("L'assemblage est terminé")

    def _montrer_bilan(self, r):
        b = self.page_bilan
        _vider(b)
        b.append(_etiquette(f"{pluriel(r['lignes'], 'ligne')} réunies" if r["lignes"] > 1 else "1 ligne réunie", "title-1"))
        b.append(_etiquette(f"{os.path.basename(r['chemin'])} · {pluriel(r['colonnes'], 'champ')} · {pluriel(r['fichiers'], 'fichier')} · {taille(r['taille'])}", "dim-label"))
        boutons = Gtk.Box(spacing=9)
        ouvrir = Gtk.Button(label="Ouvrir la table", css_classes=["pill", "suggested-action"])
        ouvrir.connect("clicked", lambda *_: self._finir())
        corriger = Gtk.Button(label="Revenir aux corrections", css_classes=["pill"])
        corriger.connect("clicked", lambda *_: (self._montrer("revue"), self._demander_apercu()))
        boutons.append(ouvrir)
        boutons.append(corriger)
        autres = Gtk.Button(label="Assembler d'autres fichiers", css_classes=["pill"])
        autres.connect("clicked", lambda *_: self._recommencer())
        boutons.append(autres)
        b.append(boutons)
        points = _liste()

        def point(titre, detail, avertir=True):
            l = _ligne(titre, detail, subtitle_lines=6)
            l.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic" if avertir else "object-select-symbolic", css_classes=["warning" if avertir else "success"]))
            points.append(l)

        for nom, n, exemples in r["illisibles"][:20]:
            point(f"{nom} : {pluriel(n, 'valeur')} illisible{'s' if n > 1 else ''}, laissée{'s' if n > 1 else ''} vide{'s' if n > 1 else ''}", "\n".join(f"« {cellule(v, 'String')[:60]} » dans {f}" for v, f in exemples))
        a = self.analyse
        if a["illisibles"]:
            n = len(a["illisibles"])
            point(f"{pluriel(n, 'fichier')} illisible{'s' if n > 1 else ''}", "\n".join(f"{f} : {m}" for f, m, _ in a["illisibles"][:4]))
        if r["echecs"]:
            point(f"{pluriel(len(r['echecs']), 'fichier')} non lu{'s' if len(r['echecs']) > 1 else ''}", "\n".join(f"{f} : {m}" for f, m in r["echecs"][:4]))
        if r["supposes"]:
            n = len(r["supposes"])
            point(f"Jour et mois supposés dans {pluriel(n, 'fichier')}", f"Rien n'y distingue le jour du mois, et les autres fichiers se contredisent. Exemple : {r['supposes'][0]}. L'onglet Fichiers permet de choisir.")
        if r["heures"]:
            point(f"Heures retirées : {', '.join(r['heures'])}", "Choisissez le type « Date et heure » pour les garder.")
        if n := r["motifs"].get("plus de cases que de titres"):
            point(f"{pluriel(n, 'ligne')} plus longue{'s' if n > 1 else ''} que les titres", "Les cases en trop ne sont pas dans la table, mais dans le fichier de contrôle.")
        ecartees = {k: v for k, v in r["motifs"].items() if k not in ("valeur illisible", "plus de cases que de titres")}
        if ecartees:
            n = sum(ecartees.values())
            point(f"{pluriel(n, 'ligne')} écartée{'s' if n > 1 else ''}", ", ".join(f"{k} : {nombre(v)}" for k, v in ecartees.items()), False)
        if self.plan.exclus:
            point("Présentations écartées par vous", ", ".join(self.presentations[p]["noms"][0] for p in sorted(self.plan.exclus) if p in self.presentations), False)
        if a["copies"]:
            n = len(a["copies"])
            point(f"{pluriel(n, 'copie')} écartée{'s' if n > 1 else ''}", "\n".join(f"{f} : même contenu que {d}" for f, d, _ in a["copies"][:3]), False)
        if r["decimales"]:
            point(f"Décimales gardées : {', '.join(r['decimales'])}", "Ce champ devait être entier, mais des fichiers contiennent des décimales.", False)
        if not points.get_first_child():
            point("Rien à signaler", "Toutes les lignes et toutes les valeurs ont été reprises.", False)
        b.append(points)
        liste = _liste()
        if r["controle"]:
            l = _ligne("Fichier de contrôle", f"{os.path.basename(r['controle'])} : chaque ligne écartée et chaque valeur illisible, avec son fichier et son numéro de ligne")
            voir = Gtk.Button(label="Ouvrir", valign=Gtk.Align.CENTER)
            voir.connect("clicked", lambda *_: _ouvrir_dehors(r["controle"], self.fenetre))
            l.add_suffix(voir)
            liste.append(l)
        liste.append(_ligne("Modèle", f"{os.path.basename(os.path.splitext(r['chemin'])[0])}.modele.json : vos choix, à reprendre pour les prochains fichiers"))
        b.append(liste)

    def _finir(self):
        self.fenetre.ouvrir(chemin_simple(self.bilan["chemin"]))


def _ouvrir_dehors(chemin, fenetre):
    if sys.platform == "win32":
        os.startfile(chemin)  # le lanceur de GTK demande D-Bus
        return
    Gtk.FileLauncher.new(Gio.File.new_for_path(chemin)).launch(fenetre, None, lambda l, r: _sans_erreur(l.launch_finish, r))


def _sans_erreur(f, r):
    try:
        f(r)
    except GLib.Error:
        pass
