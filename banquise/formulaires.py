"""Dialogues construits à partir du catalogue d'opérations."""

from __future__ import annotations

import re
from datetime import date

from gi.repository import Adw, GLib, GObject, Gtk

from . import actions, conversion, zoom
from .affichage import cellule, nombre, numerique
from .choix import ChoixMultiple, deroulant, elargir
from .formule import FONCTIONS, FormuleErreur, crochets
from .operations import OPERATIONS, Champ, Operation, SaisieErreur, identifiant, libelle_type, paire_probable
from .outils import FenetreOutil, bandeau, barre_choix, teinter
from .script import AIDES

COMPARATEURS = [
    ("=", "est égal à"), ("<>", "est différent de"), (">", "est supérieur à"), (">=", "est au moins"),
    ("<", "est inférieur à"), ("<=", "est au plus"), ("contient", "contient"), ("commence", "commence par"),
    ("vide", "est vide"), ("nonvide", "n'est pas vide"),
]


CHAMPS_EN_BOUTONS = 12  # au-delà, une liste avec recherche est plus lisible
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
    ligne = elargir(Adw.ComboRow(title=titre, model=Gtk.StringList.new([c[1] for c in choix])))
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
            hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=zoom.px(min(len(elements) * 42 + 2, 336)), child=self.liste, vexpand=True, overlay_scrolling=False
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
    boite.append(Gtk.ScrolledWindow(child=liste, min_content_height=zoom.px(440), min_content_width=zoom.px(460), hscrollbar_policy=Gtk.PolicyType.NEVER))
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
        self.condition = None
        self.append(Gtk.Label(label=champ.titre, xalign=0, css_classes=["heading"]))
        if conditions:
            self.append(self._conditions())
            self.append(Gtk.Label(label="Condition complète, que vous pouvez aussi écrire vous-même :", xalign=0, wrap=True, margin_top=6, css_classes=["dim-label", "caption"]))
        self.entree = Gtk.Entry(text=valeur or "", placeholder_text=champ.aide, css_classes=["monospace"], activates_default=True)
        self.entree.connect("changed", lambda *_: rappel())
        self.append(self.entree)
        boutons = Gtk.Box(spacing=6)
        boutons.append(menu_recherche("Insérer un champ", [(c, libelle_type(t), None) for c, t in colonnes], self._inserer_colonne))
        boutons.append(menu_recherche("Insérer une fonction", fiches_fonctions(), self._inserer_fonction))
        self.append(boutons)
        if len(colonnes) <= CHAMPS_EN_BOUTONS:
            titres = Adw.WrapBox(child_spacing=4, line_spacing=4)
            for c, t in colonnes:
                b = Gtk.Button(child=Gtk.Label(label=c, ellipsize=3, max_width_chars=24), css_classes=["titre-colonne"], tooltip_text=f"Insérer {crochets(c)} ({libelle_type(t)})", focus_on_click=False)
                b.connect("clicked", lambda _b, c=c: self._inserer_colonne((c,)))
                titres.append(b)
            self.append(titres)
        self.append(Gtk.Label(label="Vous pouvez aussi cliquer sur le titre d'un champ dans la table, derrière cette fenêtre.", xalign=0, wrap=True, css_classes=["dim-label", "caption"]))

    def _conditions(self):
        """Ligne « champ, comparaison, valeur » qui complète la formule."""
        colonnes = deroulant([(c, c) for c, _ in self.colonnes], None, self._condition_changee, {c: libelle_type(t) for c, t in self.colonnes})
        colonnes.set_hexpand(True)
        comparaison = deroulant(COMPARATEURS, None, self._condition_changee)
        saisie = Gtk.Entry(placeholder_text="valeur", hexpand=True, activates_default=True)
        saisie.connect("changed", lambda *_: self._condition_changee())
        self.condition = (colonnes, comparaison, saisie)
        self.ajouter = Gtk.Button(child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Ajouter une autre condition"), css_classes=["flat"], halign=Gtk.Align.START, sensitive=False)
        self.ajouter.connect("clicked", lambda *_: self._ajouter_condition())
        ligne = Gtk.Box(spacing=6, css_classes=["card", "ligne-repetee"])
        for w in self.condition:
            ligne.append(w)
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        boite.append(ligne)
        boite.append(self.ajouter)
        return boite

    def _condition_changee(self):
        if self.condition:
            _, comparaison, saisie = self.condition
            saisie.set_sensitive("vide" not in comparaison.valeur())
            self.ajouter.set_sensitive(self._en_attente())
            self.rappel()

    def _en_attente(self) -> bool:
        """Une condition est remplie mais pas encore dans la formule : elle compte déjà."""
        return bool(self.condition) and ("vide" in self.condition[1].valeur() or bool(self.condition[2].get_text().strip()))

    def _ajouter_condition(self):
        try:
            texte = self.valeur()
        except (SaisieErreur, FormuleErreur):
            return  # l'erreur est déjà dite en bas de la fenêtre
        self.condition[2].set_text("")
        self.condition[1].set_selected(0)
        self.entree.set_text(texte)
        self.condition[2].grab_focus()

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
        avant = self.entree.get_text()
        if not self._en_attente():
            return avant
        colonnes, comparaison, saisie = self.condition
        nom = colonnes.valeur()
        c = condition(nom, dict(self.colonnes)[nom], comparaison.valeur(), saisie.get_text())
        avant = avant.strip().removeprefix("=").strip()
        if avant.startswith("ET(") and avant.endswith(")") and _un_seul_appel(avant):
            return f"{avant[:-1]}; {c})"
        return f"ET({avant}; {c})" if avant else c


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
        bulle = Gtk.Popover(child=Gtk.ScrolledWindow(child=self.liste, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=zoom.px(360)))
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


class Remplacements(Gtk.Box):
    """Caractères à remplacer dans un texte avant de le lire comme un nombre."""

    def __init__(self, paires, rappel):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.libre = not paires  # tant que l'utilisateur n'a rien touché, la proposition peut changer
        self.rappel, self._auto, self.lignes = rappel, False, []
        self.exemple = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label", "caption"], margin_start=3)
        self.append(self.exemple)
        liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.pourcent = Adw.SwitchRow(title="Lire les pourcentages", subtitle="« 20 % » devient 0,2")
        self.pourcent.connect("notify::active", self._change)
        liste.append(self.pourcent)
        self.append(liste)
        self.zone = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(self.zone)
        plus = Gtk.Button(child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Remplacer des caractères"), css_classes=["flat"], halign=Gtk.Align.START)
        plus.connect("clicked", lambda *_: (self._ajouter("", ""), self.lignes[-1][1].grab_focus(), self._change()))
        self.append(plus)
        self._mettre(paires)

    def _ajouter(self, avant, apres):
        ligne = Gtk.Box(spacing=6)
        a = Gtk.Entry(text=avant, placeholder_text="kg, par exemple", width_chars=8, hexpand=True, activates_default=True)
        b = Gtk.Entry(text=apres, placeholder_text="rien", width_chars=8, hexpand=True, activates_default=True)
        a.update_property([Gtk.AccessibleProperty.LABEL], ["Caractères à remplacer"])
        b.update_property([Gtk.AccessibleProperty.LABEL], ["Remplacés par"])
        retirer = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat"], tooltip_text="Retirer ce remplacement")
        for w in (Gtk.Label(label="Remplacer", css_classes=["dim-label"], margin_start=3), a, Gtk.Label(label="par", css_classes=["dim-label"]), b, retirer):
            ligne.append(w)
        entree = (ligne, a, b)
        self.lignes.append(entree)
        self.zone.append(ligne)
        for w in (a, b):
            w.connect("changed", self._change)
        retirer.connect("clicked", lambda *_: (self.lignes.remove(entree), self.zone.remove(ligne), self._change()))

    def _mettre(self, paires):
        self._auto = True
        for ligne, *_ in self.lignes:
            self.zone.remove(ligne)
        self.lignes = []
        self.pourcent.set_active(conversion.POURCENT in paires)
        for a, b in paires:
            if [a, b] != conversion.POURCENT:
                self._ajouter(a, b)
        self._auto = False

    def proposer(self, paires):
        if self.libre and paires != self.valeur():
            self._mettre(paires)
            self.rappel()

    def _change(self, *_):
        if not self._auto:
            self.libre = False
            self.rappel()

    def montrer(self, type_):
        """Un pourcentage n'a pas de sens dans un entier."""
        self.pourcent.get_parent().set_visible(type_ == "Float64")
        self.set_visible(True)

    def valeur(self):
        if not self.get_visible():
            return []
        pourcent = [conversion.POURCENT] if self.pourcent.get_active() and self.pourcent.get_parent().get_visible() else []
        return pourcent + [[a.get_text(), b.get_text()] for _, a, b in self.lignes if a.get_text()]


class LignesRepetees(Gtk.Box):
    """Suite de petites phrases à compléter, comme « Somme de montant », que l'on ajoute et retire."""

    def __init__(self, champ, fabrique, valeurs, rappel, sur_ajout=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.champ, self.fabrique, self.rappel, self.groupes = champ, fabrique, rappel, []
        self.sur_ajout = sur_ajout  # relie entre eux les champs d'une nouvelle ligne
        self.append(Gtk.Label(label=champ.titre, xalign=0, wrap=True, css_classes=["heading"]))
        if champ.aide:
            self.append(Gtk.Label(label=champ.aide, xalign=0, wrap=True, css_classes=["dim-label", "caption"]))
        self.lignes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(self.lignes)
        plus = Gtk.Button(child=Adw.ButtonContent(icon_name="list-add-symbolic", label=champ.ajout or "Ajouter une ligne"), css_classes=["flat"], halign=Gtk.Align.START)
        plus.connect("clicked", lambda *_: (self.ajouter({}), rappel()))
        self.append(plus)
        for v in valeurs or [{}]:
            self.ajouter(v)

    def ajouter(self, valeurs):
        champs = {s.nom: self.fabrique(s, valeurs.get(s.nom, s.defaut), True) for s in self.champ.sous}
        carte = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["card", "ligne-repetee"])
        phrase, mots = Gtk.Box(spacing=6), []
        carte.append(phrase)
        for s in self.champ.sous:
            w = champs[s.nom]
            if s.genre == "format_date":  # ne sert que pour une date : dessous, et seulement alors
                liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"], visible=False)
                liste.append(w)
                w.bind_property("visible", liste, "visible", GObject.BindingFlags.SYNC_CREATE)
                carte.append(liste)
                continue
            if s.genre == "remplacements":
                carte.append(w)
                continue
            w.mot = None
            if s.mot:
                w.mot = Gtk.Label(css_classes=["dim-label"])
                mots.append((w.mot, s.mot.split("|")))
                phrase.append(w.mot)
            phrase.append(w)
        retirer = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text="Retirer cette ligne")
        phrase.append(retirer)
        groupe = (carte, champs, mots, retirer)
        self.groupes.append(groupe)
        self.lignes.append(carte)
        if self.sur_ajout:
            self.sur_ajout(champs)

        def enlever(*_):
            self.groupes.remove(groupe)
            self.lignes.remove(carte)
            self._numeroter()
            self.rappel()

        retirer.connect("clicked", enlever)
        self._numeroter()

    def _numeroter(self):
        for i, (_, _, mots, retirer) in enumerate(self.groupes):
            retirer.set_visible(len(self.groupes) > 1)
            for etiquette, choix in mots:
                etiquette.set_label(choix[min(i, len(choix) - 1)])

    def valeur(self):
        return [{nom: w.valeur() for nom, w in g[1].items()} for g in self.groupes]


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
            self.message.set_label("Convertissez d'abord ce champ en texte, en entier ou en date.")
            self.message.set_visible(True)
        elements = [(v, cellule(str(v), genre) if genre == "Date" else cellule(v, "String"), f"{nombre(n)} lignes") for v, n in trouves]
        choisis = [v for v in self.initial if v in [e[0] for e in elements]] or ([e[0] for e in elements] if len(elements) <= 50 else [])
        self.initial = []
        self.liste = ListeCoches(self.champ.titre, elements, choisis, self.rappel)
        self.append(self.liste)
        self.rappel()

    def valeur(self):
        return self.liste.valeur() if self.liste else self.initial


def _libelle_probable(colonnes: list) -> str | None:
    """Champ où l'on écrit en toutes lettres, d'après son nom ; à défaut le premier texte."""
    textes = [c for c, t in colonnes if t == "String"]
    return next((c for c in textes if re.search("lib|desi|descr|intitul|comment|objet|nom|produit|article", identifiant(c))), next(iter(textes), None))


class Formulaire(FenetreOutil):
    """Formulaire d'une opération, vérifié pendant la saisie.

    `verifier(code, rappel)` exécute l'étape proposée ; `valeurs(colonne, rappel)`
    donne les valeurs d'une colonne ; `valider(code)` enregistre l'étape.
    """

    def __init__(self, op: Operation, table: str, tables: dict, params: dict | None, cible: str | None, verifier, valeurs, valider, repetees=None, format_date=None):
        hauteur = {"correspondance": 690, "reperer": 860, "regrouper": 660, "vers_long": 720, "colonne": 660, "joindre": 640}.get(op.id, min(330 + 56 * len(op.champs), 720) if op.id.startswith("module:") else 520)
        super().__init__(op.titre, 760, hauteur, f"formulaire_{'module' if op.id.startswith('module:') else op.id}2")
        self.module = op.id.startswith("module:")
        famille, action = ("modules", actions.Action(op.id, op.titre, op.icone, op.fiche.aide or op.titre)) if self.module else actions.trouver(op.id)
        teinter(self, famille)
        self.op, self.table, self.tables = op, table, tables
        self.verifier, self.valeurs, self.valider = verifier, valeurs, valider
        self.repetees = repetees  # (table, référence, valeur, rappel) : références qui ont plusieurs valeurs
        self.format_date = format_date  # (colonne, rappel) : format deviné dans les données
        self.edition = cible is not None
        self.attente = 0
        self.tour = self.changements = 0
        self.verifie = None  # dernier code dont le moteur a confirmé qu'il fonctionne
        self._auto = False
        params = params or {}
        if op.id == "correspondance" and not params.get("autre"):
            # La table dont une référence ressemble le plus à celles de la nôtre.
            def commune(t):
                a, b = paire_probable(tables[table], tables[t], params.get("cle") or "")
                return a == b, -len(tables[t])

            params = params | {"autre": max((t for t in tables if t != table), key=commune, default="")}
        if op.id == "reperer" and not params.get("dans"):
            params = params | {"dans": [c for c in [_libelle_probable(tables[table])] if c]}
        if op.id == "reperer" and not params.get("autre"):
            params = params | {"autre": next((t for t in reversed(tables) if t != table), "")}  # la dernière ouverte
        self.cle_connue = params.get("cle") or ""
        self.suffixe = (params.get("autre"), params["suffixe"]) if params.get("suffixe") else None
        self.widgets = {}
        corps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
        if action:
            corps.append(bandeau(action.icone, action.aide))
        groupe = None
        for champ in op.champs:
            if champ.section:
                groupe = None
                corps.append(Gtk.Label(label=champ.section, xalign=0, css_classes=["heading"], margin_bottom=0))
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
        self.cible = Adw.EntryRow(title="Nom de la table qui reçoit le résultat" if op.nouvelle_table else "Résultat dans la table (un autre nom garde l'originale intacte)", text=cible or table)
        self.cible.connect("changed", self._cible_modifiee)
        liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        liste.append(self.cible)
        corps.append(liste)
        if op.id == "correspondance":
            liste.set_visible(False)  # toujours dans la table elle-même
            self.widgets["cle"].set_title(f"Dans votre table « {table} »")
            self.nom_libre = not self.edition  # le nom proposé suit la valeur choisie
            self.cle_libre = not params.get("cle")
            self.notes = {}
            self._relier()
            if not self.edition:
                self._proposer_nom()
        if op.id == "reperer":
            self.nom_libre = not self.edition
            self.rend_libre = not self.edition  # par défaut, on ramène le texte trouvé lui-même
            self._relier_liste()
            if not self.edition:
                self._proposer_nom()

        if op.id == "colonne":
            # Sans type imposé, il n'y a rien à convertir.
            type_, tolerer = self.widgets["type"], self.widgets["tolerer"]
            type_.connect("notify::selected", lambda *_: tolerer.set_visible(type_.valeur() != "auto"))
            tolerer.set_visible(type_.valeur() != "auto")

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
                self.widgets[champ.nom].connect("notify::selected", lambda *_, nom=champ.nom: self._autre_table() if op.id == "joindre" else self._autre_source(nom) if self.module else self._autre_liste() if op.id == "reperer" else self._autre_correspondance())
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
        if champ.source and champ.source in self.widgets and (self.module or self.op.id in ("joindre", "correspondance", "reperer")):
            table = self.widgets[champ.source].valeur()
        return self.tables.get(table, [])

    def _colonne_probable(self, champ):
        """Colonne proposée d'office : même nom des deux côtés d'une jointure, nombre pour un calcul."""
        colonnes = self._colonnes(champ)
        if self.module:
            return self.op.proposer(champ, colonnes)
        if self.op.id == "remplir":
            return next((c for c, t in colonnes if numerique(t)), None)
        if self.op.id == "joindre":
            gauche, droite = ({c for c, _ in self.tables.get(t, [])} for t in (self.table, self.widgets["autre"].valeur()))
            communs = gauche & droite
            if not communs:
                return paire_probable(self.tables.get(self.table, []), self._colonnes_de("autre"))[champ.nom == "droite"]
            return next((c for c, _ in colonnes if c in communs), None)
        if self.op.id == "reperer":
            return _libelle_probable(colonnes)
        if self.op.id == "correspondance":
            cle, reference = paire_probable(self.tables.get(self.table, []), self._colonnes_de("autre"), self.cle_connue)
            if champ.nom == "valeur":
                return next((c for c, _ in colonnes if c != reference), None)
            return cle if champ.nom == "cle" else reference
        if self.op.id in ("regrouper", "vers_large") and champ.nom in ("colonne", "valeur") and champ.titre != "En colonnes":
            return next((c for c, t in colonnes if numerique(t)), None)
        return None

    def _widget(self, champ: Champ, valeur, compact=False):
        r = self.changer
        g = champ.genre
        if compact and g == "choix":
            return deroulant(champ.choix, valeur, r)
        if compact and g == "colonne":
            colonnes = self._colonnes(champ)
            w = deroulant([(c, c) for c, _ in colonnes], valeur or self._colonne_probable(champ), r, {c: libelle_type(t) for c, t in colonnes})
            w.set_hexpand(True)
            return w
        if compact and g == "texte":
            w = Gtk.Entry(text=str(valeur or ""), placeholder_text=champ.titre, hexpand=True, width_chars=10, activates_default=True)
            w.valeur = w.get_text
            w.connect("changed", lambda *_: r())
            return w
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
                # En modifiant une étape, un champ facultatif laissé vide le reste.
                valeur = valeur or (None if self.module and self.edition else self._colonne_probable(champ))
                aucun = [("", "(aucun)")] if self.module and champ.optionnel else []
                w = _combo(champ.titre, [*aucun, *((c, c) for c, _ in self._colonnes(champ))], valeur, r)
            else:
                w = _combo(champ.titre, [(t, t) for t in self.tables if t != self.table], valeur, r)
            if self.module and champ.aide:
                w.set_tooltip_text(champ.aide)
            return w
        if g == "colonnes":
            if self.module and not valeur and not self.edition:
                valeur = self.op.proposer(champ, self._colonnes(champ))
            vide = {"dedoublonner": "Tous les champs", "retirer_vides": "Tous les champs", "regrouper": "Toute la table, en une seule ligne"}.get(self.op.id, "Cliquez pour choisir des champs")
            return ChoixMultiple(champ.titre, [(c, c, libelle_type(t)) for c, t in self._colonnes(champ)], valeur, r, champ.aide, vide)
        if g == "tables":
            return ChoixMultiple(champ.titre, [(t, t, f"{len(c)} champ{'s' if len(c) > 1 else ''}") for t, c in self.tables.items() if t != self.table], valeur, r, champ.aide, "Cliquez pour choisir des tables")
        if g == "formule":
            return SaisieFormule(champ, self._colonnes(champ), valeur, r, conditions=self.op.id == "filtrer")
        if g == "lignes":
            return LignesRepetees(champ, self._widget, valeur, r, {"convertir": self._suivre_format, "regrouper": self._suivre_calcul, "renommer": self._suivre_nom}.get(self.op.id))
        if g == "format_date":
            return FormatDate(valeur or "", r)
        if g == "remplacements":
            return Remplacements([list(x) for x in valeur or []], r)
        if g == "valeurs":
            return ValeursDistinctes(champ, self.valeurs, valeur, r)
        raise NotImplementedError(g)

    def _suivre_calcul(self, champs):
        """Compter des lignes ne demande pas de champ, et le nom proposé suit le calcul."""
        fonction, colonne, nom = champs["fonction"], champs["colonne"], champs["nom"]

        def maj(*_):
            for w in (colonne, colonne.mot):
                w.set_visible(fonction.valeur() != "len")
            nom.set_placeholder_text(self.op._nom({"fonction": fonction.valeur(), "colonne": colonne.valeur()}))

        for w in (fonction, colonne):
            w.connect("notify::selected", maj)
        maj()

    def _suivre_nom(self, champs):
        """Le nom actuel sert de point de départ."""
        colonne, nouveau = champs["colonne"], champs["nouveau"]
        suivi = [nouveau.get_text().strip() in ("", colonne.valeur())]

        def maj(*_):
            if suivi[0]:
                nouveau.set_text(colonne.valeur())
                suivi[0] = True

        nouveau.connect("changed", lambda *_: suivi.__setitem__(0, nouveau.get_text() in ("", colonne.valeur())))
        colonne.connect("notify::selected", maj)
        maj()

    def _suivre_format(self, champs):
        """Le format n'est demandé que s'il faut lire ou écrire une date, les remplacements que pour lire un nombre. Tout est deviné dans les données."""
        colonne, type_, w, remplacer = champs["colonne"], champs["type"], champs["format"], champs["remplacer"]

        def maj(*_):
            nom = colonne.valeur()
            origine = conversion.origine(dict(self.tables.get(self.table, [])).get(nom, ""))
            usage = conversion.usage_format(type_.valeur(), origine)
            w.set_visible(bool(usage))
            nombre_lu = conversion.accepte_remplacements(type_.valeur(), origine)
            remplacer.montrer(type_.valeur()) if nombre_lu else remplacer.set_visible(False)
            remplacer.exemple.set_visible(False)

            def nombres(r):
                if colonne.valeur() != nom or "echec" in r or not remplacer.get_visible():
                    return
                if r["exemples"]:
                    remplacer.exemple.set_label("Écrit ainsi dans ce champ : " + "   ".join(f"« {x[:30]} »" for x in r["exemples"]))
                    remplacer.exemple.set_visible(True)
                remplacer.proposer(r["remplacer"])

            if nombre_lu and self.format_date:
                self.format_date(nom, nombres)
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
                        w.set_title(f"Format de la date, écrite {r['exemples'][0][:30]} dans ce champ")
                    if w.libre and r["format"] and conversion.usage_format(type_.valeur(), origine) == "lire":
                        w.proposer(r["format"])

                if self.format_date:
                    self.format_date(nom, recu)

        def autre_colonne(*_):
            w.libre = remplacer.libre = True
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

    def _autre_source(self, table):
        """Une autre table est choisie dans un module : proposer ses champs."""
        for champ in self.op.champs:
            if champ.source != table:
                continue
            ancien = self.widgets[champ.nom]
            neuf = self.widgets[champ.nom] = self._widget(champ, None)
            parent = ancien.get_parent()
            if isinstance(ancien, Gtk.ListBoxRow):
                place = ancien.get_index()
                parent.remove(ancien)
                parent.insert(neuf, place)
            else:
                avant = ancien.get_prev_sibling()
                parent.remove(ancien)
                parent.insert_child_after(neuf, avant)
        self.changer()

    # -- ramener une valeur --

    def _colonnes_de(self, champ):
        return self.tables.get(self.widgets[champ].valeur(), [])

    def _relier(self):
        """Le nom proposé suit la valeur, et une clé choisie à la main reste choisie."""
        self.widgets["reference"].set_title(f"Dans « {self.widgets['autre'].valeur()} »")
        self.widgets["valeur"].connect("notify::selected", lambda *_: self._proposer_nom())
        if not hasattr(self, "_reliees"):
            self._reliees = True
            self.widgets["nom"].connect("changed", lambda *_: None if self._auto else setattr(self, "nom_libre", False))
            self.widgets["cle"].connect("notify::selected", lambda *_: None if self._auto else setattr(self, "cle_libre", False))

    def _proposer_nom(self):
        if not self.nom_libre:
            return
        pris, nom = dict(self.tables[self.table]), self.widgets["rend" if self.op.id == "reperer" else "valeur"].valeur()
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

    # -- chercher une liste --

    def _relier_liste(self):
        """Le champ ramené suit le champ cherché, et le nom proposé suit le champ ramené, tant qu'on ne les a pas choisis."""
        cherche, rend = self.widgets["cherche"], self.widgets["rend"]

        def suivre(*_):
            if self.rend_libre:
                self._auto = True
                rend.set_selected(cherche.get_selected())
                self._auto = False
                self._proposer_nom()

        def choisi(*_):
            if not self._auto:
                self.rend_libre = False
                self._proposer_nom()

        cherche.connect("notify::selected", suivre)
        rend.connect("notify::selected", choisi)
        if not hasattr(self, "_reliees"):
            self._reliees = True
            self.widgets["nom"].connect("changed", lambda *_: None if self._auto else setattr(self, "nom_libre", False))

    def _autre_liste(self):
        """Une autre table contient la liste : proposer ses champs."""
        for nom in ("cherche", "rend"):
            ancien = self.widgets[nom]
            groupe, place = ancien.get_parent(), ancien.get_index()
            groupe.remove(ancien)
            self.widgets[nom] = self._widget(next(c for c in self.op.champs if c.nom == nom), None)
            groupe.insert(self.widgets[nom], place)
        self.rend_libre = True
        self._relier_liste()
        self._proposer_nom()
        self.changer()

    def _dire_liste(self, colonnes, r):
        i = [c[0] for c in colonnes].index(self.params()["nom"].strip())
        lignes = r["apercu"]["lignes"] if r.get("apercu") else []
        trouvees = [cellule(x[i], colonnes[i][1]) for x in lignes if x[i] is not None]
        if not lignes:
            self._dire(f"Résultat : {libelle_type(colonnes[i][1])}")
        elif not trouvees:
            self._dire(f"Aucun texte de la liste dans les {len(lignes)} premières lignes : vérifiez les champs choisis.")
        else:
            exemples = sorted(dict.fromkeys(trouvees), key=lambda x: " ; " not in x)[:4]  # d'abord une ligne où il y en a plusieurs
            s = "s" if len(trouvees) > 1 else ""
            self._dire(f"{len(trouvees)} ligne{s} avec un résultat sur les {len(lignes)} premières, par exemple :\n" + "   ·   ".join(x[:60] for x in exemples))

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
        return self.op.completer(p, self.tables.get(self.table, []), self._colonnes_de("autre")) if self.op.id in ("correspondance", "reperer") else p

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
        self.changements += 1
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
            # À l'ouverture, ce qui manque est une consigne, pas une faute.
            self._dire("" if vide else str(e), self.changements > 1)
            return GLib.SOURCE_REMOVE
        self.bouton.set_sensitive(True)
        self._dire("Vérification…")
        # Montrer des valeurs n'est gratuit que si la formule se calcule ligne à ligne.
        leger = self.op.id in ("colonne", "convertir") and not AGREGATS.search(code)
        limite = 200 if self.op.id in ("correspondance", "reperer") else 5 if leger else 0
        self.verifier(code, self.cible.get_text().strip(), limite, lambda r: self._verifie(r, tour, code))
        return GLib.SOURCE_REMOVE

    def _refuse(self, r) -> bool:
        erreur = r.get("echec") or r.get("erreur")
        if erreur:
            # Un calcul interrompu ne prouve rien : on peut réessayer.
            self.bouton.set_sensitive(bool(erreur.get("annule")))
            self._dire("La vérification a été interrompue. Réessayez." if erreur.get("annule") else erreur["message"], True)
        return bool(erreur)

    def _verifie(self, r, tour, code):
        if tour != self.tour:
            return
        if self._refuse(r):
            return
        self.verifie = code
        cible = self.cible.get_text().strip()
        colonnes = next((t["colonnes"] for t in r["tables"] if t["nom"] == cible), [])
        if self.op.id == "correspondance" and self.params()["nom"].strip() in [c[0] for c in colonnes]:
            self._dire_correspondance(colonnes, r)
            return
        if self.op.id == "reperer" and self.params()["nom"].strip() in [c[0] for c in colonnes]:
            self._dire_liste(colonnes, r)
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
        noms = ", ".join(c[0] for c in colonnes[:8]) + ("…" if len(colonnes) > 8 else "")
        self._dire(f"Résultat : {len(colonnes)} champ{'s' if len(colonnes) > 1 else ''} ({noms})" if colonnes else "")

    def _appliquer(self, *_):
        """Rien n'entre dans le script sans avoir été vérifié, même si l'on valide très vite."""
        try:
            code = self.code()
        except (FormuleErreur, SaisieErreur) as e:
            self._dire(str(e), True)
            return
        cible = self.cible.get_text().strip()
        if code == self.verifie:
            self._conclure(code, cible)
            return
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        self.tour += 1
        tour = self.tour
        self.bouton.set_sensitive(False)
        self._dire("Vérification…")

        def recu(r):
            if tour == self.tour and not self._refuse(r):
                self._conclure(code, cible)

        def patienter():
            if tour == self.tour and not self.bouton.get_sensitive() and self.etat.get_label() == "Vérification…":
                self._dire("Un autre calcul est en cours. Cette étape sera ajoutée dès qu'elle aura été vérifiée.")
            return GLib.SOURCE_REMOVE

        self.verifier(code, cible, 0, recu)
        GLib.timeout_add(1500, patienter)

    def _conclure(self, code, cible):
        self.tour += 1
        self.valider(code, cible)
        self.close()

    def _fermeture(self, *a):
        self.tour += 1  # une réponse tardive ne doit plus rien ajouter
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        return super()._fermeture(*a)


class RemplirVides(Operation):
    """Raccourci : produit une étape « colonne » avec SI.VIDE."""

    id, titre = "remplir", "Remplir les vides"
    champs = [
        Champ("colonne", "Champ", "colonne"),
        Champ("methode", "Remplacer par", "choix", "valeur", [("valeur", "Une valeur"), ("moyenne", "La moyenne"), ("mediane", "La médiane")]),
        Champ("valeur", "Valeur (un texte se met entre guillemets)", "texte", "0"),
    ]

    def ecrire(self, table, p, cible=None):
        from .operations import formule_remplir

        f = formule_remplir(p["colonne"], p["methode"], p["valeur"])
        return OPERATIONS["colonne"].ecrire(table, {"nom": p["colonne"], "type": "auto", "formule": f}, cible)


