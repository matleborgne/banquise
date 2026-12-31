import faulthandler
import os
import sys


def _journal_windows():
    """Sans console, les erreurs vont dans un fichier que l'on peut envoyer."""
    from . import config

    chemin = os.path.join(os.path.dirname(os.path.dirname(config._chemin())), "erreurs.txt")
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    f = open(chemin, "w", encoding="utf-8", buffering=1)
    os.dup2(f.fileno(), 2)
    sys.stdout = sys.stderr = f
    faulthandler.enable(f)


def main() -> int:
    if sys.platform == "win32" and sys.stderr is None:
        _journal_windows()
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("GtkSource", "5")
    from .application import Application

    return Application().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
