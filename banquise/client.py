"""Lien entre la fenêtre et les processus de calcul."""

from __future__ import annotations

import json
import os
import sys
from collections import deque

from gi.repository import Gio, GLib

from . import config, plateforme


def _lancer() -> Gio.Subprocess:
    lanceur = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE)
    # Dans un paquet Nix, le chemin des modules n'est connu que de ce processus.
    lanceur.setenv("PYTHONPATH", os.pathsep.join(p for p in sys.path if p), True)
    if cache := config.lire("cache"):
        lanceur.setenv("BANQUISE_CACHE", cache, True)
    # -P : un fichier du dossier courant ne doit pas masquer un module.
    return lanceur.spawnv([sys.executable, "-P", "-m", "banquise.moteur"])


class Client:
    """Un processus de calcul et sa file de requêtes, traitées dans l'ordre."""

    PATIENCE = 1500  # ms avant d'interrompre un calcul devenu inutile

    def __init__(self, sur_activite=lambda actif: None, sur_mots=lambda mots: None):
        self.sur_activite, self.sur_mots = sur_activite, sur_mots
        self.file: deque = deque()
        self.en_cours = None
        self.numero = 0
        self.processus = None

    def demander(self, requete: dict, rappel, canal: str | None = None):
        """Sur un même canal, une requête plus récente remplace la précédente."""
        self.numero += 1
        demande = {"id": self.numero, "canal": canal, "requete": requete, "rappel": rappel}
        if canal:
            self.file = deque(d for d in self.file if d["canal"] != canal)
        self.file.append(demande)
        courant = self.en_cours
        if courant and canal and courant["canal"] == canal:
            courant["rappel"] = None
            GLib.timeout_add(self.PATIENCE, self._interrompre_si, courant["id"])
        self._avancer()

    def _interrompre_si(self, numero):
        if self.en_cours and self.en_cours["id"] == numero and self.file:
            self._tuer()
            self._avancer()
        return GLib.SOURCE_REMOVE

    def annuler(self):
        """Arrête le calcul en cours et vide la file."""
        abandons = [d for d in (self.en_cours, *self.file) if d and d["rappel"]]
        self.file.clear()
        self._tuer()
        for d in abandons:
            d["rappel"]({"echec": {"message": "Calcul annulé", "annule": True}})

    def oublier(self):
        """Abandonne tout sans prévenir, et n'arrête le processus que s'il calcule."""
        self.file.clear()
        if self.en_cours:
            self._tuer()

    def _tuer(self):
        if self.processus:
            self.processus.force_exit()
        self.processus = None
        self.en_cours = None
        self.sur_activite(False)

    fermer = _tuer

    def _avancer(self):
        if self.en_cours or not self.file:
            return
        if self.processus is None:
            self.processus = _lancer()
            flux = Gio.DataInputStream.new(self.processus.get_stdout_pipe())
            self._lire(self.processus, flux)
        self.en_cours = self.file.popleft()
        self.sur_activite(True)
        texte = json.dumps({"id": self.en_cours["id"], **self.en_cours["requete"]}) + "\n"
        # Une seule requête à la fois : le moteur attend la suite, l'écriture ne bloque pas.
        try:
            self.processus.get_stdin_pipe().write_all(texte.encode(), None)
        except GLib.Error:
            pass  # l'arrêt du processus est signalé par la lecture

    def _lire(self, processus, flux):
        flux.read_line_async(GLib.PRIORITY_DEFAULT, None, self._lu, processus)

    def _lu(self, flux, resultat, processus):
        try:
            ligne, _ = flux.read_line_finish_utf8(resultat)
        except GLib.Error:
            ligne = None
        if processus is not self.processus:
            return
        if ligne is None:
            self._mort(processus)
            return
        self._lire(processus, flux)
        r = json.loads(ligne)
        if r["id"] == 0:
            self.sur_mots(r["mots"])
            return
        demande, self.en_cours = self.en_cours, None
        self.sur_activite(False)
        self._avancer()
        if demande and demande["rappel"]:
            demande["rappel"](r)

    def _mort(self, processus):
        """Le processus s'est arrêté seul : le plus souvent par manque de mémoire."""
        processus.wait(None)
        tue = processus.get_if_signaled()
        demande, self.en_cours, self.processus = self.en_cours, None, None
        self.sur_activite(False)
        message = "Le calcul s'est arrêté de façon inattendue."
        if tue and processus.get_term_sig() == 9:
            message = "Le calcul a manqué de mémoire."
            if ".over(" in (demande or {}).get("requete", {}).get("code", ""):
                message += " Remplacez la formule « PAR » par « Regrouper », puis « Joindre » : c'est beaucoup plus léger."
        if plateforme.WINDOWS:  # la cause n'y est pas donnée
            message = "Le calcul s'est arrêté, le plus souvent par manque de mémoire."
        self._avancer()
        if demande and demande["rappel"]:
            demande["rappel"]({"echec": {"message": message, "memoire": True}})


class Tache:
    """Un long travail dans son propre processus : conversion ou export."""

    def __init__(self, requete: dict, rappel):
        self.client = Client()
        self.fini = False

        def termine(r):
            self.fini = True
            self.client.fermer()
            rappel(r)

        self.client.demander(requete, termine)

    @property
    def pid(self) -> int | None:
        p = self.client.processus
        ident = p.get_identifier() if p else None
        return int(ident) if ident else None

    def lus(self) -> int:
        """Octets lus par le processus, pour la barre de progression."""
        try:
            return plateforme.octets_lus(self.pid) if self.pid else 0
        except (OSError, ValueError, IndexError):
            return 0

    def annuler(self):
        self.client.annuler()
