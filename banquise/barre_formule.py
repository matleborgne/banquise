"""Barre placée au-dessus de la table, comme dans un tableur : « nom = formule », ou la condition d'un filtre."""

from __future__ import annotations

import re

from gi.repository import Gdk, GLib, Gtk

from .affichage import cellule
from .choix import elargir
from .formulaires import AGREGATS, fiches_fonctions, menu_recherche
from .formule import FormuleErreur, crochets
from .operations import OPERATIONS, TYPES, SaisieErreur, libelle_type

INVITE = "Cliquez sur le titre d'un champ pour l'ajouter à la formule. Entrée pour valider, Échap pour abandonner."
INVITE_FILTRE = "Seules les lignes qui remplissent la condition seront gardées. Cliquez sur le titre d'un champ pour l'ajouter. Entrée pour valider, Échap pour abandonner."
EXEMPLES = {False: "formule, par exemple  [montant] * 1,2", True: "condition, par exemple  [montant] > 0"}


class BarreFormule(Gtk.Box):
    """`verifier(code, limite, rappel)` essaie l'étape, `valider(nom, code)` l'ajoute.

    `sur_saisie(fonction ou None)` est appelé quand la saisie commence ou finit.

    La barre n'est visible que pour ajouter une colonne, ou pour rappeler et
    modifier le calcul de la colonne choisie. `verifier` et `valider` reçoivent
    alors en plus l'étape modifiée, sinon None.

    Pour un filtre (`filtre` vrai), elle n'a ni nom ni type, et `valider` reçoit un nom vide.
    """

    def __init__(self, etat, verifier, valider, sur_saisie):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["barre-formule", "teinte", "famille-calculer"], visible=False)
        self.filtre = False
        self.edition = None  # (étape, nom, paramètres) du calcul rappelé
        self.etat, self.verifier, self.valider, self.sur_saisie = etat, verifier, valider, sur_saisie
        self.attente = self.tour = 0
        self.actif = False
        self.focus: list[Gtk.EventControllerFocus] = []
        self.dernier = None  # (position, texte) de la dernière colonne ajoutée par un clic
        self.nom = Gtk.Entry(placeholder_text="nouveau champ", width_chars=12, max_width_chars=18, tooltip_text="Nom du champ à créer ou à remplacer")
        self.formule = Gtk.Entry(placeholder_text=EXEMPLES[False], css_classes=["monospace"], hexpand=True, width_chars=14)
        self.types = elargir(Gtk.DropDown.new_from_strings(["Type automatique", *(t for _, t in TYPES)]))
        self.types.set_tooltip_text("Type du nouveau champ")
        self.types.connect("notify::selected", self._modifie)
        ok = Gtk.Button(icon_name="object-select-symbolic", tooltip_text="Valider (Entrée)", css_classes=["suggested-action"])
        ok.connect("clicked", self.appliquer)
        self.bouton = ok
        fermer = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Fermer sans rien changer (Échap)", css_classes=["flat"])
        fermer.connect("clicked", lambda *_: self.abandonner())
        ligne = Gtk.Box(spacing=6)
        gauche, droite = Gtk.Box(spacing=6), Gtk.Box()
        gauche.append(self.nom)
        gauche.append(Gtk.Label(label="=", css_classes=["heading"]))
        droite.append(self.types)
        entonnoir = Gtk.Box(spacing=6, visible=False, margin_start=3)
        entonnoir.append(Gtk.Image(icon_name="funnel-symbolic"))
        entonnoir.append(Gtk.Label(label="Garder si", css_classes=["heading"]))
        self.pour_champ, self.pour_filtre = (gauche, droite), entonnoir
        for w in (gauche, entonnoir, self.formule, menu_recherche("Fonctions", fiches_fonctions(), self._fonction), droite, ok, fermer):
            ligne.append(w)
        self.append(ligne)
        self.message = Gtk.Label(xalign=0, ellipsize=3, css_classes=["caption"], margin_top=4, margin_start=3)
        self.append(self.message)
        self.nom.connect("changed", self._modifie)
        self.formule.connect("changed", self._modifie)
        for entree in (self.nom, self.formule):
            entree.connect("activate", self.appliquer)
            focus = Gtk.EventControllerFocus()
            self.focus.append(focus)
            focus.connect("notify::contains-focus", lambda *_: self._activite())
            entree.add_controller(focus)
        touches = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        touches.connect("key-pressed", self._touche)
        self.add_controller(touches)

    # -- saisie --

    def commencer(self, nom="", formule=""):
        """Ouvre la barre pour une nouvelle colonne."""
        self.vider()
        self.set_visible(True)
        self.nom.set_text(nom)
        self.formule.set_text(formule)
        self.nom.grab_focus()

    def _genre(self, filtre: bool):
        self.filtre = filtre
        for w in self.pour_champ:
            w.set_visible(not filtre)
        self.pour_filtre.set_visible(filtre)
        self.formule.set_placeholder_text(EXEMPLES[filtre])
        for famille, oui in (("famille-lignes", filtre), ("famille-calculer", not filtre)):
            (self.add_css_class if oui else self.remove_css_class)(famille)

    def filtrer(self, formule="", etape=None):
        """Ouvre la barre pour un filtre, nouveau ou déjà posé (`etape`)."""
        self.vider()
        self._genre(True)
        self.edition = (etape, {"nom": "", "formule": formule}) if etape else None
        self.set_visible(True)
        self.formule.set_text(formule)
        self.formule.grab_focus_without_selecting()
        self.formule.set_position(-1)

    def rappeler(self, etape, params):
        """Montre le calcul d'une colonne existante, prêt à être modifié."""
        if self.en_cours():
            return
        self.vider()
        self.edition = (etape, dict(params))
        self.nom.set_text(params["nom"])
        self.formule.set_text(params["formule"])
        self.types.set_selected(next((i for i, (t, _) in enumerate(TYPES, 1) if t == params.get("type")), 0))
        self.set_visible(True)
        self._activite()

    def en_cours(self) -> bool:
        """Vrai si l'utilisateur est en train d'écrire, ou a commencé."""
        if not self.get_visible():
            return False
        if any(f.contains_focus() for f in self.focus):
            return True
        formule = self.formule.get_text().strip()
        if self.edition:
            return (self.nom.get_text(), formule) != (self.edition[1]["nom"], self.edition[1]["formule"].strip())
        return bool(formule)

    def oublier(self):
        """Une autre colonne est choisie : le rappel disparaît, une saisie en cours reste."""
        if not self.en_cours():
            self.vider()

    def abandonner(self):
        self.get_root().set_focus(None)
        self.vider()

    def vider(self):
        self._genre(False)
        self.edition = None
        self.nom.set_text("")
        self.formule.set_text("")
        self.types.set_selected(0)
        self.dernier = None
        self._dire("")
        self.set_visible(False)
        self._activite()

    def _touche(self, _c, touche, _code, _etat):
        if touche == Gdk.KEY_Escape:
            self.abandonner()
            return True
        if touche == Gdk.KEY_equal and self.focus[0].contains_focus():
            # « ttc = » tapé dans le nom fait passer à la formule.
            self.formule.grab_focus_without_selecting()
            self.formule.set_position(-1)
            return True
        return False

    def _modifie(self, *_):
        self.formule.remove_css_class("error")
        self.nom.remove_css_class("error")
        self._activite()
        if self.attente:
            GLib.source_remove(self.attente)
        self.tour += 1
        self.attente = GLib.timeout_add(300, self._essayer)

    def _activite(self):
        # Une formule commencée garde la main, même si l'on fait défiler la table.
        actif = self.en_cours()
        if actif != self.actif:
            self.actif = actif
            if actif and not self.formule.get_text().strip():
                self._dire("")
            self.sur_saisie(self.inserer_colonne if actif else None)

    def _dire(self, texte, erreur=False):
        invite = INVITE_FILTRE if self.filtre else "Calcul de ce champ. Cliquez dedans pour le modifier." if self.edition and not self.actif else INVITE
        self.message.set_label(texte or invite)
        self.message.set_tooltip_text(texte or None)
        (self.message.add_css_class if erreur else self.message.remove_css_class)("error")

    def _inserer(self, texte, recul=0):
        if self.formule.get_selection_bounds():
            self.formule.delete_selection()
        position = self.formule.get_position()
        self.formule.get_buffer().insert_text(position, texte, -1)
        self.formule.grab_focus_without_selecting()
        self.formule.set_position(position + len(texte) - recul)

    def inserer_colonne(self, nom):
        """Comme dans Excel, un second clic remplace la colonne qu'on vient de choisir."""
        texte = crochets(nom)
        if self.dernier:
            debut, avant = self.dernier
            fin = debut + len(avant)
            if self.formule.get_position() == fin and self.formule.get_text()[debut:fin] == avant and not self.formule.get_selection_bounds():
                self.formule.select_region(debut, fin)
        self._inserer(texte)
        self.dernier = (self.formule.get_position() - len(texte), texte)

    def _fonction(self, element):
        self._inserer(f"{element[2]}()", 1)

    # -- code --

    def _etape(self):
        return self.edition[0] if self.edition else None

    def _code(self):
        table, _ = self.etat()
        if self.filtre:
            return "", OPERATIONS["filtrer"].ecrire(table, {"formule": self.formule.get_text().strip().removeprefix("=")})
        nom, _, suite = self.nom.get_text().partition("=")  # « ttc = … » collé dans le nom
        nom, f = nom.strip().strip("[]"), f"{suite} {self.formule.get_text()}".strip()
        if not nom and (m := re.match(r"\s*\[?([^=<>\[\]\"()]+?)\]?\s*=\s*(.+)", f, re.S)):
            nom, f = m[1], m[2]
        f = f.removeprefix("=")
        genre = "auto" if not self.types.get_selected() else TYPES[self.types.get_selected() - 1][0]
        return nom, OPERATIONS["colonne"].ecrire(table, {"nom": nom or "resultat", "type": genre, "formule": f, "tolerer": bool(self.edition and self.edition[1].get("tolerer"))})

    def _essayer(self):
        self.attente = 0
        table, colonnes = self.etat()
        if not table or not self.formule.get_text().strip() or (self.edition and not self.en_cours()):
            self._dire("")
            return GLib.SOURCE_REMOVE
        if self.filtre and self.formule.get_text().strip() in (crochets(c) for c, _ in colonnes):
            self._dire(f"Complétez la condition, par exemple  {self.formule.get_text().strip()} > 0")
            return GLib.SOURCE_REMOVE
        try:
            nom, code = self._code()
        except (FormuleErreur, SaisieErreur) as e:
            self._dire(str(e), True)
            return GLib.SOURCE_REMOVE
        tour = self.tour
        # Montrer des valeurs n'est gratuit que si la formule se calcule ligne à ligne.
        self.verifier(code, 0 if self.filtre or AGREGATS.search(code) else 5, lambda r: self._verifie(r, tour, nom, [c for c, _ in colonnes]), self._etape())
        return GLib.SOURCE_REMOVE

    def _verifie(self, r, tour, nom, avant):
        if tour != self.tour:
            return
        erreur = r.get("echec") or r.get("erreur")
        if erreur:
            self._dire(erreur["message"], not erreur.get("annule"))
            return
        if self.filtre:
            self._dire("Condition correcte. Entrée pour garder les lignes qui la remplissent.")
            return
        table, _ = self.etat()
        colonnes = next((t["colonnes"] for t in r["tables"] if t["nom"] == table), [])
        i = next((i for i, c in enumerate(colonnes) if c[0] == (nom or "resultat")), None)
        if i is None:
            return
        texte = f"Résultat : {libelle_type(colonnes[i][1])}"
        if r.get("apercu"):
            texte += "   " + "  ·  ".join(cellule(x[i], colonnes[i][1])[:30] for x in r["apercu"]["lignes"])
        if nom in avant and not (self.edition and nom == self.edition[1]["nom"]):
            texte = f"Remplace le champ « {nom} ». {texte}"
        elif not nom:
            texte += "   (il manque le nom du champ)"
        self._dire(texte)

    def appliquer(self, *_):
        if not self.etat()[0]:
            return
        if self.attente:
            GLib.source_remove(self.attente)
            self.attente = 0
        if not self.formule.get_text().strip():
            self.formule.grab_focus()
            return
        try:
            nom, code = self._code()
        except (FormuleErreur, SaisieErreur) as e:
            self.formule.add_css_class("error")
            self._dire(str(e), True)
            return
        if not nom and not self.filtre:
            self.nom.add_css_class("error")
            self._dire("Donnez un nom au champ", True)
            self.nom.grab_focus()
            return
        # Une formule impossible n'entre jamais dans le script : on attend la réponse, même derrière un long calcul.
        self.tour += 1
        tour, etape = self.tour, self._etape()

        def conclure(r):
            if tour != self.tour:
                return
            if erreur := r.get("echec") or r.get("erreur"):
                self.formule.add_css_class("error")
                self._dire("La vérification a été interrompue. Réessayez." if erreur.get("annule") else erreur["message"], True)
                return
            self.abandonner()
            self.valider(nom, code, etape)

        def patienter():
            if tour == self.tour and self.message.get_label() == "Vérification…":
                self._dire("Un autre calcul est en cours. " + ("Le filtre sera posé dès que sa condition aura été vérifiée." if self.filtre else "Le champ sera ajouté dès que sa formule aura été vérifiée."))
            return GLib.SOURCE_REMOVE

        self._dire("Vérification…")
        self.verifier(code, 0, conclure, etape)
        GLib.timeout_add(1500, patienter)
