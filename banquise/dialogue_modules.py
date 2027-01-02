"""Fenêtres du menu « Modules » : lire avant d'ajouter, transformer un script, faire un modèle, gérer et partager."""

from __future__ import annotations

import os

from gi.repository import Adw, Gio, GLib, Gtk, GtkSource

from . import config, modeles, modules, transformer, zoom
from .choix import deroulant
from .formulaires import ListeCoches
from .operations import identifiant, libelle_type
from .outils import FenetreOutil, bandeau, barre_choix, teinter
from .script import nom_libre

ICONE = "application-x-addon-symbolic"


def _etiquette(texte, *classes, **plus) -> Gtk.Label:
    return Gtk.Label(label=texte, xalign=0, wrap=True, css_classes=list(classes), **plus)


def _liste() -> Gtk.ListBox:
    return Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])


def _vider(boite):
    while w := boite.get_first_child():
        boite.remove(w)


def _corps(espace=15) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=espace, margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)


def _defilant(w, **plus) -> Gtk.ScrolledWindow:
    return Gtk.ScrolledWindow(child=w, hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False, **plus)


def _vue_code(modifiable=False) -> GtkSource.View:
    tampon = GtkSource.Buffer(language=GtkSource.LanguageManager.get_default().get_language("python3"))
    style = Adw.StyleManager.get_default()
    tampon.set_style_scheme(GtkSource.StyleSchemeManager.get_default().get_scheme("Adwaita-dark" if style.get_dark() else "Adwaita"))
    return GtkSource.View(
        buffer=tampon, monospace=True, editable=modifiable, show_line_numbers=True, auto_indent=True, tab_width=4, insert_spaces_instead_of_tabs=True,
        top_margin=6, bottom_margin=6, left_margin=6, css_classes=["code-module"],
    )


def _contenu(vue) -> str:
    t = vue.get_buffer()
    return t.get_text(*t.get_bounds(), True)


class _Fenetre(FenetreOutil):
    """Une fenêtre à la couleur des modules, avec son bouton principal et un message en bas."""

    def __init__(self, titre, largeur, hauteur, cle, principal=None):
        super().__init__(titre, largeur, hauteur, cle)
        teinter(self, "modules")
        self.vue = Adw.ToolbarView(bottom_bar_style=Adw.ToolbarStyle.RAISED)
        self.bouton = None
        if principal:
            self.bouton = Gtk.Button(label=principal, css_classes=["suggested-action"], sensitive=False)
            self.bouton.connect("clicked", lambda *_: self.valider())
            self.vue.add_top_bar(barre_choix(self, self.bouton))
        else:
            self.barre = Adw.HeaderBar()
            self.vue.add_top_bar(self.barre)
        self.etat = _etiquette("", margin_top=10, margin_bottom=10, margin_start=18, margin_end=18, visible=False)
        self.vue.add_bottom_bar(self.etat)
        self.set_content(self.vue)

    def dire(self, texte, erreur=False):
        self.etat.set_label(texte)
        self.etat.set_visible(bool(texte))
        (self.etat.add_css_class if erreur else self.etat.remove_css_class)("error")

    def valider(self):
        raise NotImplementedError


# --- Recevoir -------------------------------------------------------------------


class FenetreRecevoir(_Fenetre):
    """Montre ce qu'un module fait et son code entier. Rien n'est lancé, et rien n'est ajouté sans accord."""

    def __init__(self, menu, chemins, ensuite=None, finir=None):
        super().__init__("Ajouter un module" if len(chemins) == 1 else f"Ajouter {len(chemins)} modules", 980, 760, "module_recevoir", "Ajouter")
        self.menu, self.ensuite, self.finir = menu, ensuite, finir
        self.recus = []
        for c in chemins:
            try:
                self.recus.append({"chemin": c, "fiche": modules.lire(c), "empreinte": modules.empreinte(c), "fichiers": modules.fichiers(c)})
            except (modules.ModuleErreur, OSError) as e:
                self.recus.append({"chemin": c, "fiche": modules.Fiche(modules.ident_de(c), titre=os.path.basename(c), erreur=str(e))})
        for r in self.recus:
            r["garder"] = not r["fiche"].erreur
        corps = _corps()
        corps.append(bandeau("dialog-warning-symbolic", "Un module est un programme : il peut lire, changer ou effacer vos fichiers. N'ajoutez que ceux de personnes en qui vous avez confiance. Il n'a pas encore été lancé."))
        milieu = Gtk.Box(spacing=18, vexpand=True)
        corps.append(milieu)
        if len(self.recus) > 1:
            liste = Gtk.ListBox(css_classes=["boxed-list"], valign=Gtk.Align.START, width_request=zoom.px(260))
            for r in self.recus:
                coche = Gtk.CheckButton(active=r["garder"], sensitive=r["garder"], valign=Gtk.Align.CENTER)
                coche.connect("toggled", self._cocher, r)
                ligne = Adw.ActionRow(title=GLib.markup_escape_text(r["fiche"].titre), subtitle=modules.UN_GENRE[r["fiche"].genre] if not r["fiche"].erreur else "Inutilisable")
                ligne.add_prefix(coche)
                liste.append(ligne)
            liste.connect("row-selected", lambda _l, ligne: ligne and self._montrer(self.recus[ligne.get_index()]))
            milieu.append(_defilant(liste))
        self.fiche = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9, hexpand=True)
        milieu.append(self.fiche)
        self.vue.set_content(corps)
        if len(self.recus) > 1:
            liste.select_row(liste.get_row_at_index(0))
        else:
            self._montrer(self.recus[0])
        self._compter()

    def _cocher(self, coche, r):
        r["garder"] = coche.get_active()
        self._compter()

    def _compter(self):
        n = sum(r["garder"] for r in self.recus)
        self.bouton.set_sensitive(n > 0)
        self.bouton.set_label("J'ai confiance, ajouter" if n < 2 else f"J'ai confiance, ajouter les {n}")

    def _montrer(self, r):
        _vider(self.fiche)
        f = r["fiche"]
        self.fiche.append(_etiquette(f.titre, "title-2"))
        if f.erreur:
            self.fiche.append(_etiquette(f.erreur, "error"))
            return
        details = [modules.UN_GENRE[f.genre], f"de {f.auteur}" if f.auteur else "sans nom d'auteur", f"version {f.version}" if f.version else ""]
        self.fiche.append(_etiquette(" · ".join(filter(None, details)), "dim-label"))
        if f.aide:
            self.fiche.append(_etiquette(f.aide))
        self.fiche.append(_etiquette("Ce que l'on voit dans son code", "heading", margin_top=6))
        vus, illisibles = [], []
        for nom in r["fichiers"]:
            if nom.endswith(".py"):
                try:
                    vus += [(phrase, nom, ligne) for phrase, ligne in modules.signes(modules.lire_fichier(modules._dans(r["chemin"], nom)))]
                except modules.ModuleErreur:
                    illisibles.append(nom)
            elif os.path.splitext(nom)[1].lower() not in (".txt", ".md", ".csv", ".json", ".svg", ".png", ".jpg", ".ui", ".css"):
                illisibles.append(nom)
        points = [f"{phrase} ({nom}, ligne {ligne})" for phrase, nom, ligne in vus] + [f"Contient un fichier que l'on ne peut pas lire ici : {nom}" for nom in illisibles]
        for p in points:
            ligne = Gtk.Box(spacing=8)
            ligne.append(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"], valign=Gtk.Align.START))
            ligne.append(_etiquette(p))
            self.fiche.append(ligne)
        if not points:
            self.fiche.append(_etiquette("Rien ne montre un accès à vos fichiers, à internet ou à d'autres programmes."))
        self.fiche.append(_etiquette("Cette lecture automatique aide à repérer l'essentiel, mais un code malveillant peut lui échapper.", "dim-label", "caption"))
        cible = modules.place(r["chemin"])
        if os.path.normpath(r["chemin"]) != os.path.normpath(cible) and os.path.exists(cible):
            try:
                pareil = modules.empreinte(cible) == r["empreinte"]
            except modules.ModuleErreur:
                pareil = False
            if os.path.basename(cible) in config.lire("modules_retires"):
                texte = "Vous aviez retiré ce module : l'ajouter le remet dans votre menu." if pareil else "Vous aviez retiré ce module. L'ajouter le remet dans votre menu et remplace l'ancien fichier, gardé dans le dossier des modules."
            else:
                texte = "Ce module est déjà dans votre menu, avec le même contenu." if pareil else "Remplace la version qui est déjà dans votre menu. Les travaux déjà faits gardent l'ancienne."
            self.fiche.append(_etiquette(texte, "accent"))
        vue = _vue_code()

        def lire(nom):
            try:
                vue.get_buffer().set_text(modules.lire_fichier(modules._dans(r["chemin"], nom)))
            except modules.ModuleErreur as e:
                vue.get_buffer().set_text(f"# {e}\n")

        tete = Gtk.Box(spacing=9, margin_top=6)
        tete.append(_etiquette("Son code", "heading", hexpand=True))
        if len(r["fichiers"]) > 1:
            ordre = sorted(r["fichiers"], key=lambda n: (n != modules.PRINCIPAL, not n.endswith(".py"), n))
            choix = deroulant([(n, n) for n in ordre], None, lambda: lire(choix.valeur()))
            tete.append(choix)
            lire(ordre[0])
        else:
            lire(r["fichiers"][0])
        self.fiche.append(tete)
        self.fiche.append(Gtk.ScrolledWindow(child=vue, vexpand=True, overlay_scrolling=False, css_classes=["card"], min_content_height=zoom.px(160)))

    def valider(self):
        faits = 0
        for r in [r for r in self.recus if r["garder"]]:
            try:
                if os.path.normpath(r["chemin"]) == os.path.normpath(modules.place(r["chemin"])):
                    if modules.empreinte(r["chemin"]) != r["empreinte"]:
                        raise modules.ModuleErreur("Ce module a changé pendant que vous le lisiez : rouvrez-le")
                    modules.autoriser(r["chemin"])
                else:
                    modules.installer(r["chemin"], r["empreinte"])
                faits += 1
            except (modules.ModuleErreur, OSError) as e:
                self.dire(f"{r['fiche'].titre} : {e}", True)
                self.menu.relire()
                return
        self.menu.relire()
        ensuite, fenetre = self.ensuite, self.menu.fenetre
        self.close()
        if ensuite:
            ensuite()
        else:
            fenetre.dire("Module ajouté au menu « Modules »" if faits == 1 else f"{faits} modules ajoutés au menu « Modules »")

    def _fermeture(self, *a):
        if self.finir:
            self.finir()
            self.finir = None
        return super()._fermeture(*a)


# --- Transformer ou modifier --------------------------------------------------------


class FenetreTransformer(_Fenetre):
    """Un script Python à gauche en réglages simples, à droite le module obtenu.

    Le texte du module reste la référence : si le fichier a déjà une fonction, on peut aussi le modifier à droite.
    """

    def __init__(self, menu, chemin=None, fiche: modules.Fiche | None = None):
        super().__init__("Modifier un module" if fiche else "Transformer un script Python", 1180, 780, "module_transformer", "Enregistrer")
        self.menu, self.installee, self.analyse = menu, fiche, None
        self._attente, self._auto = 0, False
        self.pages = Gtk.Stack()
        self.pages.add_named(self._page_choix(), "choix")
        self.pages.add_named(self._page_reglages(), "reglages")
        self.vue.set_content(self.pages)
        if fiche:
            self._charger(modules.lire_fichier(modules.principal(fiche.chemin)))
        elif chemin:
            self._ouvrir(chemin)

    def _page_choix(self):
        corps = _corps()
        corps.append(bandeau(ICONE, "Un script qui ouvre un fichier, le travaille et affiche ou enregistre le résultat devient une action du menu. Il s'appliquera à la table ouverte, sans changer le script d'origine."))
        b = Gtk.Button(label="Choisir un fichier .py", css_classes=["pill", "suggested-action"], halign=Gtk.Align.CENTER, margin_top=6)
        b.connect("clicked", lambda *_: self._choisir())
        corps.append(b)
        corps.append(_etiquette("Ou collez le script ici :", "heading", margin_top=6))
        self.colle = _vue_code(True)
        corps.append(Gtk.ScrolledWindow(child=self.colle, vexpand=True, overlay_scrolling=False, css_classes=["card"], min_content_height=zoom.px(220)))
        suite = Gtk.Button(label="Continuer", halign=Gtk.Align.END, sensitive=False)
        suite.connect("clicked", lambda *_: self._charger(_contenu(self.colle)))
        self.colle.get_buffer().connect("changed", lambda t: suite.set_sensitive(t.get_char_count() > 0))
        corps.append(suite)
        return corps

    def _page_reglages(self):
        self.titre = Adw.EntryRow(title="Nom dans le menu")
        self.aide = Adw.EntryRow(title="À quoi il sert, en une phrase")
        self.auteur = Adw.EntryRow(title="Auteur, pour ceux qui le recevront")
        groupe = _liste()
        for w in (self.titre, self.aide, self.auteur):
            w.connect("changed", lambda *_: self._reglage_change())
            groupe.append(w)
        self.gauche = _corps()
        self.notes = _etiquette("", "dim-label", visible=False)
        self.gauche.append(self.notes)
        self.gauche.append(groupe)
        self.suite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.gauche.append(self.suite)
        self.code = _vue_code()
        self.code.get_buffer().connect("changed", lambda *_: self._code_change())
        self.titre_code = _etiquette("Le module obtenu", "heading", margin_start=12, margin_top=12, margin_bottom=6)
        droite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        droite.append(self.titre_code)
        droite.append(Gtk.ScrolledWindow(child=self.code, vexpand=True, overlay_scrolling=False))
        return Gtk.Paned(start_child=_defilant(self.gauche, width_request=zoom.px(420)), end_child=droite, position=560, shrink_start_child=False, shrink_end_child=False)

    def _choisir(self):
        filtre = Gtk.FileFilter(name="Scripts Python")
        filtre.add_suffix("py")
        filtres = Gio.ListStore(item_type=Gtk.FileFilter)
        filtres.append(filtre)

        def choisi(d, res):
            try:
                self._ouvrir(d.open_finish(res).get_path())
            except GLib.Error:
                pass

        Gtk.FileDialog(title="Script à transformer", filters=filtres).open(self, None, choisi)

    def _ouvrir(self, chemin):
        try:
            texte = modules.lire_fichier(chemin)
        except modules.ModuleErreur as e:
            self.dire(str(e), True)
            return
        self._charger(texte, os.path.splitext(os.path.basename(chemin))[0])

    def _charger(self, texte, nom=""):
        """Première lecture du script : tout ce qui peut être deviné est proposé."""
        try:
            self._lire(texte)
        except modules.ModuleErreur as e:
            self.dire(str(e), True)
            return
        a = self.analyse
        self._auto = True
        self.titre.set_text(a.titre if a.titre and a.titre != "Module" else modules._joli(nom) if nom else a.titre)
        self.aide.set_text(a.aide)
        self.auteur.set_text(str(modules.declaration(texte).get("auteur", "")) if self.installee or modules._declaration(modules.analyser(texte).body) else "")
        self._auto = False
        self.pages.set_visible_child_name("reglages")
        self._construire_suite()
        self._produire()

    def _lire(self, texte):
        if self.installee and self.installee.genre != modules.SCRIPT:
            f = modules.lire_texte(texte, self.installee.ident)
            if f.genre != self.installee.genre:
                raise modules.ModuleErreur("Le genre d'un module ne change pas")
            self.analyse = transformer.Analyse(texte, "libre", titre=f.titre, aide=f.aide)
        else:
            self.analyse = transformer.analyser_script(texte)
        libre = self.analyse.mode != "script"
        self.code.set_editable(libre)
        self.titre_code.set_label("Le code du module, que vous pouvez modifier" if libre else "Le module obtenu")
        self.notes.set_label(transformer.resume(self.analyse))
        self.notes.set_visible(bool(self.analyse.notes))

    def _construire_suite(self):
        _vider(self.suite)
        a = self.analyse
        if a.mode == "libre":
            return
        self.suite.append(_etiquette("Résultat", "heading"))
        groupe = _liste()
        if a.mode == "fonction" and len(a.fonctions) > 1:
            groupe.append(self._ligne("Fonction qui reçoit la table", deroulant([(x, x) for x in a.fonctions], a.resultat, lambda: self._autre_fonction(choix.valeur()))))
            choix = groupe.get_row_at_index(0).choix
        elif a.mode == "script" and len(a.resultats) > 1:
            groupe.append(self._ligne("Table à garder à la fin", deroulant([(x, x) for x in a.resultats], a.resultat, lambda: self._resultat(choix.valeur()))))
            choix = groupe.get_row_at_index(0).choix
        nouvelle = Adw.SwitchRow(title="Mettre le résultat dans une nouvelle table", subtitle="Sinon, il complète la table ouverte", active=a.nouvelle)
        nouvelle.connect("notify::active", lambda w, _p: self._nouvelle(w.get_active()))
        groupe.append(nouvelle)
        self.suite.append(groupe)
        self.suite.append(_etiquette("Réglages", "heading", margin_top=6))
        if not a.propositions:
            self.suite.append(_etiquette("Ce script n'a aucun réglage : il s'appliquera tel quel.", "dim-label"))
            return
        self.suite.append(_etiquette("Ils seront demandés à chaque utilisation. Donnez-leur un nom clair." + ("" if a.mode == "fonction" else " Décochez ce qui ne change jamais."), "dim-label", "caption"))
        for p in a.propositions:
            self.suite.append(self._proposition(p, a.mode == "script"))

    @staticmethod
    def _ligne(titre, choix):
        choix.set_valign(Gtk.Align.CENTER)
        ligne = Adw.ActionRow(title=titre)
        ligne.add_suffix(choix)
        ligne.choix = choix
        return ligne

    def _proposition(self, p, cochable):
        ligne = Gtk.Box(spacing=8, css_classes=["card", "ligne-repetee"])
        nom = Gtk.Entry(text=p.titre, hexpand=True, width_chars=14)
        genre = deroulant(modules.GENRES_REGLAGES if p.genre in ("choix", "table") or p.origine == "parametre" else [g for g in modules.GENRES_REGLAGES if g[0] not in ("choix", "table")], p.genre, lambda: changer())
        defaut = modules.en_texte(p.genre, p.valeur)
        valeur = Gtk.Label(label="" if defaut in (None, "") or isinstance(defaut, bool) else str(defaut if not isinstance(defaut, list) else ", ".join(defaut)), css_classes=["dim-label", "caption"], ellipsize=3, width_chars=9, max_width_chars=12, xalign=1, tooltip_text="Valeur proposée au départ")

        def changer():
            p.titre, p.genre = nom.get_text(), genre.valeur()
            self._reglage_change()

        nom.connect("changed", lambda *_: changer())
        if cochable:
            coche = Gtk.CheckButton(active=p.garder, tooltip_text="En faire un réglage")

            def basculer(*_):
                p.garder = coche.get_active()
                for w in (nom, genre):
                    w.set_sensitive(p.garder)
                self._reglage_change()

            coche.connect("toggled", basculer)
            ligne.append(coche)
        for w in (nom, genre, valeur):
            ligne.append(w)
        return ligne

    def _autre_fonction(self, nom):
        transformer.choisir_fonction(self.analyse, nom)
        self._construire_suite()
        self._reglage_change()

    def _resultat(self, nom):
        self.analyse.resultat = nom
        self._reglage_change()

    def _nouvelle(self, oui):
        self.analyse.nouvelle = oui
        self._reglage_change()

    def _reglage_change(self):
        if not self._auto and self.analyse:
            self._produire()

    def _produire(self):
        """Réécrit le module d'après les réglages de gauche."""
        a, titre = self.analyse, self.titre.get_text().strip()
        try:
            if a.mode == "libre":
                d = modules.declaration(a.texte) | {"titre": titre, "aide": self.aide.get_text().strip(), "auteur": self.auteur.get_text().strip()}
                texte = modules.changer_fiche(a.texte, d)
            else:
                texte = transformer.construire(a, titre, self.aide.get_text().strip(), self.auteur.get_text().strip(), a.resultat, a.nouvelle, a.resultat if a.mode == "fonction" else "")
            if a.mode != "script":
                a.texte = texte
        except modules.ModuleErreur as e:
            self._juger(None, str(e))
            return
        self._auto = True
        self.code.get_buffer().set_text(texte)
        self._auto = False
        self._juger(texte)

    def _code_change(self):
        """Le texte est modifié à la main : les réglages de gauche suivent, un instant après."""
        if self._auto:
            return
        self.bouton.set_sensitive(False)
        if self._attente:
            GLib.source_remove(self._attente)

        def relire():
            self._attente = 0
            texte = _contenu(self.code)
            try:
                self._lire(texte)
            except modules.ModuleErreur as e:
                self._juger(None, str(e))
                return GLib.SOURCE_REMOVE
            d = modules.declaration(texte)
            self._auto = True
            for w, cle in ((self.titre, "titre"), (self.aide, "aide"), (self.auteur, "auteur")):
                if cle in d and w.get_text() != str(d[cle]):
                    w.set_text(str(d[cle]))
            self._auto = False
            self._construire_suite()
            self._juger(texte)
            return GLib.SOURCE_REMOVE

        self._attente = GLib.timeout_add(500, relire)

    def _juger(self, texte, erreur=""):
        """Le module peut-il servir ? Sinon, dire pourquoi."""
        if texte and not erreur:
            try:
                f = modules.lire_texte(texte, "module")
                if f.genre == modules.SCRIPT:
                    modules.emballer(texte, f, "mod_essai")
                if self.installee is None and f.genre != modules.SCRIPT:
                    raise modules.ModuleErreur("Ce fichier est déjà un module : ajoutez-le avec « Ajouter un module reçu… »")
                if not self.titre.get_text().strip():
                    raise modules.ModuleErreur("Donnez un nom au module")
            except modules.ModuleErreur as e:
                erreur = str(e)
        self.bouton.set_sensitive(not erreur)
        if erreur:
            self.dire(erreur, True)
            return
        vus = modules.signes(texte)
        self.dire(" · ".join(f"{p} (ligne {n})" for p, n in vus) if vus and self.installee is None else "")

    def valider(self):
        if self._attente:
            return
        texte = _contenu(self.code)
        try:
            if self.installee:
                f = self.installee
                if f.genre == modules.COMPLET:
                    if not modules.autorise(f):
                        raise modules.ModuleErreur("Ce module a changé sur le disque : fermez cette fenêtre et relisez-le")
                    with open(modules.principal(f.chemin), "w", encoding="utf-8", newline="\n") as sortie:
                        sortie.write(texte)
                    modules.autoriser(f.chemin)
                    cible = f.chemin
                else:
                    cible = modules.enregistrer(texte, os.path.splitext(os.path.basename(f.chemin))[0])
            else:
                pris = {os.path.splitext(x)[0] for x in os.listdir(modules.dossier())}
                cible = modules.enregistrer(texte, nom_libre(identifiant(self.titre.get_text()), pris))
        except (modules.ModuleErreur, OSError) as e:
            self.dire(str(e), True)
            return
        menu, neuf = self.menu, self.installee is None
        menu.relire()
        self.close()
        if neuf and menu.fenetre.table in menu.fenetre.tables:
            menu._utiliser_nom(os.path.basename(cible))  # l'essayer tout de suite : la fenêtre de réglages vérifie le calcul
        menu.fenetre.dire("Module ajouté au menu « Modules »" if neuf else "Module modifié. Les travaux déjà faits gardent l'ancienne version")

    def _fermeture(self, *a):
        if self._attente:
            GLib.source_remove(self._attente)
            self._attente = 0
        return super()._fermeture(*a)


# --- Modèles ---------------------------------------------------------------------------


class FenetreModele(_Fenetre):
    """Garder les étapes d'un onglet pour d'autres tables."""

    def __init__(self, menu, matiere, table, colonnes):
        super().__init__("Faire un modèle", 720, 700, "module_modele", "Enregistrer")
        self.menu, self.matiere, self.colonnes = menu, matiere, colonnes
        corps = _corps()
        corps.append(bandeau("view-list-bullet-symbolic", "Un modèle garde des étapes, sans aucune donnée. Posées sur une autre table, elles redeviennent des étapes ordinaires, que l'on peut modifier une à une."))
        groupe = _liste()
        self.titre = Adw.EntryRow(title="Nom dans le menu", text=f"Modèle de {table}")
        self.aide = Adw.EntryRow(title="À quoi il sert, en une phrase")
        self.auteur = Adw.EntryRow(title="Auteur, pour ceux qui le recevront")
        self.affichage = Adw.SwitchRow(title="Garder aussi l'affichage", subtitle="Formats, champs masqués ou figés", active=True)
        for w in (self.titre, self.aide, self.auteur, self.affichage):
            groupe.append(w)
        corps.append(groupe)
        elements = [(i, f"{i + 1}. {e.titre}", e.detail if len(e.detail) < 44 else e.detail[:43] + "…") for i, e in enumerate(matiere.etapes)]
        self.etapes = ListeCoches("Étapes à garder", elements, [i for i, *_ in elements], self._verifier)
        for _, _, rang in self.etapes.lignes.values():
            rang.set_visible(False)  # l'ordre reste celui du travail, pas celui des clics
        corps.append(self.etapes)
        self.vue.set_content(_defilant(corps))
        self.titre.connect("changed", lambda *_: self._verifier())
        self.affichage.connect("notify::active", lambda *_: self._verifier())
        self._verifier()

    def _texte(self):
        if not self.titre.get_text().strip():
            raise modules.ModuleErreur("Donnez un nom au modèle")
        return modeles.ecrire(
            self.matiere, self.etapes.valeur(), self.affichage.get_active(), self.colonnes,
            self.titre.get_text().strip(), self.aide.get_text().strip(), self.auteur.get_text().strip(),
        )

    def _verifier(self):
        try:
            f = modules.lire_texte(self._texte(), "modele")
        except modules.ModuleErreur as e:
            self.bouton.set_sensitive(False)
            self.dire(str(e), True)
            return
        self.bouton.set_sensitive(True)
        suite = f" Il se sert aussi de la table {', '.join(f.tables)}, qui devra être ouverte." if f.tables else ""
        self.dire((f"Champs nécessaires : {', '.join(f.champs)}." if f.champs else "Ce modèle va avec n'importe quelle table.") + suite)

    def valider(self):
        pris = {os.path.splitext(x)[0] for x in os.listdir(modules.dossier())}
        try:
            modules.enregistrer(self._texte(), nom_libre(identifiant(self.titre.get_text()), pris))
        except (modules.ModuleErreur, OSError) as e:
            self.dire(str(e), True)
            return
        self.menu.relire()
        self.close()
        self.menu.fenetre.dire("Modèle ajouté au menu « Modules »")


class FenetreCorrespondance(_Fenetre):
    """Dire quels champs de la table jouent le rôle de ceux que le modèle attend."""

    def __init__(self, fiche, table, colonnes, manquent, faire):
        super().__init__(fiche.titre, 640, 520, "module_correspondance", "Appliquer")
        self.faire, self.listes = faire, {}
        corps = _corps()
        corps.append(bandeau("view-list-bullet-symbolic", fiche.aide or "Ajoute les étapes de ce modèle à la table"))
        corps.append(_etiquette(f"Les champs de « {table} » ne portent pas les noms attendus. Vérifiez les correspondances : ils seront renommés par une première étape.", "dim-label"))
        groupe = _liste()
        libres = [(c, t) for c, t in colonnes if c not in fiche.champs]
        for attendu, propose in manquent.items():
            choix = deroulant([("", "(à choisir)"), *((c, c) for c, _ in libres)], propose, self._verifier, {c: libelle_type(t) for c, t in libres})
            choix.set_valign(Gtk.Align.CENTER)
            ligne = Adw.ActionRow(title=GLib.markup_escape_text(attendu), subtitle=libelle_type(fiche.champs[attendu]))
            ligne.add_suffix(choix)
            self.listes[attendu] = choix
            groupe.append(ligne)
        corps.append(groupe)
        self.vue.set_content(_defilant(corps))
        self._verifier()

    def _verifier(self):
        choisis = [w.valeur() for w in self.listes.values()]
        double = next((c for c in choisis if c and choisis.count(c) > 1), None)
        self.bouton.set_sensitive(all(choisis) and not double)
        self.dire(f"« {double} » est choisi deux fois" if double else "" if all(choisis) else "Choisissez un champ pour chaque ligne", bool(double))

    def valider(self):
        noms = {w.valeur(): attendu for attendu, w in self.listes.items()}
        self.close()
        self.faire(noms)


# --- Gérer et partager --------------------------------------------------------------------


class FenetreGerer(_Fenetre):
    def __init__(self, menu):
        super().__init__("Gérer et partager les modules", 820, 680, "module_gerer")
        self.menu = menu
        ouvrir = Gtk.Button(label="Ouvrir le dossier", tooltip_text="Un module déposé dans ce dossier apparaît aussi dans le menu")
        ouvrir.connect("clicked", lambda *_: Gtk.FileLauncher.new(Gio.File.new_for_path(modules.dossier())).launch(self, None, None))
        self.barre.pack_end(ouvrir)
        self.corps = _corps()
        self.toasts = Adw.ToastOverlay(child=_defilant(self.corps))
        self.vue.set_content(self.toasts)
        self._remplir()

    def _remplir(self):
        self.menu.relire()
        _vider(self.corps)
        self.corps.append(bandeau("emblem-shared-symbolic", "« Partager » crée un fichier à envoyer. La personne l'ajoute avec « Modules », puis « Ajouter un module reçu… », ou le glisse dans la fenêtre."))
        for genre, titre in modules.GENRES.items():
            self.corps.append(_etiquette(titre, "heading"))
            siens = [f for f in self.menu.fiches if f.genre == genre]
            if not siens:
                self.corps.append(_etiquette(f"Aucun pour l'instant. {modules.EXPLICATIONS[genre]}.", "dim-label"))
                continue
            groupe = _liste()
            for f in siens:
                groupe.append(self._ligne(f))
            self.corps.append(groupe)
        if retires := modules.installes(retires=True):
            self.corps.append(_etiquette("Retirés de l'application", "heading"))
            self.corps.append(_etiquette("Leurs fichiers sont toujours dans le dossier des modules.", "dim-label"))
            groupe = _liste()
            for f in retires:
                groupe.append(self._ligne(f, True))
            self.corps.append(groupe)

    def _ligne(self, f, retire=False):
        accord = not retire and self.menu.accords[f.chemin]
        ligne = Adw.ActionRow(title=GLib.markup_escape_text(f.titre), subtitle=GLib.markup_escape_text(f.erreur or " · ".join(filter(None, (f.aide, f.auteur)))), subtitle_lines=3)

        def bouton(icone, aide, faire):
            b = Gtk.Button(icon_name=icone, tooltip_text=aide, css_classes=["flat"], valign=Gtk.Align.CENTER)
            b.update_property([Gtk.AccessibleProperty.LABEL], [f"{aide} : {f.titre}"])
            b.connect("clicked", lambda *_: faire(f))
            ligne.add_suffix(b)

        if retire:
            ligne.set_subtitle(modules.UN_GENRE[f.genre])
            b = Gtk.Button(label="Remettre", valign=Gtk.Align.CENTER, tooltip_text="Le remettre dans le menu")
            b.connect("clicked", lambda *_: (modules.remettre(f.chemin), self._remplir()))
            ligne.add_suffix(b)
            bouton("user-trash-symbolic", "Supprimer le fichier…", lambda f: self._retirer(f, True))
            return ligne
        if not accord and not f.erreur:
            b = Gtk.Button(label="Vérifier", valign=Gtk.Align.CENTER, tooltip_text="Lire son code avant de l'accepter")
            b.connect("clicked", lambda *_: (self.close(), self.menu.recevoir([f.chemin])))
            ligne.add_suffix(b)
        if accord:
            bouton("document-edit-symbolic", "Modifier", self._modifier)
            partager = Gtk.Button(label="Partager", valign=Gtk.Align.CENTER)
            partager.connect("clicked", lambda *_: self._partager(f))
            ligne.add_suffix(partager)
        bouton("user-trash-symbolic", "Retirer ou supprimer…", self._retirer)
        return ligne

    def _dire(self, texte):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(texte)))

    def _modifier(self, f):
        self.close()
        FenetreTransformer(self.menu, fiche=f).ouvrir_sur(self.menu.fenetre)

    def _partager(self, f):
        nom = os.path.basename(f.chemin) if f.genre != modules.COMPLET else os.path.basename(f.chemin) + ".zip"

        def choisi(d, res):
            try:
                chemin = d.save_finish(res).get_path()
            except GLib.Error:
                return
            try:
                modules.partager(f, chemin)
                self._dire(f"{os.path.basename(chemin)} est prêt à envoyer")
            except (modules.ModuleErreur, OSError) as e:
                self._dire(str(e))

        Gtk.FileDialog(title="Partager ce module", initial_name=nom).save(self, None, choisi)

    def _retirer(self, f, retire=False):
        """Retirer de l'application, ou supprimer aussi le fichier. `retire` : il n'est déjà plus dans l'application."""
        quoi = "Son dossier" if f.genre == modules.COMPLET else "Son fichier"
        if retire:
            d = Adw.AlertDialog(heading=f"Supprimer « {f.titre} » ?", body=f"{quoi} ira dans la corbeille de l'ordinateur.")
        else:
            d = Adw.AlertDialog(heading=f"Retirer « {f.titre} » ?", body=f"{quoi} peut rester sur l'ordinateur, pour remettre le module plus tard, ou aller dans la corbeille. Les étapes déjà faites restent.")
        d.add_response("non", "Annuler")
        if not retire:
            d.add_response("retirer", "Retirer de l'application")
        d.add_response("supprimer", "Supprimer le fichier" if retire else "Supprimer aussi le fichier")
        d.set_response_appearance("supprimer", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_close_response("non")
        d.set_default_response("non" if retire else "retirer")
        d.connect("response", lambda _d, r: r != "non" and self._faire_retrait(f, r == "supprimer"))
        d.present(self)

    def _faire_retrait(self, f, supprimer):
        modules.retirer(f.chemin)
        if supprimer:
            try:
                Gio.File.new_for_path(f.chemin).trash(None)
                modules.remettre(f.chemin)  # le fichier n'est plus là : il n'y a plus rien à cacher
                self._dire(f"« {f.titre} » est dans la corbeille")
            except GLib.Error:
                self._dire("Pas de corbeille ici : le module est retiré, mais son fichier reste dans le dossier")
        self._remplir()
