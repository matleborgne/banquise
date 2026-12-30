"""Fenêtres de statistiques : une colonne, ou toute la vue."""

from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from . import formats
from .affichage import cellule, nombre, tsv
from .operations import libelle_type
from .outils import FenetreOutil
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


COLONNES = ["Colonne", "Type", "Remplies", "Vides", "Vides (%)", "Différentes (environ)", "Somme", "Moyenne", "Écart-type", "Minimum", "Maximum"]


class StatistiquesVue(FenetreOutil):
    """Une ligne par colonne de la vue ; `detail(colonne)` ouvre les statistiques d'une seule."""

    def __init__(self, titre, r, codes, detail, copier):
        super().__init__(titre, 1280, 720, "stats_vue", exclusive=False)
        n = r["lignes"]
        lignes = []
        for c in r["colonnes"]:
            m, t, code = c["mesures"], c["type"], codes.get(c["nom"], "")
            vides = m["vides"]
            lignes.append([
                c["nom"], libelle_type(t), nombre(n - vides), nombre(vides), formats.nombre("0,0 %")(vides / n if n else 0)[0],
                ecrire_mesure(m.get("differentes"), "Int64"),
                *(ecrire_mesure(m.get(k), t, code) for k in ("somme", "moyenne", "ecart")),
                *(ecrire_mesure(m.get(k), t, code) for k in ("minimum", "maximum")),
            ])
        # Les textes sont déjà mis en forme ; « Decimal » ne sert ici qu'à les aligner à droite.
        colonnes = [[c, "String" if i < 2 else "Decimal"] for i, c in enumerate(COLONNES)]
        self.tableau = Tableau(sur_double_clic=lambda _c, _t, _v: detail(lignes[self.tableau.grille.case[0]][0]), types=False)
        self.tableau.montrer(colonnes, lignes)
        resume = Gtk.Label(
            label=f"{nombre(n)} ligne{'s' if n > 1 else ''}  ·  {len(r['colonnes'])} colonnes  ·  double-clique sur une ligne pour le détail",
            xalign=0, wrap=True, css_classes=["pied-stats"],
        )
        bouton = Gtk.Button(label="Copier", tooltip_text="Copier ce tableau, pour le coller dans un tableur")
        bouton.connect("clicked", lambda *_: copier(tsv([[c, "String"] for c in COLONNES], lignes)))
        barre = Adw.HeaderBar()
        barre.pack_start(bouton)
        vue = Adw.ToolbarView(content=self.tableau)
        vue.add_top_bar(barre)
        vue.add_top_bar(resume)
        self.set_content(vue)
