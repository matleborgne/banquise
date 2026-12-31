"""Processus de calcul : exécute le script et renvoie des aperçus.

Il tourne à part de l'interface. S'il manque de mémoire ou si l'utilisateur
annule, il est arrêté sans que la fenêtre ni le script en souffrent.

Dialogue : une requête JSON par ligne sur l'entrée, une réponse par ligne sur
la sortie.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
from collections import OrderedDict
from decimal import Decimal

FICHIER = "<script>"
LIGNES_MAX_EXCEL = 1_048_575


def dossier_cache() -> str:
    base = os.environ.get("BANQUISE_CACHE")
    if not base:
        base = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "banquise")
    os.makedirs(base, mode=0o700, exist_ok=True)
    return base


def _regler_polars():
    """Les tris et jointures trop gros débordent dans le dossier de cache."""
    debordement = os.path.join(dossier_cache(), "debordement")
    os.makedirs(debordement, mode=0o700, exist_ok=True)
    for pid in os.listdir(debordement):
        # Un calcul interrompu laisse ses fichiers temporaires, rangés par processus.
        if pid.isdigit() and not os.path.exists(f"/proc/{pid}"):
            shutil.rmtree(os.path.join(debordement, pid), ignore_errors=True)
    libre = shutil.disk_usage(debordement).free
    os.environ.setdefault("POLARS_OOC_SPILL_DIR", debordement)
    os.environ.setdefault("POLARS_OOC_DISK_BUDGET_MB", str(int(libre * 0.8 / 1e6)))
    # Si la mémoire manque, le noyau doit choisir ce processus et pas le bureau.
    with contextlib.suppress(OSError), open("/proc/self/oom_score_adj", "w") as f:
        f.write("1000")


_regler_polars()
import polars as pl  # noqa: E402

from .conversion import deviner  # noqa: E402

# --- Copie Parquet des fichiers sources -------------------------------------


class Marque(str):
    """Chemin d'un fichier à transcoder, au lieu de la copie que ferait en_utf8."""


def _prefixe_source(noeud: ast.AST) -> tuple[ast.expr, str, str] | None:
    """Partie d'une expression qui ne fait que lire un fichier : (expression, chemin, encodage)."""
    if not (isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Attribute)):
        return None
    methode, dessous = noeud.func.attr, noeud.func.value
    if isinstance(dessous, ast.Name) and dessous.id == "pl":
        if methode not in ("scan_csv", "read_excel") or not noeud.args:
            return None
        a, encodage = noeud.args[0], "utf-8"
        if isinstance(a, ast.Call) and isinstance(a.func, ast.Name) and a.func.id == "en_utf8" and len(a.args) == 2:
            a, enc = a.args
            if not (isinstance(enc, ast.Constant) and isinstance(enc.value, str)):
                return None
            encodage = enc.value
        if not (isinstance(a, ast.Constant) and isinstance(a.value, str)):
            return None
        # Les options doivent être fixes, sinon la copie pourrait être périmée.
        for reste in (*noeud.args[1:], *(k.value for k in noeud.keywords)):
            if any(isinstance(n, ast.Name) and n.id != "pl" or isinstance(n, (ast.Call, ast.Lambda)) for n in ast.walk(reste)):
                return None
        return noeud, a.value, encodage
    interieur = _prefixe_source(dessous)
    if interieur is None or interieur[0] is not dessous:
        return interieur
    if methode == "lazy" and not noeud.args and not noeud.keywords:
        return noeud, *interieur[1:]
    if methode == "with_columns" and noeud.args and not noeud.keywords and all(map(_est_date, noeud.args)):
        return noeud, *interieur[1:]
    return interieur


def _est_date(n: ast.expr) -> bool:
    texte = ast.unparse(n)
    return isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("to_date", "to_datetime") and (
        texte.startswith("pl.col(") and all(isinstance(a, ast.Constant) for a in n.args) and texte.count("(") == 2
    )


def cle_cache(expression: str, chemin: str) -> str:
    s = os.stat(chemin)
    return hashlib.sha256(f"1|{expression}|{os.path.abspath(chemin)}|{s.st_size}|{s.st_mtime_ns}".encode()).hexdigest()[:32]


def fichier_cache(cle: str) -> str:
    return os.path.join(dossier_cache(), f"{cle}.parquet")


class _Remplacer(ast.NodeTransformer):
    """Remplace la lecture d'un fichier par celle de sa copie Parquet."""

    def __init__(self):
        self.sources = []

    def visit_Call(self, noeud):
        trouve = _prefixe_source(noeud)
        if trouve is None or trouve[0] is not noeud:
            return self.generic_visit(noeud)
        _, chemin, encodage = trouve
        if not os.path.exists(chemin):
            return noeud
        expression = ast.unparse(noeud)
        cle = cle_cache(expression, chemin)
        parquet = fichier_cache(cle)
        pret = os.path.exists(parquet)
        self.sources.append(
            {"cle": cle, "expression": expression, "chemin": chemin, "encodage": encodage, "taille": os.path.getsize(chemin), "pret": pret}
        )
        if not pret:
            return noeud
        os.utime(parquet)  # date de dernier usage, pour le nettoyage
        lecture = f"pl.scan_parquet({parquet!r})" + ("" if _est_lazy(noeud) else ".collect()")
        return ast.copy_location(_situer(ast.parse(lecture, mode="eval").body, noeud), noeud)


def _situer(nouveau, modele):
    for n in ast.walk(nouveau):
        ast.copy_location(n, modele)
    return nouveau


def _est_lazy(noeud) -> bool:
    return "pl.read_excel" not in ast.unparse(noeud) or noeud.func.attr == "lazy"


def nettoyer_cache(garder: set[str], maximum: int | None = None):
    """Supprime les restes, puis les copies les plus anciennes au-delà de la taille choisie."""
    dossier = dossier_cache()
    for nom in os.listdir(dossier):
        # Restes d'un calcul interrompu, dont le processus n'existe plus.
        morceaux = nom.split(".")
        if nom.endswith((".partiel", ".utf8.csv")) and not os.path.exists(f"/proc/{morceaux[2]}"):
            os.unlink(os.path.join(dossier, nom))
        elif nom.endswith(".debut.csv") and morceaux[0] not in garder:
            os.unlink(os.path.join(dossier, nom))
    fichiers = []
    for nom in os.listdir(dossier):
        chemin = os.path.join(dossier, nom)
        if nom.endswith(".parquet") and nom.split(".")[0] not in garder:
            with contextlib.suppress(FileNotFoundError):
                s = os.stat(chemin)
                fichiers.append((s.st_mtime, s.st_size, chemin))
    total = sum(f[1] for f in fichiers)
    for _, taille, chemin in sorted(fichiers):
        if maximum is not None and total <= maximum:
            break
        with contextlib.suppress(FileNotFoundError):
            os.unlink(chemin)
        total -= taille


# --- Erreurs ---------------------------------------------------------------


def expliquer(e: BaseException) -> dict:
    """Message en français, et colonne en cause quand elle est connue."""
    import re

    brut = str(e).strip()
    premiere = brut.splitlines()[0] if brut else type(e).__name__
    r = {"message": f"{type(e).__name__} : {premiere}", "brut": brut}
    if m := re.search(r"could not parse `(.*?)` as dtype `(\w+)` at column '(.*?)'", brut):
        r |= {"message": f"La colonne « {m[3]} » contient « {m[1]} », qui n'est pas un nombre.", "colonne": m[3], "lecture": True}
    elif m := re.search(r"conversion from `(\w+)` to `(\w+).*?` failed in column '(.*?)' for (\d+) out of (\d+) values?: \[(.*?)\]", brut):
        r |= {"message": f"La colonne « {m[3]} » contient des valeurs impossibles à convertir : {m[6]}", "colonne": m[3], "lecture": True}
    elif isinstance(e, pl.exceptions.ColumnNotFoundError):
        m = re.search(r'unable to find column "(.*?)"', brut) or re.match(r'"(.*?)" not found', brut)
        nom = m[1] if m else premiere.strip('"')
        r["message"] = f"La colonne « {nom} » n'existe pas à cette étape."
    elif isinstance(e, NameError) and e.name:
        r["message"] = f"« {e.name} » n'existe pas à cette étape."
    elif isinstance(e, FileNotFoundError):
        r["message"] = f"Fichier introuvable : {e.filename or premiere}"
    elif "invalid utf-8" in brut:
        r |= {"message": "Le fichier n'est pas entièrement en UTF-8. Rouvrez-le avec l'encodage Windows (cp1252).", "encodage": True}
    elif "more fields than defined" in brut:
        r["message"] = "Une ligne du fichier a plus de colonnes que l'en-tête. Vérifiez le séparateur."
    elif isinstance(e, pl.exceptions.DuplicateError):
        r["message"] = f"Deux colonnes porteraient le même nom : {premiere}"
    elif m := re.search(r"`(\w+)` operation not supported for dtype `(\w+)`", brut):
        r["message"] = f"Le calcul « {m[1]} » n'existe pas pour une colonne de type « {m[2]} »."
    elif isinstance(e, (pl.exceptions.SchemaError, pl.exceptions.InvalidOperationError)):
        r["message"] = f"Types incompatibles : {premiere}"
    elif isinstance(e, OSError) and e.errno == 28 or "No space left" in brut or "OUT_OF_DISK" in brut:
        r["message"] = "Il n'y a plus assez de place sur le disque."
    return r


def _ligne(e: BaseException) -> int | None:
    lignes = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == FICHIER]
    return lignes[-1] if lignes else None


# --- Exécution -------------------------------------------------------------


def _pure(noeud: ast.stmt, ns: dict) -> bool:
    """Vrai si l'instruction ne peut pas modifier un objet déjà calculé."""
    if not (isinstance(noeud, ast.Assign) and isinstance(noeud.targets[0], ast.Name)):
        return False
    for n in ast.walk(noeud.value):
        if isinstance(n, (ast.Lambda, ast.NamedExpr, ast.Await, ast.Yield, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)):
            return False
        if isinstance(n, ast.Name) and n.id != "pl" and not isinstance(ns.get(n.id), pl.LazyFrame):
            return False
        if isinstance(n, ast.Attribute) and n.attr.startswith(("map_", "pipe", "collect", "sink")):
            return False
    return True


class Session:
    """Garde l'état après chaque instruction pour ne rejouer que la fin."""

    MAXIMUM = 400
    APERCUS = 12

    def __init__(self):
        self.etats: OrderedDict[str, dict] = OrderedDict()
        self.apercus: OrderedDict[tuple, dict] = OrderedDict()

    def oublier(self):
        self.etats.clear()
        self.apercus.clear()

    def apercu(self, cle: str, ns: dict, table: str, limite: int) -> dict:
        """Premières lignes d'une table. Un aperçu déjà calculé n'est pas refait."""
        k = (cle, table, limite)
        if k not in self.apercus:
            df = _calculer(ns[table].head(limite))
            self.apercus[k] = {
                "table": table,
                "colonnes": [[n, str(d)] for n, d in df.schema.items()],
                "lignes": [[_valeur(v) for v in ligne] for ligne in df.rows()],
            }
            while len(self.apercus) > self.APERCUS:
                self.apercus.popitem(last=False)
        self.apercus.move_to_end(k)
        return self.apercus[k]

    def executer(self, code: str, jusqua: int | None = None) -> dict:
        """Exécute les instructions, ou celles qui finissent avant la ligne `jusqua`."""
        sources, sortie, erreur = [], io.StringIO(), None
        ns = {"__name__": "__main__", "__builtins__": __builtins__}
        try:
            arbre = ast.parse(code)
        except SyntaxError as e:
            return {"ns": ns, "sources": [], "sortie": "", "cle": "", "erreur": {"message": f"Python ne comprend pas cette ligne : {e.msg}", "ligne": e.lineno}}
        empreinte, plan = hashlib.sha256(), []
        for noeud in arbre.body:
            if jusqua is not None and noeud.end_lineno > jusqua:
                break
            r = _Remplacer()
            nouveau = r.visit(copy.deepcopy(noeud))
            sources += r.sources
            empreinte.update((ast.dump(nouveau) + "\n").encode())
            for s in r.sources:
                empreinte.update(s["cle"].encode())
            plan.append((noeud, nouveau, empreinte.hexdigest()))
        depart = max((i + 1 for i, (_, _, cle) in enumerate(plan) if cle in self.etats), default=0)
        if depart:
            cle = plan[depart - 1][2]
            self.etats.move_to_end(cle)
            ns = dict(self.etats[cle]["ns"])
            sortie.write(self.etats[cle]["sortie"])
        faite = plan[depart - 1][2] if depart else ""
        for noeud, nouveau, cle in plan[depart:]:
            pure = _pure(noeud, ns)
            try:
                self._instruction(nouveau, ns, sortie)
            except (Exception, SystemExit) as e:
                erreur = expliquer(e) | {"ligne": _ligne(e) or noeud.lineno}
                if not pure:
                    self.etats.clear()
                break
            if not pure:
                # Elle a pu modifier un objet partagé avec les états précédents.
                self.etats.clear()
                self.apercus.clear()
            self.etats[cle] = {"ns": dict(ns), "sortie": sortie.getvalue()}
            faite = cle
            while len(self.etats) > self.MAXIMUM:
                self.etats.popitem(last=False)
        return {"ns": ns, "sources": sources, "sortie": sortie.getvalue(), "erreur": erreur, "cle": faite}

    @staticmethod
    def _instruction(noeud: ast.stmt, ns: dict, sortie: io.StringIO):
        with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(sortie):
            if isinstance(noeud, ast.Expr):
                valeur = eval(compile(ast.Expression(noeud.value), FICHIER, "eval"), ns)
                if valeur is not None:
                    print(valeur)
            else:
                exec(compile(ast.Module([noeud], []), FICHIER, "exec"), ns)
        if isinstance(noeud, ast.FunctionDef) and noeud.name == "en_utf8":
            # Dans l'application, la copie se fait au moment de la conversion.
            ns["en_utf8"] = lambda chemin, encodage: Marque(_echantillon_utf8(chemin, encodage))
        if isinstance(noeud, ast.Assign) and isinstance(noeud.targets[0], ast.Name):
            v = ns[noeud.targets[0].id]
            if isinstance(v, pl.LazyFrame):
                try:
                    v.collect_schema()  # une erreur de colonne est signalée à sa ligne
                except Exception as e:
                    e.__traceback__ = None
                    raise


def _echantillon_utf8(chemin: str, encodage: str) -> str:
    """Début du fichier en UTF-8 : sert d'aperçu en attendant la conversion."""
    cle = cle_cache(encodage, chemin)
    copie = os.path.join(dossier_cache(), f"{cle}.debut.csv")
    if not os.path.exists(copie):
        with open(chemin, encoding=encodage, newline="") as f:
            texte = f.read(4_000_000)
            if f.read(1):
                texte = texte[: texte.rfind("\n") + 1]
        with open(copie, "w", encoding="utf-8", newline="") as f:
            f.write(texte)
    return copie


# --- Valeurs vers JSON -----------------------------------------------------


def _valeur(v):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v if len(v) <= 2000 else v[:2000] + "…"
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return str(v)[:500]


def _schema(t) -> list:
    s = t.collect_schema() if isinstance(t, pl.LazyFrame) else t.schema
    return [[n, str(d)] for n, d in s.items()]


def _tables(ns: dict) -> list[str]:
    return [k for k, v in ns.items() if isinstance(v, (pl.LazyFrame, pl.DataFrame)) and not k.startswith("_")]


def _calculer(lf) -> pl.DataFrame:
    return lf.collect(engine="streaming") if isinstance(lf, pl.LazyFrame) else lf


SESSION = Session()


def op_executer(q: dict) -> dict:
    t0 = time.perf_counter()
    if q.get("forcer"):
        SESSION.oublier()
    r = SESSION.executer(q["code"], q.get("jusqua"))
    ns, tables = r["ns"], []
    for nom in _tables(r["ns"]):
        try:
            tables.append({"nom": nom, "colonnes": _schema(ns[nom])})
        except Exception as e:
            r["erreur"] = r["erreur"] or expliquer(e)
    reponse = {"tables": tables, "sources": r["sources"], "sortie": r["sortie"][-20000:], "erreur": r["erreur"], "apercu": None}
    noms = [t["nom"] for t in tables]
    table = q.get("table")
    if table not in noms:
        table = noms[-1] if noms and not q.get("strict") else None
    if table and q.get("limite", 100):
        try:
            reponse["apercu"] = SESSION.apercu(r["cle"], ns, table, q.get("limite", 100))
        except Exception as e:
            reponse["erreur"] = reponse["erreur"] or expliquer(e) | {"table": table}
    reponse["duree"] = time.perf_counter() - t0
    return reponse


def _table(q):
    r = SESSION.executer(q["code"], q.get("jusqua"))
    if any(not s["pret"] and s["encodage"] != "utf-8" for s in r["sources"]):
        raise ValueError("Ce fichier est encore en cours de préparation. Réessayez quand la barre de progression a disparu.")
    if q["table"] not in r["ns"]:
        raise NameError(q["table"], name=q["table"])
    lf = r["ns"][q["table"]].lazy()
    return lf.select(q["colonnes"]) if q.get("colonnes") else lf


def op_compter(q):
    return {"lignes": _calculer(_table(q).select(pl.len())).item()}


def op_total(q):
    """Lignes de la table et, si demandé, lignes qu'elle avait avant son premier filtre."""
    r = {"lignes": op_compter(q)["lignes"], "avant": None}
    if q.get("avant"):
        r["avant"] = op_compter(q | {"jusqua": q["avant"]})["lignes"]
    return r


def op_resumer(q):
    """Vides de chaque colonne, avec somme et moyenne d'un nombre, première et dernière valeur d'une date."""
    lf, calculs = _table(q).select(q["resumer"]), [pl.len().alias("n")]
    for i, (nom, genre) in enumerate(lf.collect_schema().items()):
        c = pl.col(nom)
        m = {"vides": c.null_count()}
        if genre.is_numeric():
            m |= {"somme": c.sum(), "moyenne": c.mean()}
        elif genre in (pl.Date, pl.Datetime):
            m |= {"premiere": c.min(), "derniere": c.max()}
        calculs += [e.alias(f"{i}:{k}") for k, e in m.items()]
    ligne = _calculer(lf.select(calculs)).row(0, named=True)
    mesures = [{k.partition(":")[2]: _valeur(v) for k, v in ligne.items() if k.startswith(f"{i}:")} for i in range(len(q["resumer"]))]
    return {"lignes": ligne["n"], "colonnes": mesures}


def op_valeurs(q):
    """Valeurs différentes d'une colonne, les plus fréquentes d'abord."""
    lf, maximum = _table(q), q.get("maximum", 200)
    c = q["colonne"]
    df = _calculer(lf.group_by(pl.col(c)).agg(pl.len().alias("__n")).sort("__n", descending=True).head(maximum + 1))
    return {"valeurs": [_valeur(v) for v in df[c].to_list()[:maximum]], "nombres": df["__n"].to_list()[:maximum], "tronque": df.height > maximum, "type": str(df[c].dtype)}


COLONNES_MAX = 200  # valeurs mises en colonnes dans un tableau croisé


def op_combinaisons(q):
    """Valeurs différentes d'une ou plusieurs colonnes, ensemble et triées : les futures colonnes d'un tableau croisé."""
    lf, noms = _table(q | {"colonnes": None}), q["colonnes"]
    schema = lf.collect_schema()
    for c in noms:
        if schema[c].is_float() or schema[c].is_decimal() or schema[c].is_nested() or schema[c].is_temporal() and schema[c] != pl.Date:
            raise ValueError(f"« {c} » ne peut pas aller en colonnes : convertissez-la d'abord en texte, en entier ou en date")
    df = _calculer(lf.select(noms).unique().head(COLONNES_MAX + 1))
    if df.height > COLONNES_MAX:
        raise ValueError(f"Trop de valeurs différentes à mettre en colonnes : {COLONNES_MAX} au plus. Filtrez-les, ou mettez le champ en lignes")
    return {"valeurs": [[_valeur(v) for v in x] for x in df.sort(noms, nulls_last=True).rows()], "types": [str(schema[c]) for c in noms]}


def op_format_date(q):
    """Format de date le plus probable d'une colonne de textes ou de nombres, d'après ses premières valeurs."""
    c = pl.col(q["colonne"])
    lf = _table(q).select(c).filter(c.is_not_null()).head(2000)
    if lf.collect_schema()[q["colonne"]].is_float():
        entiers = _calculer(lf.select((c == c.round()).all())).item()
        lf = lf.select(c.cast(pl.Int64, strict=False)) if entiers else lf
    valeurs = _calculer(lf.select(c.cast(pl.String))).to_series().to_list()
    return {"format": deviner(valeurs), "exemples": valeurs[:3]}


DIFFERENTES_MAX = 1_000_000  # au-delà, regrouper demanderait trop de mémoire


def op_choix(q):
    """Valeurs différentes d'une colonne, triées, pour un filtre à cases à cocher.

    `gardes` : conditions déjà posées sur cette colonne ; dit lesquelles des valeurs les vérifient.
    """
    c, maximum = pl.col(q["colonne"]), q.get("maximum", 5000)
    lf = _table(q).select(c)
    genre = lf.collect_schema()[q["colonne"]]
    if genre.is_nested() or genre in (pl.Binary, pl.Object):
        raise ValueError("Les valeurs de cette colonne ne se prêtent pas à un filtre")
    if texte := q.get("recherche"):
        # Les dates se cherchent comme elles s'affichent.
        ecrit = c.dt.to_string("%d/%m/%Y") if genre == pl.Date else c.dt.to_string("%d/%m/%Y %H:%M:%S") if genre == pl.Datetime else c.cast(pl.String)
        cherche = texte.replace(",", ".") if genre.is_numeric() else texte
        lf = lf.filter(ecrit.str.contains("(?i)" + re.sub(r"([\\.+*?()|\[\]{}^$])", r"\\\1", cherche)))
    partiel = _calculer(lf.select(c.approx_n_unique())).item() > DIFFERENTES_MAX
    df = _calculer((lf.head(DIFFERENTES_MAX) if partiel else lf).group_by(c).agg(pl.len().alias("__n")))
    total = df.height
    if genre.is_float():
        df = df.filter(c.is_not_nan() | c.is_null())
    elif genre == pl.String:
        df = df.filter((c.str.len_chars() <= 2000) | c.is_null())
    cle = c.str.to_lowercase() if genre == pl.String else c.cast(pl.String) if genre in (pl.Categorical, pl.Enum) else c
    if df.height > maximum:
        # Les plus fréquentes d'abord : ce sont celles que l'on cherche le plus souvent.
        df = df.sort("__n", descending=True).head(maximum)
    df = df.sort(cle, nulls_last=True)
    masque = pl.lit(True)
    for code in q.get("gardes", []):
        masque = masque & eval(code, {"pl": pl}).fill_null(False)
    gardees = df.lazy().select(c, masque.alias("__g")).collect()["__g"].to_list()
    valeurs = [_valeur(v) for v in df[q["colonne"]].to_list()]
    return {"valeurs": valeurs, "nombres": df["__n"].to_list(), "gardees": gardees, "tronque": partiel or df.height < total}


def op_repetees(q):
    """Nombre de références qui ont plusieurs valeurs différentes, dans une table de correspondance."""
    c, v = pl.col(q["colonne"]), pl.col(q["valeur"])
    lf = _table(q).filter(c.is_not_null()).select(c.alias("c"), v.alias("v"))
    return {"nombre": _calculer(lf.unique().group_by("c").len().filter(pl.col("len") > 1).select(pl.len())).item()}


def op_statistiques(q):
    lf, c = _table(q), pl.col(q["colonne"])
    genre = lf.collect_schema()[q["colonne"]]
    calculs = {"Lignes": pl.len(), "Vides": c.null_count(), "Valeurs différentes (environ)": c.approx_n_unique()}
    if genre.is_numeric():
        calculs |= {"Somme": c.sum(), "Moyenne": c.mean(), "Écart-type": c.std(), "Minimum": c.min(), "Maximum": c.max()}
    elif genre.is_temporal():
        calculs |= {"Minimum": c.min(), "Maximum": c.max()}
    elif genre == pl.String:
        calculs |= {"Longueur maximale": c.str.len_chars().max()}
    if genre.is_nested():
        del calculs["Valeurs différentes (environ)"]
    ligne = list(_calculer(lf.select(**calculs)).row(0))
    if not genre.is_nested():
        ligne[2] = min(ligne[2], ligne[0])  # une estimation peut dépasser le nombre de lignes
    freq = {"valeurs": [], "nombres": []}
    if not genre.is_nested() and not genre.is_float():
        freq = op_valeurs(q | {"maximum": 10})
    return {"mesures": [[n, _valeur(v)] for n, v in zip(calculs, ligne, strict=True)], "frequentes": list(zip(freq["valeurs"], freq["nombres"], strict=True))}


def op_statistiques_vue(q):
    """Mesures de toutes les colonnes, par paquets pour ménager la mémoire."""
    lf = _table(q)
    schema = lf.collect_schema()
    noms, lignes, sortie = list(schema), 0, []
    for debut in range(0, max(len(noms), 1), 25):
        calculs, paquet = [pl.len().alias("n")], noms[debut : debut + 25]
        for i, nom in enumerate(paquet):
            c, genre = pl.col(nom), schema[nom]
            m = {"vides": c.null_count()}
            if not genre.is_nested():
                m["differentes"] = c.drop_nulls().approx_n_unique()
            if genre.is_numeric():
                m |= {"somme": c.sum(), "moyenne": c.mean(), "ecart": c.std()}
            if genre.is_numeric() or genre.is_temporal() or genre == pl.String:
                m |= {"minimum": c.min(), "maximum": c.max()}
            calculs += [e.alias(f"{i}:{k}") for k, e in m.items()]
        ligne = _calculer(lf.select(calculs)).row(0, named=True)
        lignes = ligne["n"]
        for i, nom in enumerate(paquet):
            mesures = {k.partition(":")[2]: _valeur(v) for k, v in ligne.items() if k.startswith(f"{i}:")}
            if "differentes" in mesures:
                mesures["differentes"] = min(mesures["differentes"], lignes - mesures["vides"])
            sortie.append({"nom": nom, "type": str(schema[nom]), "mesures": mesures})
    return {"lignes": lignes, "colonnes": sortie}


def op_feuilles(q):
    import fastexcel

    return {"feuilles": fastexcel.read_excel(q["chemin"]).sheet_names}


def op_convertir(q):
    """Convertit un fichier source en Parquet, au fil de l'eau."""
    parquet = fichier_cache(q["cle"])
    if os.path.exists(parquet):
        return {"taille": os.path.getsize(parquet)}
    partiel = f"{parquet}.{os.getpid()}.partiel"
    temporaire = None
    try:
        ns = {"pl": pl}
        if q["encodage"] != "utf-8":
            temporaire = f"{parquet}.{os.getpid()}.utf8.csv"

            def en_utf8(chemin, encodage):
                with open(chemin, encoding=encodage, newline="") as e, open(temporaire, "w", encoding="utf-8", newline="") as s:
                    while bloc := e.read(1 << 24):
                        s.write(bloc)
                return temporaire

            ns["en_utf8"] = en_utf8
        eval(q["expression"], ns).lazy().sink_parquet(partiel)
        os.replace(partiel, parquet)
    finally:
        for f in (partiel, temporaire):
            if f and os.path.exists(f):
                os.unlink(f)
    return {"taille": os.path.getsize(parquet)}


DATES_EXCEL = {pl.Date: "dd/mm/yyyy", pl.Datetime: "dd/mm/yyyy hh:mm:ss"}


def _verifier_excel(lf, nom=None):
    n = _calculer(lf.select(pl.len())).item()
    if n > LIGNES_MAX_EXCEL:
        sujet = f"La table « {nom} »" if nom else "La table"
        raise ValueError(f"{sujet} a {n:,} lignes et Excel en accepte {LIGNES_MAX_EXCEL:,}. Exportez en CSV ou en Parquet.".replace(",", " "))


def _feuille(df: pl.DataFrame, classeur, nom: str, formats: dict):
    connus = {c: f for c, f in formats.items() if c in df.columns}
    df.write_excel(classeur, worksheet=nom, dtype_formats=DATES_EXCEL, column_formats=connus, autofit=df.height < 10_000, freeze_panes=(1, 0))


def _noms_feuilles(tables: list[str]) -> dict[str, str]:
    """Excel limite un nom de feuille à 31 caractères, sans tenir compte des majuscules."""
    sortie, pris = {}, set()
    for t in tables:
        nom, i = t[:31], 2
        while nom.lower() in pris:
            nom, i = f"{t[: 30 - len(str(i))]}_{i}", i + 1
        pris.add(nom.lower())
        sortie[t] = nom
    return sortie


def _ecrire_contenu(chemin, genre, titres, lignes, francais):
    """Écrit un tableau déjà calculé, comme une page de statistiques, où une colonne mêle textes et nombres."""
    if genre == ".xlsx":
        import xlsxwriter

        with xlsxwriter.Workbook(chemin, {"strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True}) as classeur:
            feuille = classeur.add_worksheet("Statistiques")
            gras, nombre = classeur.add_format({"bold": True, "bottom": 1}), classeur.add_format({"num_format": "#,##0.##"})
            entier = classeur.add_format({"num_format": "#,##0"})
            feuille.write_row(0, 0, titres, gras)
            for n, ligne in enumerate(lignes, 1):
                for i, v in enumerate(ligne):
                    if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e300:
                        feuille.write_number(n, i, v, entier if v == int(v) else nombre)
                    elif v is not None:
                        feuille.write_string(n, i, str(v))
            feuille.freeze_panes(1, 1)
            feuille.autofit()
    elif genre == ".csv":
        import csv

        with open(chemin, "w", encoding="utf-8-sig" if francais else "utf-8", newline="") as f:
            sortie = csv.writer(f, delimiter=";" if francais else ",")
            sortie.writerow(titres)
            for ligne in lignes:
                sortie.writerow([str(v).replace(".", ",") if francais and isinstance(v, float) else v for v in ligne])
    else:
        raise ValueError("Exportez cette page en Excel ou en CSV")


def op_exporter(q):
    """Écrit une table, ses premières lignes, ou plusieurs tables dans un classeur.

    L'ancien fichier n'est remplacé que si l'écriture a réussi.
    """
    chemin, formats = q["chemin"], q.get("formats", {})
    genre = os.path.splitext(chemin)[1].lower()
    # Un dossier à part : Polars peut créer son fichier un instant après avoir échoué.
    provisoire = tempfile.mkdtemp(prefix="export-banquise-", dir=os.path.dirname(os.path.abspath(chemin)))
    partiel = os.path.join(provisoire, "export" + genre)
    try:
        if q.get("contenu"):
            _ecrire_contenu(partiel, genre, q["titres"], q["contenu"], q.get("francais", True))
        elif q.get("tables"):
            import xlsxwriter

            tables = {t: _table(q | {"table": t}) for t in q["tables"]}
            for t, lf in tables.items():
                _verifier_excel(lf, t)
            with xlsxwriter.Workbook(partiel, {"strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True}) as classeur:
                for t, nom in _noms_feuilles(list(tables)).items():
                    _feuille(_calculer(tables[t]), classeur, nom, formats.get(t, {}))
        else:
            lf = _table(q)
            if q.get("lignes"):
                lf = lf.head(q["lignes"])
            if genre == ".parquet":
                lf.sink_parquet(partiel)
            elif genre == ".csv":
                fr = q.get("francais", True)
                lf.sink_csv(partiel, separator=";" if fr else ",", decimal_comma=fr, include_bom=fr)
            elif genre == ".xlsx":
                _verifier_excel(lf)
                _feuille(_calculer(lf), partiel, _noms_feuilles([q["table"]])[q["table"]], formats)
            else:
                raise ValueError("Choisissez un nom qui finit par .csv, .xlsx ou .parquet")
        os.replace(partiel, chemin)
    finally:
        shutil.rmtree(provisoire, ignore_errors=True)
    return {"chemin": chemin, "taille": os.path.getsize(chemin)}


def op_refactoriser(q):
    """Script simplifié, rendu seulement si les tables et leurs premières lignes restent les mêmes."""
    from . import refactoriser

    code, table = q["code"], q["table"]
    nouveau = refactoriser.simplifier(code, table)
    r = {"code": nouveau, "avant": refactoriser.compter(code, table), "apres": refactoriser.compter(nouveau, table)}
    if nouveau == code:
        return r
    avant, apres = (op_executer({"code": c, "table": table, "limite": q["limite"], "strict": True}) for c in (code, nouveau))
    if avant["erreur"]:
        raise ValueError("Corrigez d'abord l'erreur du script")

    def pareil(quoi):
        return json.dumps(avant[quoi], default=str) == json.dumps(apres[quoi], default=str)

    def somme(c):
        """Contenu de toute la table, sans tenir compte de l'ordre des lignes."""
        lf = _table({"code": c, "table": table})
        return _calculer(lf.select(pl.len().alias("n"), pl.struct(pl.all()).hash().sum().alias("h"))).row(0)

    # Un tri écrit à la main peut ranger autrement les lignes à égalité d'un calcul à l'autre.
    if apres["erreur"] or not pareil("tables") or (not pareil("apercu") and somme(code) != somme(nouveau)):
        raise ValueError("Le script simplifié ne donnait pas exactement le même résultat : rien n'a été changé")
    return r


def op_cache(q):
    """Taille du cache, après nettoyage si demandé."""
    if "maximum" in q:
        nettoyer_cache(set(q.get("garder", [])), q["maximum"])
    dossier = dossier_cache()
    tailles = [os.path.getsize(os.path.join(dossier, n)) for n in os.listdir(dossier) if n.endswith(".parquet")]
    return {"taille": sum(tailles), "fichiers": len(tailles)}


OPS = {
    "cache": op_cache,
    "executer": op_executer, "compter": op_compter, "total": op_total, "resumer": op_resumer, "valeurs": op_valeurs, "repetees": op_repetees, "choix": op_choix, "combinaisons": op_combinaisons, "format_date": op_format_date, "statistiques": op_statistiques,
    "statistiques_vue": op_statistiques_vue,
    "feuilles": op_feuilles, "convertir": op_convertir, "exporter": op_exporter, "refactoriser": op_refactoriser,
}


def traiter(q: dict) -> dict:
    try:
        return {"id": q.get("id"), **OPS[q["op"]](q)}
    except ValueError as e:
        return {"id": q.get("id"), "echec": {"message": str(e), "brut": str(e)}}
    except Exception as e:
        return {"id": q.get("id"), "echec": expliquer(e)}


def principal():
    # Le script peut écrire sur la sortie : le dialogue passe par une copie.
    dialogue = os.fdopen(os.dup(1), "w", encoding="utf-8")
    entree = os.fdopen(os.dup(0), "r", encoding="utf-8")
    nul = os.open(os.devnull, os.O_RDWR)
    os.dup2(nul, 0)
    os.dup2(2, 1)
    sys.stdin = open(os.devnull)
    mots = sorted({m for c in (pl, pl.LazyFrame, pl.Expr) for m in dir(c) if not m.startswith("_") and len(m) > 2})
    dialogue.write(json.dumps({"id": 0, "polars": pl.__version__, "mots": mots}) + "\n")
    dialogue.flush()
    for ligne in entree:
        dialogue.write(json.dumps(traiter(json.loads(ligne)), ensure_ascii=False, default=str) + "\n")
        dialogue.flush()


if __name__ == "__main__":
    principal()
