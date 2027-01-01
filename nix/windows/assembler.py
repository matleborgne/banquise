"""Réunit les composants Windows en un dossier, sans ce qui ne sert qu'à programmer.

    assembler.py complet|light DOSSIER composant…

En version « light », Python et Polars sont ceux de l'ordinateur : les modules
vont dans application/modules, avec le lien vers GTK pour chaque Python accepté.
"""

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import zipfile

INUTILES = [
    "*.pdb", "*.lib", "*.la", "*.gir", "*/__pycache__/*", "include/*", "libs/*", "tools/*", "scripts/*", "etc/conda/*", "share/*", "menu/*",
    "library/include/*", "library/ssl/*", "library/etc/fonts/*", "library/lib/pkgconfig/*", "library/lib/cmake/*", "library/lib/python*",
    "library/share/doc/*", "library/share/gtk-doc/*", "library/share/man/*", "library/share/gir-1.0/*", "library/share/gettext/*", "library/share/aclocal/*",
    "library/share/info/*", "library/share/bash-completion/*", "library/share/glib-2.0/codegen/*", "library/share/glib-2.0/gdb/*", "library/share/gdb/*",
    "library/share/gtk-4.0/gtk4builder*", "library/share/applications/*", "library/share/metainfo/*", "library/share/icu/*", "library/bin/icutest*", "library/bin/api-ms-win-*",
    "lib/test/*", "lib/idlelib/*", "lib/tkinter/*", "lib/turtledemo/*", "lib/ensurepip/*", "lib/lib2to3/*", "dlls/_test*", "dlls/_ctypes_test*", "dlls/_tkinter*", "python.exe", "pythonw.exe", "venvlauncher*",
    "library/share/glib-2.0/schemas/org.gtk.demo4*",
]
# Dans Library/bin, seuls servent les bibliothèques et les deux programmes qui lancent le moteur de calcul.
PROGRAMMES = {"gspawn-win64-helper.exe", "gspawn-win64-helper-console.exe"}


def garder(chemin: str, light: bool) -> bool:
    c = chemin.lower()
    if light and not c.startswith(("library/", "lib/site-packages/", "fonts/")):
        return False
    if any(fnmatch.fnmatchcase(c, m) for m in INUTILES):
        return False
    if c.startswith("fonts/"):
        return "adwaita" in c
    if c.startswith("library/bin/"):
        return c.endswith(".dll") or os.path.basename(c) in PROGRAMMES
    if c.startswith("library/share/locale/"):
        return c.split("/")[3].startswith(("fr", "locale"))
    return True


def principal(genre, dossier, composants):
    light = genre == "light"
    application = os.path.join(dossier, "application")
    vus: dict[str, str] = {}  # Windows confond Lib et lib : une seule écriture pour chaque dossier
    for archive in composants:
        nom = os.path.basename(archive).split("-", 1)[1].removesuffix(".conda").removesuffix(".whl")  # sans l'empreinte de Nix
        travail = os.path.abspath("travail")
        shutil.rmtree(travail, ignore_errors=True)
        roue = archive.endswith(".whl")
        with zipfile.ZipFile(archive) as z:
            z.extractall(f"{travail}/pkg/site-packages" if roue else travail)
        for partie in () if roue else ("pkg", "info"):
            os.makedirs(f"{travail}/{partie}")
            f = next(f"{travail}/{x}" for x in os.listdir(travail) if x.startswith(partie + "-") and x.endswith(".tar.zst"))
            subprocess.run(["tar", "--zstd", "-xf", f, "-C", f"{travail}/{partie}"], check=True)
        licences = f"{travail}/info/info/licenses"
        if os.path.isdir(licences):
            shutil.copytree(licences, os.path.join(dossier, "licences", nom), dirs_exist_ok=True, copy_function=shutil.copyfile)
        racine = f"{travail}/pkg"
        for d, _, fichiers in os.walk(racine):
            for x in fichiers:
                chemin = os.path.relpath(os.path.join(d, x), racine).replace(os.sep, "/")
                if chemin.startswith("site-packages/"):
                    chemin = "Lib/" + chemin
                chemin = re.sub("^lib/python/site-packages/", "Lib/site-packages/", chemin)  # rangement de conda pour Python 3.15
                if not garder(chemin, light):
                    continue
                if light:
                    chemin = re.sub("^Lib/site-packages/", "modules/", chemin, flags=re.I)
                morceaux, ici = chemin.split("/"), ""
                for i, m in enumerate(morceaux):
                    ici = f"{ici}/{m}" if ici else m
                    ici = ("Lib" if i == 0 and m.lower() == "lib" else vus.setdefault(ici.lower(), ici))
                cible = os.path.join(application, ici)
                os.makedirs(os.path.dirname(cible), exist_ok=True)
                shutil.copyfile(os.path.join(d, x), cible)
    shutil.rmtree("travail", ignore_errors=True)


principal(sys.argv[1], sys.argv[2], sys.argv[3:])
