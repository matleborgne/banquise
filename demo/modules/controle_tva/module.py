"""Contrôle de TVA : un exemple de module complet, avec sa propre vue.

`vue(banquise)` rend un widget GTK. `banquise` donne les tables ouvertes et lance les fonctions de calculs.py :
voir « Écrire un module » dans la notice.
"""

from gi.repository import Gtk

BANQUISE = {
    "genre": "complet",
    "titre": "Contrôle de TVA",
    "aide": "Une vue d'ensemble : les totaux par taux, et les lignes dont la TVA ne correspond à aucun taux",
    "auteur": "Démonstration Banquise",
    "version": "1.0",
}


def vue(banquise):
    return ControleTva(banquise)


class ControleTva(Gtk.Box):
    def __init__(self, banquise):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=12, margin_start=18, margin_end=18)
        self.banquise = banquise

        self.choix = banquise.choix_champs({"ht": "Montant hors taxe", "tva": "Montant de la TVA"}, self.calculer)
        self.append(self.choix)

        self.bilan = Gtk.Label(xalign=0, wrap=True, css_classes=["title-2"])
        self.append(self.bilan)

        self.append(Gtk.Label(label="Par taux", xalign=0, css_classes=["heading"]))
        self.totaux = banquise.tableau()
        self.totaux.set_vexpand(False)
        self.totaux.set_size_request(-1, 190)
        self.append(self.totaux)

        ligne = Gtk.Box(spacing=12)
        ligne.append(Gtk.Label(label="Lignes à vérifier, du plus grand écart au plus petit", xalign=0, hexpand=True, css_classes=["heading"]))
        self.ouvrir = Gtk.Button(label="Ouvrir ces lignes dans un onglet", sensitive=False)
        self.ouvrir.connect("clicked", lambda *_: banquise.ajouter_table("a_verifier", self.choix.table(), "tva_a_verifier", **self.choix.champs()))
        ligne.append(self.ouvrir)
        self.append(ligne)
        self.anomalies = banquise.tableau()
        self.append(self.anomalies)
        self.calculer()

    def calculer(self):
        """Appelée quand on choisit une autre table ou un autre champ, et quand les données changent."""
        self.ouvrir.set_sensitive(False)
        for tableau in (self.totaux, self.anomalies):
            tableau.montrer([], [])
        if not self.choix.complet():
            self.bilan.set_label("Ouvrez une table qui contient un montant hors taxe et un montant de TVA")
            return
        self.bilan.set_label("Calcul…")
        self.banquise.calculer("par_taux", self.choix.table(), self.montrer_totaux, **self.choix.champs())
        self.banquise.calculer("a_verifier", self.choix.table(), self.montrer_anomalies, **self.choix.champs())

    def montrer_totaux(self, resultat):
        if resultat.erreur:
            self.bilan.set_label(resultat.erreur)
            return
        self.totaux.montrer(resultat.colonnes, resultat.lignes)
        lignes = sum(x["lignes"] for x in resultat.dictionnaires())
        fausses = sum(x["a_verifier"] for x in resultat.dictionnaires())
        self.bilan.set_label(f"{fausses} ligne{'s' if fausses > 1 else ''} à vérifier sur {lignes}" if fausses else f"Les {lignes} lignes sont correctes")
        self.ouvrir.set_sensitive(fausses > 0)

    def montrer_anomalies(self, resultat):
        if not resultat.erreur:
            self.anomalies.montrer(resultat.colonnes, resultat.lignes)
