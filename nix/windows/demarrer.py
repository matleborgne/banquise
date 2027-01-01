"""Version « light » : vérifie le Python de l'ordinateur, puis lance l'application avec lui.

Les codes de sortie 10 à 12 sont expliqués à l'utilisateur par Banquise.exe.
"""

import os
import re
import sys
import sysconfig
from importlib import metadata, util

SANS_POLARS, VIEUX_POLARS, MAUVAIS_PYTHON = 10, 11, 12

if not (3, 12) <= sys.version_info[:2] <= (3, 15) or sysconfig.get_platform() != "win-amd64" or sysconfig.get_config_var("Py_GIL_DISABLED"):
    sys.exit(MAUVAIS_PYTHON)
if util.find_spec("polars") is None:
    sys.exit(SANS_POLARS)
try:
    version = metadata.version("polars")
except metadata.PackageNotFoundError:
    import polars

    version = polars.__version__
if tuple(map(int, re.findall(r"\d+", version)[:2])) < (2, 2):
    sys.exit(VIEUX_POLARS)

ici = os.path.dirname(os.path.abspath(__file__))
os.add_dll_directory(os.path.join(ici, "Library", "bin"))
sys.path.insert(0, os.path.join(ici, "modules"))

from banquise.__main__ import main  # noqa: E402

sys.exit(main())
