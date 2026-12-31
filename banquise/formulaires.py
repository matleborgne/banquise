"""Dialogues construits à partir du catalogue d'opérations."""

from __future__ import annotations

import re
from datetime import date

from gi.repository import Adw, GLib, Gtk

from . import conversion
from .affichage import cellule, nombre, numerique
from .formule import FONCTIONS, FormuleErreur, crochets
from .operations import OPERATIONS, Champ, Operation, SaisieErreur, libelle_type, paire_probable
from .outils import FenetreOutil, barre_choix
from .script import AIDES

COMPARATEURS = [
    ("=", "est égal à"), ("<>", "est différent de"), (">", "est supérieur à"), (">=", "est au moins"),
    ("<", "est inférieur à"), ("<=", "est au plus"), ("contient", "contient"), ("commence", "commence par"),
    ("vide", "est vide"), ("nonvide", "n'est pas vide"),
]


AGREGATS = re.compile(r"\.(over|sum|mean|median|min|max|std|var|count|n_unique|rank|cum_sum|shift)\(|int_range")


def condition(colonne: str, dtype: str, comparateur: str, saisie: str) -> str:
    """Condition simple écrite comme une formule."""
    from .formule import valeur

    c = crochets(colonne)
    if comparateur == "vide":
        return f"ESTVIDE({c})"
    if comparateur == "nonvide":
        return f"NON(ESTVIDE({c}))"
    saisie = saisie.strip()
    if comparateur in ("contient", "commence"):
        return f"{'CONTIENT' if comparateur == 'contient' else 'COMMENCE.PAR'}({c}; {valeur(saisie, 'String')})"
    genre = libelle_type(dtype)
    if genre in ("entier", "décimal"):
        n = re.sub(r"\s", "", saisie).replace(".", ",")
        if not re.fullmatch(r"-?\d+(,\d+)?", n):
            raise SaisieErreur(f"« {saisie} » n'est pas un nombre")
        v = n
    elif genre in ("date", "date et heure"):
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", saisie)
        if not m:
            raise SaisieErreur("Écrivez la date sous la forme jj/mm/aaaa")
        v = f"DATE({m[3]}; {int(m[2])}; {int(m[1])})"
    elif genre == "vrai/faux":
        v = "VRAI" if saisie.lower() in ("vrai", "oui", "true", "1") else "FAUX"
    else:
        v = valeur(saisie, "String")
    return f"{c} {comparateur} {v}"


def _combo(titre, choix, defaut=None, rappel=None):
    """ComboRow dont `valeur()` rend la clé du choix."""
    ligne = Adw.ComboRow(title=titre, model=Gtk.StringList.new([c[1] for c in choix]))
    if len(choix) > 8:
        ligne.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        ligne.set_enable_search(True)
        ligne.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
    cles = [c[0] for c in choix]
    if defaut in cles:
        ligne.set_selected(cles.index(defaut))
    ligne.valeur = lambda: cles[ligne.get_selected()] if cles and ligne.get_selected() < len(cles) else ""
    if rappel:
        ligne.connect("notify::selected", lambda *_: rappel())
    return ligne


class ListeCoches(Gtk.Box):
    """Cases à cocher, dont l'ordre de sélection est conservé."""

    def __init__(self, titre, elements, choisis, rappel, optionnel=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self.rappel, self.choisis, self.lignes = rappel, [], {}
        tete = Gtk.Box(spacing=6)
        tete.append(Gtk.Label(label=titre, xalign=0, hexpand=True, wrap=True, css_classes=["heading"]))
        if len(elements) > 1 and not optionnel:
            tout = Gtk.Button(label="Tout", css_classes=["flat"])
            tout.connect("clicked", lambda *_: self._tout())
            tete.append(tout)
        self.append(tete)
        self.liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list", "dense"], valign=Gtk.Align.START)
        if len(elements) > 10:
            recherche = Gtk.SearchEntry(placeholder_text="Rechercher")
            recherche.connect("search-changed", lambda e: self._filtrer(e.get_text().lower()))
            self.append(recherche)
        defilement = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=min(len(elements) * 42 + 2, 336), child=self.liste, vexpand=True, overlay_scrolling=False
        )
        self.append(defilement)
        for cle, libelle, detail in elements:
            coche = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            ligne = Adw.ActionRow(title=GLib.markup_escape_text(libelle), activatable_widget=coche)
            ligne.add_prefix(coche)
            ligne.add_suffix(Gtk.Label(label=detail, css_classes=["dim-label", "caption"]))
            rang = Gtk.Label(css_classes=["dim-label", "numeric"])
            ligne.add_suffix(rang)
            self.lignes[cle] = (ligne, coche, rang)
            self.liste.append(ligne)
        for c in choisis or []:
            if c in self.lignes:
                self.choisis.append(c)
                self.lignes[c][1].set_active(True)
        for cle, (_, coche, _r) in self.lignes.items():
            coche.connect("toggled", self._bascule, cle)
        self._rangs()

    def _filtrer(self, texte):
        for ligne, _, _ in self.lignes.values():
            ligne.set_visible(texte in ligne.get_title().lower())

    def _tout(self):
        actif = len(self.choisis) < len(self.lignes)
        for _, coche, _ in self.lignes.values():
            coche.set_active(actif)

    def _bascule(self, coche, cle):
        if coche.get_active():
            self.choisis.append(cle)
        else:
            self.choisis.remove(cle)
        self._rangs()
        self.rappel()

    def _rangs(self):
        for cle, (_, _, rang) in self.lignes.items():
            rang.set_label(str(self.choisis.index(cle) + 1) if cle in self.choisis else "")

    def valeur(self):
        return list(self.choisis)


def menu_recherche(titre, elements, action):
    """Bouton qui ouvre une liste à filtrer ; `action` reçoit l'élément choisi."""
    bouton = Gtk.MenuButton(label=titre)
    liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
    recherche = Gtk.SearchEntry(placeholder_text="Rechercher")
    boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    boite.append(recherche)
    boite.append(Gtk.ScrolledWindow(child=liste, min_content_height=440, min_content_width=460, hscrollbar_policy=Gtk.PolicyType.NEVER))
    popover = Gtk.Popover(child=boite)
    bouton.set_popover(popover)
    for element in elements:
        contenu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        contenu.append(Gtk.Label(label=element[0], xalign=0, ellipsize=3))
        contenu.append(Gtk.Label(label=element[1], xalign=0, wrap=True, css_classes=["dim-label", "caption"]))
        ligne = Gtk.ListBoxRow(child=contenu)
        ligne.element = element
        liste.append(ligne)

    def choisir(_, ligne):
        popover.popdown()
        action(ligne.element)

    liste.connect("row-activated", choisir)
    liste.set_filter_func(lambda ligne: recherche.get_text().lower() in " ".join(ligne.element[:2]).lower())
    recherche.connect("search-changed", lambda *_: liste.invalidate_filter())
    return bouton


def fiches_fonctions():
    """(usage, explication, nom) de chaque fonction, sans les synonymes."""
    fonctions = {id(f): (n, f) for n, f in reversed(FONCTIONS.items())}
    return [(f.usage, f.aide, n) for n, f in sorted(fonctions.values(), key=lambda x: x[1].usage)]


class SaisieFormule(Gtk.Box):
    """Champ de formule, avec insertion de colonnes, de fonctions et de conditions."""

    def __init__(self, champ: Champ, colonnes, valeur, rappel, conditions=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.rappel, self.colonnes = rappel, colonnes
        self.append(Gtk.Label(label=champ.titre, xalign=0, css_classes=["heading"]))
        if conditions:
            self.append(self._conditions())
        self.entree = Gtk.Entry(text=valeur or "", placeholder_text=champ.aide, css_classes=["monospace"], activates_default=True)
        self.entree.connect("changed", lambda *_: rappel())
        self.append(self.entree)
        # La table est cachée par le dialogue : ses titres restent cliquables ici.
        titres = Adw.WrapBox(child_spacing=4, line_spacing=4)
        for c, t in colonnes[:200]:
            b = Gtk.Button(child=Gtk.Label(label=c, ellipsize=3, max_width_chars=24), css_classes=["titre-colonne"], tooltip_text=f"Insérer {crochets(c)} ({libelle_type(t)})", focus_on_click=False)
            b.connect("clicked", lambda _b, c=c: self._inserer_colonne((c,)))
            titres.append(b)
        self.append(Gtk.ScrolledWindow(child=titres, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=190, overlay_scrolling=False))
        boutons = Gtk.Box(spacing=6)
        boutons.append(menu_recherche("Colonnes", [(c, libelle_type(t), None) for c, t in colonnes], self._inserer_colonne))
        boutons.append(menu_recherche("Fonctions", fiches_fonctions(), self._inserer_fonction))
        self.append(boutons)

    def _conditions(self):
        """Ligne « colonne, comparaison, valeur » qui complète la formule."""
        colonnes = Gtk.DropDown.new_from_strings([c for c, _ in self.colonnes])
        colonnes.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        colonnes.set_enable_search(len(self.colonnes) > 8)
        comparaison = Gtk.DropDown.new_from_strings([x[1] for x in COMPARATEURS])
        saisie = Gtk.Entry(placeholder_text="valeur", hexpand=True)
        ajouter = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Ajouter cette condition")
        self.condition = (colonnes, comparaison, saisie)
        self.erreur_condition = Gtk.Label(xalign=0, visible=False, wrap=True, css_classes=["error", "caption"])

        def valider(*_):
            try:
                c = condition(*self.colonnes[colonnes.get_selected()], COMPARATEURS[comparaison.get_selected()][0], saisie.get_text())
            except (SaisieErreur, FormuleErreur) as e:
                self.erreur_condition.set_label(str(e))
                self.erreur_condition.set_visible(True)
                return
            self.erreur_condition.set_visible(False)
            avant = self.entree.get_text().strip()
            if avant.startswith("ET(") and avant.endswith(")") and _un_seul_appel(avant):
                self.entree.set_text(f"{avant[:-1]}; {c})")
            else:
                self.entree.set_text(f"ET({avant}; {c})" if avant else c)
            saisie.set_text("")

        ajouter.connect("clicked", valider)
        saisie.connect("activate", valider)
        comparaison.connect("notify::selected", lambda *_: saisie.set_sensitive("vide" not in COMPARATEURS[comparaison.get_selected()][0]))
        ligne = Gtk.Box(spacing=6)
        for w in (colonnes, comparaison, saisie, ajouter):
            ligne.append(w)
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        boite.append(ligne)
        boite.append(self.erreur_condition)
        return boite

    def _inserer(self, texte, recul=0):
        position = self.entree.get_position()
        self.entree.get_buffer().insert_text(position, texte, -1)
        self.entree.grab_focus_without_selecting()
        self.entree.set_position(position + len(texte) - recul)

    def _inserer_colonne(self, element):
        self._inserer(crochets(element[0]))

    def _inserer_fonction(self, element):
        self._inserer(f"{element[2]}()", 1)

    def valeur(self):
        return self.entree.get_text()


def _un_seul_appel(f: str) -> bool:
    """Vrai si la première parenthèse se referme à la toute fin."""
    niveau, texte = 0, False
    for i, c in enumerate(f):
        if c == '"':
            texte = not texte
        elif not texte and c in "()":
            niveau += 1 if c == "(" else -1
            if niveau == 0:
                return i == len(f) - 1
    return False


class FormatDate(Adw.EntryRow):
    """Format de date libre, avec les plus courants dans un menu."""

    def __init__(self, texte="", rappel=lambda: None):
        super().__init__(title="Format de la date", text=texte, activates_default=True)
        self.libre = not texte  # tant que l'utilisateur n'a rien écrit, le format proposé peut changer
        self._auto = False
        self.rappel = rappel
        self.connect("changed", self._change)
        self.liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
        self.liste.connect("row-activated", lambda _l, r: (self.set_text(r.modele), bulle.popdown()))
        for m in [*conversion.MODELES_DATE[:12], "JJ/MM/AAAA hh:mm", "AAAA-MM-JJ hh:mm:ss", conversion.NUMERO_EXCEL]:
            ligne = Gtk.ListBoxRow(child=Gtk.Label(label=m, xalign=0, margin_start=6, margin_end=6))
            ligne.modele = m
            self.liste.append(ligne)
        bulle = Gtk.Popover(child=Gtk.ScrolledWindow(child=self.liste, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=360))
        self.add_suffix(Gtk.MenuButton(icon_name="pan-down-symbolic", popover=bulle, css_classes=["flat"], valign=Gtk.Align.CENTER, tooltip_text="Formats courants"))

    def _change(self, *_):
        if not self._auto:
            self.libre = False
        self.rappel()

    def proposer(self, texte):
        self._auto = True
        self.set_text(texte)
        self._auto = False

    def valeur(self):
        return self.get_text().strip() if self.get_visible() else ""


class LignesRepetees(Gtk.Box):
    """Suite de petits groupes de champs, que l'on ajoute et retire."""

    def __init__(self, champ, fabrique, valeurs, rappel, sur_ajout=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.champ, self.fabrique, self.rappel, self.groupes = champ, fabrique, rappel, []
        self.sur_ajout = sur_ajout  # relie entre eux les champs d'une nouvelle ligne
        tete = Gtk.Box(spacing=6)
        tete.append(Gtk.Label(label=champ.titre, xalign=0, hexpand=True, css_classes=["heading"]))
        plus = Gtk.Button(icon_name="list-add-symbolic", css_classes=["flat"], tooltip_text="Ajouter une ligne")
        plus.connect("clicked", lambda *_: (self.ajouter({}), rappel()))
        tete.append(plus)
        self.append(tete)
        for v in valeurs or [{}]:
            self.ajouter(v)

    def ajouter(self, valeurs):
        liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        champs = {s.nom: self.fabrique(s, valeurs.get(s.nom, s.defaut)) for s in self.champ.sous}
        for w in champs.values():
            liste.append(w)
        boite = Gtk.Box(spacing=6)
        liste.set_hexpand(True)
        boite.append(liste)
        retirer = Gtk.Button(icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text="Retirer cette ligne")
        boite.append(retirer)
        groupe = (boite, champs)
        self.groupes.append(groupe)
        self.append(boite)
        if self.sur_ajout:
            self.sur_ajout(champs)

        def enlever(*_):
            self.groupes.remove(groupe)
            self.remove(boite)
            self.rappel()

        retirer.connect("clicked", enlever)

    def valeur(self):
        return [{nom: w.valeur() for nom, w in champs.items()} for _, champs in self.groupes]


class ValeursDistinctes(Gtk.Box):
    """Valeurs d'une colonne, lues dans les données à la demande."""

    def __init__(self, champ, demander, choisis, rappel):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self.champ, self.demander, self.rappel, self.initial = champ, demander, rappel, choisis or []
        self.liste = None
        self.message = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
        self.append(self.message)

    def charger(self, colonne):
        self.message.set_label("Recherche des valeurs…")
        self.message.set_visible(True)
        self.demander(colonne, self._recu)

    def _recu(self, r):
        if self.liste:
            self.remove(self.liste)
            self.liste = None
        if "echec" in r:
            self.message.set_label(r["echec"]["message"])
            return
        self.message.set_label("Seules les 200 valeurs les plus fréquentes sont proposées.")
        self.message.set_visible(r["tronque"])
        trouves = [(v, n) for v, n in zip(r["valeurs"], r["nombres"], strict=True) if isinstance(v, (str, int, bool))]
        trouves.sort(key=lambda x: str(x[0]))
        genre = r.get("type", "")
        if genre == "Date":
            trouves = [(date.fromisoformat(v), n) for v, n in trouves]
        elif genre.startswith(("Datetime", "Float", "Decimal")):
            trouves = []
            self.message.set_label("Convertissez d'abord cette colonne en texte, en entier ou en date.")
            self.message.set_visible(True)
        elements = [(v, cellule(str(v), genre) if genre == "Date" else cellule(v, "String"), f"{nombre(n)} lignes") for v, n in trouves]
        choisis = [v for v in self.initial if v in [e[0] for e in elements]] or ([e[0] for e in elements] if len(elements) <= 50 else [])
        self.initial = []
        self.liste = ListeCoches(self.champ.titre, elements, choisis, self.rappel)
        self.append(self.liste)
        self.rappel()

    def valeur(self):
        return self.liste.valeur() if self.liste else self.initial


class Formulaire(FenetreOutil):
    """Formulaire d'une opération, vérifié pendant la saisie.

    `verifier(code, rappel)` exécute l'étape proposée ; `valeurs(colonne, rappel)`
    donne les valeurs d'une colonne ; `valider(code)` enregistre l'étape.
    """

    def __init__(self, op: Operation, table: str, tables: dict, params: dict | None, cible: str | None, verifier, valeurs, valider, repetees=None, format_date=None):
        super().__init__(op.titre, 760, 560 if op.id == "correspondance" else 780 if len(op.champs) > 1 else 600, f"formulaire_{op.id}")
        self.op, self.table, self.tables = op, table, tables
        self.verifier, self.valeurs, self.valider = verifier, valeurs, valider
        self.repetees = repetees  # (table, référence, valeur, rappel) : références qui ont plusieurs valeurs
        self.format_date = format_date  # (colonne, rappel) : format deviné dans les données
        self.edition = cible is not None
        self.attente = 0
        self.tour = 0
        self._auto = False
        params = params or {}
        if op.id == "correspondance" and not params.get("autre"):
            # La table dont une référence ressemble le plus à celles de la nôtre.
            def commune(t):
                a, b = paire_probable(tables[table], tables[t], params.get("cle") or "")
                return a == b, -len(tables[t])

            params = params | {"autre": max((t for t in tables if t != table), key=commune, default="")}
        self.cle_connue = params.get("cle") or ""
        self.suffixe = (params.get("autre"), params["suffixe"]) if params.get("suffixe") else None
        self.widgets = {}
        corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        groupe = None
        for champ in op.champs:
            w = self._widget(champ, params.get(champ.nom, champ.defaut))
            self.widgets[champ.nom] = w
            if isinstance(w, Gtk.ListBoxRow):
                if groupe is None:
                    groupe = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
                    corps.append(groupe)
                groupe.append(w)
            else:
                groupe = None
                corps.append(w)
        self.nom_modifie = self.edition
        self.cible = Adw.EntryRow(title="Résultat dans la table", text=cible or table)
        self.cible.connect("changed", self._cible_modifiee)
        liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        liste.append(self.cible)
        corps.append(liste)
        if op.id == "correspondance":
            liste.set_visible(False)  # toujours dans la table elle-même
            self.widgets["cle"].set_title(f"La même référence dans « {table} »")
            self.nom_libre = not self.edition  # le nom proposé suit la valeur choisie
            self.cle_libre = not params.get("cle")
            self.notes = {}
            self._relier()
            if not self.edition:
                self._proposer_nom()

        self.etat = Gtk.Label(xalign=0, wrap=True, selectable=True, margin_top=10, margin_bottom=10, margin_start=18, margin_end=18)
        self.bouton = Gtk.Button(label="Modifier" if self.edition else "Appliquer", css_classes=["suggested-action"], sensitive=False)
        self.bouton.connect("clicked", self._appliquer)
        barre = barre_choix(self, self.bouton)
        vue = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=corps, hscrollbar_policy=Gtk.PolicyType.NEVER), bottom_bar_style=Adw.ToolbarStyle.RAISED)
        vue.add_top_bar(barre)
        vue.add_bottom_bar(self.etat)
        self.set_content(vue)
        self.set_default_widget(self.bouton)
        for champ in op.champs:
            if champ.genre == "valeurs":
                self._suivre_valeurs(champ)
            if champ.genre == "table":
                self.widgets[champ.nom].connect("notify::selected", lambda *_: self._autre_table() if op.id == "joindre" else self._autre_correspondance())
        self.connect("map", lambda *_: self._focus())
        self.changer()

    @property
    def formule(self) -> SaisieFormule | None:
        return next((w for w in self.widgets.values() if isinstance(w, SaisieFormule)), None)

    def _focus(self):
        for w in self.widgets.values():
            if isinstance(w, SaisieFormule):
                w.entree.grab_focus_without_selecting()
                return

    # -- construction --

    def _colonnes(self, champ):
        table = self.table
        if champ.source and champ.source in self.widgets and self.op.id in ("joindre", "correspondance"):
            table = self.widgets[champ.source].valeur()
        return self.tables.get(table, [])

    def _colonne_probable(self, champ):
        """Colonne proposée d'office : même nom des deux côtés d'une jointure, nombre pour un calcul."""
        colonnes = self._colonnes(champ)
        if self.op.id == "joindre":
            gauche, droite = ({c for c, _ in self.tables.get(t, [])} for t in (self.table, self.widgets["autre"].valeur()))
            communs = gauche & droite
            return next((c for c, _ in colonnes if c in communs), None)
        if self.op.id == "correspondance":
            cle, reference = paire_probable(self.tables.get(self.table, []), self._colonnes_de("autre"), self.cle_connue)
            if champ.nom == "valeur":
                return next((c for c, _ in colonnes if c != reference), None)
            return cle if champ.nom == "cle" else reference
        if self.op.id in ("regrouper", "vers_large") and champ.nom in ("colonne", "valeur") and champ.titre != "En colonnes":
            return next((c for c, t in colonnes if numerique(t)), None)
        return None

    def _widget(self, champ: Champ, valeur):
        r = self.changer
        g = champ.genre
        if g in ("texte", "nombre", "bool", "choix", "colonne", "table"):
            if g == "texte":
                w = Adw.EntryRow(title=champ.titre, text=str(valeur or ""), activates_default=True)
                w.valeur = w.get_text
                w.connect("changed", lambda *_: r())
            elif g == "nombre":
                w = Adw.SpinRow.new_with_range(1, 1e12, 1)
                w.set_title(champ.titre)
                w.set_value(float(valeur or 1))
                w.valeur = lambda: int(w.get_value())
                w.connect("notify::value", lambda *_: r())
            elif g == "bool":
                w = Adw.SwitchRow(title=champ.titre, active=bool(valeur))
                w.valeur = w.get_active
                w.connect("notify::active", lambda *_: r())
            elif g == "choix":
                w = _combo(champ.titre, champ.choix, valeur, r)
            elif g == "colonne":
                valeur = valeur or self._colonne_probable(champ)
                w = _combo(champ.titre, [(c, c) for c, _ in self._colonnes(champ)], valeur, r)
            else:
                w = _combo(champ.titre, [(t, t) for t in self.tables if t != self.table], valeur, r)
            return w
        if g == "colonnes":
            return ListeCoches(champ.titre, [(c, c, libelle_type(t)) for c, t in self._colonnes(champ)], valeur, r, champ.optionnel)
        if g == "tables":
            return ListeCoches(champ.titre, [(t, t, f"{len(c)} colonnes") for t, c in self.tables.items() if t != self.table], valeur, r)
        if g == "formule":
            return SaisieFormule(champ, self._colonnes(champ), valeur, r, conditions=self.op.id == "filtrer")
        if g == "lignes":
            return LignesRepetees(champ, self._widget, valeur, r, self._suivre_format if self.op.id == "convertir" else None)
        if g == "format_date":
            return FormatDate(valeur or "", r)
        if g == "valeurs":
            return ValeursDistinctes(champ, self.valeurs, valeur, r)
        raise NotImplementedError(g)

    def _suivre_format(self, champs):
        """Le format n'est demandé que s'il faut lire ou écrire une date, et il est deviné dans les données."""
        colonne, type_, w = champs["colonne"], champs["type"], champs["format"]

        def maj(*_):
            nom = colonne.valeur()
            origine = conversion.origine(dict(self.tables.get(self.table, [])).get(nom, ""))
            usage = conversion.usage_format(type_.valeur(), origine)
            w.set_visible(bool(usage))
            if usage == "ecrire":
                w.set_title("Écrire la date sous la forme")
                if w.libre:
                    w.proposer(conversion.format_propose(type_.valeur(), origine))
            elif usage == "lire":
                w.set_title("Format de la date")
                if w.libre:
                    w.proposer("")

                def recu(r):
                    if colonne.valeur() != nom or "echec" in r:
                        return
                    if r["exemples"]:
                        w.set_title(f"Format de la date, écrite {r['exemples'][0][:30]} dans la colonne")
                    if w.libre and r["format"] and conversion.usage_format(type_.valeur(), origine) == "lire":
                        w.proposer(r["format"])

                if self.format_date:
                    self.format_date(nom, recu)

        def autre_colonne(*_):
            w.libre = True
            maj()

        colonne.connect("notify::selected", autre_colonne)
        type_.connect("notify::selected", maj)
        maj()

    def _suivre_valeurs(self, champ):
        source, w = self.widgets[champ.source], self.widgets[champ.nom]
        source.connect("notify::selected", lambda *_: w.charger(source.valeur()))
        w.charger(source.valeur())

    def _autre_table(self):
        """La table jointe a changé : refaire la liste de ses colonnes."""
        ancien = self.widgets["cles"]
        parent, avant = ancien.get_parent(), ancien.get_prev_sibling()
        champ = next(c for c in self.op.champs if c.nom == "cles")
        nouveau = self._widget(champ, [{"gauche": x["gauche"]} for x in ancien.valeur()])
        parent.remove(ancien)
        parent.insert_child_after(nouveau, avant)
        self.widgets["cles"] = nouveau
        self.changer()

    # -- ramener une valeur --

    def _colonnes_de(self, champ):
        return self.tables.get(self.widgets[champ].valeur(), [])

    def _relier(self):
        """Le nom proposé suit la valeur, et une clé choisie à la main reste choisie."""
        self.widgets["valeur"].connect("notify::selected", lambda *_: self._proposer_nom())
        if not hasattr(self, "_reliees"):
            self._reliees = True
            self.widgets["nom"].connect("changed", lambda *_: None if self._auto else setattr(self, "nom_libre", False))
            self.widgets["cle"].connect("notify::selected", lambda *_: None if self._auto else setattr(self, "cle_libre", False))

    def _proposer_nom(self):
        if not self.nom_libre:
            return
        pris, nom = dict(self.tables[self.table]), self.widgets["valeur"].valeur()
        if nom in pris:
            nom = f"{nom}_{self.widgets['autre'].valeur()}"
        i = 2
        base = nom
        while nom in pris:
            nom, i = f"{base}_{i}", i + 1
        self._auto = True
        self.widgets["nom"].set_text(nom)
        self._auto = False

    def _autre_correspondance(self):
        """La table de correspondance a changé : proposer ses colonnes."""
        self.cle_connue = "" if self.cle_libre else self.widgets["cle"].valeur()
        for nom in ("reference", "valeur"):
            ancien = self.widgets[nom]
            champ = next(c for c in self.op.champs if c.nom == nom)
            groupe, place = ancien.get_parent(), ancien.get_index()
            groupe.remove(ancien)
            self.widgets[nom] = self._widget(champ, None)
            groupe.insert(self.widgets[nom], place)
        if self.cle_libre:
            cle = paire_probable(self.tables[self.table], self._colonnes_de("autre"))[0]
            noms = [c for c, _ in self.tables[self.table]]
            self._auto = True
            self.widgets["cle"].set_selected(noms.index(cle) if cle in noms else 0)
            self._auto = False
        self._relier()
        self._proposer_nom()
        self.changer()

    def _dire_correspondance(self, colonnes, r):
        """Montre le résultat, les lignes sans correspondance et les références ambiguës."""
        p = self.params()
        noms = [c[0] for c in colonnes]
        i, cle = noms.index(p["nom"].strip()), noms.index(p["cle"])
        lignes = r["apercu"]["lignes"] if r.get("apercu") else []
        trouvees = list(dict.fromkeys(cellule(x[i], colonnes[i][1])[:30] for x in lignes if x[i] is not None))[:5]
        perdues = [x for x in lignes if x[i] is None]
        textes = []
        if trouvees:
            textes.append(f"Résultat : {libelle_type(colonnes[i][1])}   " + "  ·  ".join(trouvees))
        if lignes and not trouvees:
            textes.append(f"Aucune correspondance dans les {len(lignes)} premières lignes : vérifiez les deux références.")
        elif perdues:
            exemples = list(dict.fromkeys(cellule(x[cle], colonnes[cle][1])[:30] or "(vide)" for x in perdues))[:3]
            s = "s" if len(perdues) > 1 else ""
            textes.append(f"{len(perdues)} ligne{s} sans valeur sur les {len(lignes)} premières, par exemple {', '.join(exemples)}. Ces cases resteront vides.")
        autre = (p["autre"], p["reference"], p["valeur"])

        def dire():
            n = self.notes.get(autre)
            note = f"Dans {p['autre']}, {n} référence{'s ont' if n > 1 else ' a'} plusieurs valeurs : la première est gardée." if n else ""
            self._dire("\n".join([*textes, *([note] if note else [])]))

        dire()
        if autre not in self.notes and self.repetees:
            tour = self.tour

            def recu(rep):
                self.notes[autre] = rep.get("nombre", 0)
                if tour == self.tour:
                    dire()

            self.repetees(*autre, recu)

    # -- vérification --

    def _cible_modifiee(self, *_):
        if self._auto:
            return
        self.nom_modifie = True
        self.changer()

    def params(self):
        return {nom: w.valeur() for nom, w in self.widgets.items()}

    def _params_complets(self):
        p = self.params()
        if self.op.id == "joindre" and self.suffixe and p["autre"] == self.suffixe[0]:
            return p | {"suffixe": self.suffixe[1]}
        if self.op.id == "convertir":
            return self.op.completer(p, self.tables.get(self.table, []))
        return self.op.completer(p, self.tables.get(self.table, []), self._colonnes_de("autre")) if self.op.id == "correspondance" else p

    def code(self):
        p = self._params_complets()
        cible = self.cible.get_text().strip()
        if not cible.isidentifier() or cible in ("pl", "lf", *AIDES):
            raise SaisieErreur("Le nom de table ne doit contenir que des lettres, des chiffres et _")
        return self.op.ecrire(self.table, p, cible)

    def changer(self):
        if not hasattr(self, "bouton"):
            return
        if not self.nom_modifie and self.op.nouvelle_table:
            self._auto = True
            propose = self.op.nom_propose(self.table, self.params())
            if self.cible.get_text() != propose:
                self.cible.set_text(propose)
            self._auto = False
        if self.attente:
            GLib.source_remove(self.attente)
        self.attente = GLib.timeout_add(250, self._verifier)

    def _dire(self, texte, erreur=False):
        self.etat.set_label(texte)
        (self.etat.add_css_class if erreur else self.etat.remove_css_class)("error")

    def _verifier(self):
        self.attente = 0
        self.tour += 1
        tour = self.tour
        try:
            code = self.code()
        except (FormuleErreur, SaisieErreur) as e:
            self.bouton.set_sensitive(False)
            vide = isinstance(e, FormuleErreur) and self.widgets.get("formule", None) is not None and not self.widgets["formule"].valeur().strip()
            self._dire("" if vide else str(e), True)
            return GLib.SOURCE_REMOVE
        self.bouton.set_sensitive(True)
        self._dire("Vérification…")
        # Montrer des valeurs n'est gratuit que si la formule se calcule ligne à ligne.
        leger = self.op.id in ("colonne", "convertir") and not AGREGATS.search(code)
        limite = 200 if self.op.id == "correspondance" else 5 if leger else 0
        self.verifier(code, self.cible.get_text().strip(), limite, lambda r: self._verifie(r, tour))
        return GLib.SOURCE_REMOVE

    def _verifie(self, r, tour):
        if tour != self.tour:
            return
        erreur = r.get("echec") or r.get("erreur")
        if erreur:
            self.bouton.set_sensitive(bool(erreur.get("annule")))
            self._dire(erreur["message"], True)
            return
        cible = self.cible.get_text().strip()
        colonnes = next((t["colonnes"] for t in r["tables"] if t["nom"] == cible), [])
        if self.op.id == "correspondance" and self.params()["nom"].strip() in [c[0] for c in colonnes]:
            self._dire_correspondance(colonnes, r)
            return
        if self.op.id == "convertir" and r.get("apercu"):
            textes = []
            for t in self.params()["types"]:
                i = next((i for i, c in enumerate(colonnes) if c[0] == t["colonne"]), None)
                if i is not None:
                    textes.append(f"{t['colonne']} : " + "  ·  ".join(cellule(x[i], colonnes[i][1])[:30] for x in r["apercu"]["lignes"][:4]))
            self._dire("\n".join(textes[:6]))
            return
        if self.op.id == "colonne":
            nom = self.params()["nom"].strip()
            i = next((i for i, c in enumerate(colonnes) if c[0] == nom), None)
            if i is not None:
                texte = f"Résultat : {libelle_type(colonnes[i][1])}"
                if r.get("apercu"):
                    texte += "   " + "  ·  ".join(cellule(x[i], colonnes[i][1])[:30] for x in r["apercu"]["lignes"])
                self._dire(texte)
                return
        self._dire(f"Résultat : {len(colonnes)} colonne{'s' if len(colonnes) > 1 else ''}")

    def _appliquer(self, *_):
        try:
            code = self.code()
        except (FormuleErreur, SaisieErreur) as e:
            self._dire(str(e), True)
            return
        self.valider(code, self.cible.get_text().strip())
        self.close()


class RemplirVides(Operation):
    """Raccourci : produit une étape « colonne » avec SI.VIDE."""

    id, titre = "remplir", "Remplir les vides"
    champs = [
        Champ("colonne", "Colonne", "colonne"),
        Champ("methode", "Remplacer par", "choix", "valeur", [("valeur", "Une valeur"), ("moyenne", "La moyenne"), ("mediane", "La médiane")]),
        Champ("valeur", "Valeur (un texte se met entre guillemets)", "texte", "0"),
    ]

    def ecrire(self, table, p, cible=None):
        from .operations import formule_remplir

        f = formule_remplir(p["colonne"], p["methode"], p["valeur"])
        return OPERATIONS["colonne"].ecrire(table, {"nom": p["colonne"], "type": "auto", "formule": f}, cible)


