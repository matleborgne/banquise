"""Fenêtres de statistiques : une colonne, ou toute la vue."""

from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from . import formats
from .affichage import cellule, nombre, tsv
from .operations import libelle_type
from .outils import FenetreOutil, teinter
from .tableau import Tableau


def ecrire_mesure(v, dtype: str, code: str = "") -> str:
    """Une mesure, avec le format de sa colonne s'il existe, sinon avec des milliers séparés."""
    if v is None:
        return ""
    f = formats.compiler(code, dtype) if code else None
    if f:
        return f(v)[0]
    if isinstance(v, int) and not isinstance(v, bool):
        return nombre(v)
    if isinstance(v, float) and (v == 0 or 0.01 <= abs(v) < 1e15):
        return formats.nombre("# ##0,00")(v)[0]
    if isinstance(v, float) and abs(v) < float("inf"):
        return formats.nombre("0,00E+00")(v)[0]
    return cellule(v, dtype)


class StatistiquesColonne(FenetreOutil):
    def __init__(self, colonne, r, dtype, code):
        super().__init__(f"Statistiques : {colonne}", 560, 760, "stats_colonne", exclusive=False)
        teinter(self, "voir")
        page = Adw.PreferencesPage()
        for titre, lignes in (("Mesures", r["mesures"]), ("Valeurs les plus fréquentes", r["frequentes"])):
            if not lignes:
                continue
            g = Adw.PreferencesGroup(title=titre)
            liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list", "dense"])
            for a, b in lignes:
                if titre == "Mesures":
                    comptes = a in ("Lignes", "Vides", "Valeurs différentes (environ)", "Longueur maximale")
                    gauche, droite = a, ecrire_mesure(b, "Int64" if comptes else dtype, "" if comptes else code)
                else:
                    gauche, droite = "vide" if a is None else ecrire_mesure(a, dtype, code) if code else cellule(a, dtype), nombre(b)
                ligne = Adw.ActionRow(title=GLib.markup_escape_text(gauche))
                ligne.add_suffix(Gtk.Label(label=droite, selectable=True, css_classes=["numeric"]))
                liste.append(ligne)
            g.add(liste)
            page.add(g)
        vue = Adw.ToolbarView(content=page)
        vue.add_top_bar(Adw.HeaderBar())
        self.set_content(vue)


COLONNES = ["Champ", "Type", "Remplies", "Vides", "Vides (%)", "Différentes (environ)", "Somme", "Moyenne", "Écart-type", "Minimum", "Maximum"]


class PageStatistiques(Gtk.Box):
    """Contenu d'un onglet : une ligne par colonne de la vue mesurée.

    `detail(colonne)` ouvre les statistiques d'une seule colonne, `refaire()`
    relance le calcul, `copier()` met le tableau dans le presse-papiers.
    """

    def __init__(self, titre, detail, refaire, copier):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.titre, self.lignes = titre, []
        self.tableau = Tableau(sur_double_clic=lambda _c, _t, _v: detail(self.lignes[self.tableau.grille.case[0]][0]), types=False)
        self.resume = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        tete = Gtk.Box(spacing=6, css_classes=["tete-stats"])
        tete.append(self.resume)
        for texte, f, aide in (("Actualiser", refaire, "Refaire le calcul avec la trace actuelle"), ("Copier", copier, "Copier ce tableau, pour le coller dans un tableur")):
            b = Gtk.Button(label=texte, tooltip_text=aide)
            b.connect("clicked", lambda _b, f=f: f())
            tete.append(b)
        self.append(tete)
        self.append(self.tableau)

    def montrer(self, r, codes):
        n = r["lignes"]
        self.lignes, self.brut = [], []
        for c in r["colonnes"]:
            m, t, code = c["mesures"], c["type"], codes.get(c["nom"], "")
            vides = m["vides"]
            mesures = [m.get(k) for k in ("somme", "moyenne", "ecart", "minimum", "maximum")]
            self.lignes.append([
                c["nom"], libelle_type(t), nombre(n - vides), nombre(vides), formats.nombre("0,0 %")(vides / n if n else 0)[0],
                ecrire_mesure(m.get("differentes"), "Int64"), *(ecrire_mesure(v, t, code) for v in mesures),
            ])
            self.brut.append([c["nom"], libelle_type(t), n - vides, vides, 100 * vides / n if n else 0, m.get("differentes"), *(
                cellule(v, t) if t.startswith("Date") and v is not None else v for v in mesures)])
        # Les textes sont déjà mis en forme ; « Decimal » ne sert ici qu'à les aligner à droite.
        self.tableau.montrer([[c, "String" if i < 2 else "Decimal"] for i, c in enumerate(COLONNES)], self.lignes)
        self.resume.set_label(f"{self.titre}  ·  {nombre(n)} ligne{'s' if n > 1 else ''}  ·  double-cliquez sur une ligne pour le détail d'un champ")

    def renommer(self, ancien, nouveau):
        self.table = nouveau
        self.titre = nouveau + self.titre.removeprefix(ancien)
        self.resume.set_label(nouveau + self.resume.get_label().removeprefix(ancien))
        self.renommee(nouveau)

    def texte(self) -> str:
        return tsv([[c, "String"] for c in COLONNES], self.lignes)
