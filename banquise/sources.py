"""Fichiers autres que les CSV : Excel, largeur fixe, JSON, XML, SQLite, dBase et Avro.

Chaque format a une expression Polars qui le lit, et ses réglages. Ce module
l'écrit et la relit dans le script, sans ouvrir le fichier : le moteur s'en
charge.
"""

from __future__ import annotations

import ast
import os
import re
from collections import Counter
from dataclasses import dataclass, field

from . import importer
from .formule import chaine
from .importer import IGNORER, Colonne, ImportErreur, sans_ignorees
from .operations import _expr, _litteral, decomposer

GENRES = {  # extension -> genre
    ".xlsx": "excel", ".xls": "excel", ".xlsm": "excel", ".xlsb": "excel", ".ods": "excel", ".json": "json", ".geojson": "json", ".ndjson": "ndjson",
    ".jsonl": "ndjson", ".xml": "xml", ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db": "sqlite", ".dbf": "dbf", ".avro": "avro",
}
DIRECTS = {".parquet": "scan_parquet", ".arrow": "scan_ipc", ".feather": "scan_ipc", ".ipc": "scan_ipc"}  # déjà typés : rien à régler
TEXTES = (".csv", ".tsv", ".txt", ".dat", ".asc", ".prn")

LIRE_XML = '''def lire_xml(chemin, balise):
    """Une ligne par élément `balise` ; ses attributs et ses sous-éléments deviennent des colonnes de texte."""
    import xml.etree.ElementTree as ET

    def remplir(element, nom, ligne):
        valeurs = [(f"{nom}.{k}" if nom else k, v) for k, v in element.attrib.items()]
        texte = (element.text or "").strip()
        if texte or not (len(element) or valeurs):
            valeurs.append((nom or balise, texte or None))
        for k, v in valeurs:
            k = k.rpartition("}")[2]
            ligne[k] = f"{ligne[k]} ; {v}" if ligne.get(k) is not None and v is not None else ligne.get(k) or v
        for x in element:
            sous = x.tag.rpartition("}")[2]
            remplir(x, f"{nom}.{sous}" if nom else sous, ligne)

    lots, lignes, pile = [], [], []
    for evenement, element in ET.iterparse(chemin, events=("start", "end")):
        if evenement == "start":
            pile.append(element)
            continue
        pile.pop()
        if element.tag.rpartition("}")[2] == balise:
            lignes.append({})
            remplir(element, "", lignes[-1])
            if pile:
                pile[-1].remove(element)  # la mémoire reste petite
            if len(lignes) == 50_000:
                lots.append(pl.DataFrame(lignes, infer_schema_length=None))
                lignes = []
    lots.append(pl.DataFrame(lignes, infer_schema_length=None))
    return pl.concat(lots, how="diagonal_relaxed").lazy().cast(pl.String)
'''

LIRE_SQLITE = '''def lire_sqlite(chemin, table):
    """Une table d'une base SQLite, ouverte en lecture seule."""
    import sqlite3
    from contextlib import closing
    from urllib.parse import quote

    with closing(sqlite3.connect(f"file:{quote(chemin)}?mode=ro", uri=True)) as base:
        nom = table.replace('"', '""')
        return pl.read_database(f'SELECT * FROM "{nom}"', base, infer_schema_length=None).lazy()
'''

LIRE_DBF = '''def lire_dbf(chemin, encodage):
    """Une table dBase (.dbf), avec toutes ses colonnes en texte."""
    with open(chemin, "rb") as f:
        tete = f.read(32)
        combien, debut, taille = (int.from_bytes(tete[a:b], "little") for a, b in ((4, 8), (8, 10), (10, 12)))
        champs, place = [], 1  # le premier octet dit si la ligne est effacée
        while (x := f.read(32)) and x[0] != 13:
            champs.append((x[:11].split(bytes(1))[0].decode(encodage), chr(x[11]), place, place + x[16]))
            place += x[16]
        f.seek(debut)
        colonnes = {nom: [] for nom, *_ in champs}
        for _ in range(combien):
            ligne = f.read(taille)
            if len(ligne) < taille or ligne[:1] == b"*":
                continue
            for nom, genre, a, b in champs:
                v = ligne[a:b].decode(encodage, "replace").strip() or None
                if genre == "D" and v:
                    v = f"{v[:4]}-{v[4:6]}-{v[6:]}"
                colonnes[nom].append(v)
    return pl.LazyFrame(colonnes, schema={nom: pl.String for nom in colonnes})
'''

AIDES = {"lire_xml": LIRE_XML, "lire_sqlite": LIRE_SQLITE, "lire_dbf": LIRE_DBF}


@dataclass
class Source:
    """Réglages de lecture d'un fichier.

    `options` selon le genre : excel {feuille, sauter, entete}, fixe {encodage, sauter, coupes: [[début, longueur ou None, nom]]},
    json {chemin: [clés], aplatir: [colonnes]}, ndjson {aplatir}, xml {balise}, sqlite {table}, dbf {encodage}.
    """

    chemin: str
    genre: str
    options: dict = field(default_factory=dict)
    colonnes: list[Colonne] = field(default_factory=list)
    virgule: bool = False  # décimales écrites avec une virgule, dans les textes
    apercu: list = field(default_factory=list, compare=False)


def base(s: Source) -> str:
    """Expression qui lit le fichier, avant les colonnes ignorées et les types."""
    c, o = chaine(s.chemin), s.options
    if s.genre == "excel":
        args = [c, f"sheet_name={chaine(o['feuille'])}"]
        if not o.get("entete", True):
            args += ["has_header=False"] + ([f"read_options={{\"skip_rows\": {o['sauter']}}}"] if o.get("sauter") else [])
        elif o.get("sauter"):
            args.append(f"read_options={{\"header_row\": {o['sauter']}}}")
        return f"pl.read_excel({', '.join(args)}).lazy()"
    if s.genre == "fixe":
        if o.get("encodage", "utf-8") != "utf-8":
            c = f"en_utf8({c}, {chaine(o['encodage'])})"
        if not o["coupes"]:
            raise ImportErreur("Tracez au moins une colonne")
        champs = ", ".join(f'pl.col("ligne").str.slice({a}{f", {n}" if n else ""}).str.strip_chars().replace("", None).alias({chaine(nom)})' for a, n, nom in o["coupes"])
        saut = f".slice({o['sauter']})" if o.get("sauter") else ""
        return f'pl.scan_lines({c}, name="ligne"){saut}.filter(pl.col("ligne").str.strip_chars() != "").select({champs})'
    aplatir = "".join(f'.unnest({chaine(x)}, separator=".")' for x in o.get("aplatir", []))
    if s.genre == "ndjson":
        return f"pl.scan_ndjson({c}, infer_schema_length=10000){aplatir}"
    if s.genre == "json":
        cles = o.get("chemin", [])
        descente = "".join(f".select({chaine(k)}).{'explode' if i == len(cles) - 1 else 'unnest'}({chaine(k)})" for i, k in enumerate(cles))
        descente += f".unnest({chaine(cles[-1])})" if cles else ""
        return f"pl.read_json({c}, infer_schema_length=None).lazy(){descente}{aplatir}"
    if s.genre == "avro":
        return f"pl.read_avro({c}).lazy()"
    if s.genre == "xml":
        return f"lire_xml({c}, {chaine(o['balise'])})"
    if s.genre == "sqlite":
        return f"lire_sqlite({c}, {chaine(o['table'])})"
    return f"lire_dbf({c}, {chaine(o.get('encodage', 'cp1252'))})"


def _typer(c: Colonne, virgule: bool) -> str:
    col = f"pl.col({chaine(c.nom)})"
    if c.type in ("Date", "Datetime"):
        return f"{col}.str.{'to_date' if c.type == 'Date' else 'to_datetime'}({chaine(c.format)})"
    if c.type == "Float64" and c.origine == "String" and virgule:
        col += '.str.replace(",", ".", literal=True)'
    return f"{col}.cast(pl.{c.type})"


def ecrire(nom: str, s: Source) -> str:
    # Rien à écrire pour une colonne déjà du bon type.
    types = [_typer(c, s.virgule) for c in s.colonnes if c.type not in ("", IGNORER, c.origine)]
    return f"{nom} = {base(s)}{sans_ignorees(s.colonnes)}" + (f".with_columns({', '.join(types)})" if types else "")


def _lire_base(ins) -> Source | None:
    methode, args, kw = ins.appels.pop(0)
    suite, chemin, encodage = ins.appels, args[0], "utf-8"
    if ins.base in AIDES:
        cle = {"lire_xml": "balise", "lire_sqlite": "table", "lire_dbf": "encodage"}[ins.base]
        return Source(chemin, ins.base.removeprefix("lire_"), {cle: args[1]})
    if ins.base != "pl":
        return None

    def aplatis():
        noms = []
        while suite and suite[0][0] == "unnest" and suite[0][2]:
            noms.append(suite.pop(0)[1][0])
        return {"aplatir": noms}

    if methode == "read_excel":
        suite.pop(0)
        lu = kw.get("read_options") or {}
        o = {"feuille": kw["sheet_name"], "sauter": lu.get("header_row") or lu.get("skip_rows") or 0, "entete": kw.get("has_header", True)}
        return Source(chemin, "excel", o)
    if methode == "scan_lines":
        if isinstance(chemin, ast.Call):
            chemin, encodage = (_litteral(a) for a in chemin.args)
        sauter = suite.pop(0)[1][0] if suite[0][0] == "slice" else 0
        suite.pop(0)
        coupes = []
        for n in suite.pop(0)[1]:
            _, _, appels = _expr(n)
            coupes.append([*(appels[0][1] + [None])[:2], appels[-1][1][0]])
        return Source(chemin, "fixe", {"encodage": encodage, "sauter": sauter, "coupes": coupes})
    if methode == "scan_ndjson":
        return Source(chemin, "ndjson", aplatis())
    if methode == "read_avro":
        suite.pop(0)
        return Source(chemin, "avro")
    if methode == "read_json":
        suite.pop(0)
        cles = []
        while suite and suite[0][0] == "select":
            cles.append(suite.pop(0)[1][0])
            suite.pop(0)
        if cles:
            suite.pop(0)
        return Source(chemin, "json", {"chemin": cles} | aplatis())
    return None


def lire(code: str) -> tuple[str, Source] | None:
    """Inverse de `ecrire`. Les colonnes rendues sont celles que le script change ou ignore."""
    try:
        noeud = ast.parse(code).body[0]
        ins = decomposer(noeud)
        s = _lire_base(ins)
        if s is None:
            return None
        suite = ins.appels
        if suite and suite[0][0] == "drop":
            s.colonnes += [Colonne(c, IGNORER) for c in suite.pop(0)[1][0]]
        if suite and suite[0][0] == "with_columns":
            for n in suite.pop(0)[1]:
                nom, _, appels = _expr(n)
                m, args, _ = appels[-1]
                genre = {"to_date": "Date", "to_datetime": "Datetime"}.get(m) or args[0].attr
                # L'origine n'est pas écrite dans le script : le moteur la redira.
                c = Colonne(nom, genre, args[0] if m != "cast" else "", origine="?")
                if len(appels) > 1:
                    s.virgule, c.origine = True, "String"
                s.colonnes.append(c)
        if suite:
            return None
        # Une colonne ignorée de plus garantit qu'il en reste une à importer.
        s.colonnes.append(Colonne("", ""))
        if ast.dump(ast.parse(ecrire(ins.cible, s)).body[0]) == ast.dump(noeud):
            s.colonnes.pop()
            return ins.cible, s
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, SyntaxError):
        pass
    return None


# --- Largeur fixe : où couper les lignes ------------------------------------


def lignes_de(chemin: str, encodage: str | None = None, combien=2000) -> tuple[str, list[str]]:
    """Encodage et premières lignes d'un fichier texte, plus des lignes prises plus loin dans les gros fichiers."""
    encodage, textes = importer._textes(chemin, encodage)
    lignes = textes[0].split("\n")[:combien]
    for t in textes[1:]:
        lignes += t.split("\n")[:50]
    return encodage, [x.rstrip("\r").expandtabs() for x in lignes]


def _classe(c: str) -> str:
    return "0" if c.isdigit() else "a" if c.isalpha() else " " if c == " " else "."


def deviner_coupes(lignes: list[str]) -> list[int]:
    """Début de chaque colonne : après une bande vide sur toutes les lignes, ou là où des chiffres collent à des lettres."""
    lignes = [x for x in lignes if x.strip()]
    if not lignes:
        return [0]
    largeur = max(map(len, lignes))
    colonnes = [[_classe(x[i]) if i < len(x) else " " for x in lignes] for i in range(largeur)]
    vides = [all(c == " " for c in col) for col in colonnes]
    coupes = [0]
    for i in range(1, largeur):
        if vides[i]:
            continue
        if vides[i - 1]:
            fin = next(k for k in range(i - 1, -1, -1) if k < 0 or not vides[k]) + 1 if any(not v for v in vides[:i]) else i
            # Une colonne toujours remplie jusqu'au bout, comme une date : l'espace qui suit revient à la suivante, qui a des valeurs plus longues.
            pleine = sum(c != " " for c in colonnes[fin - 1]) >= 0.95 * len(lignes) if fin else False
            coupes.append(fin if pleine and i - fin > 1 else i)
            continue
        paires = [(a, b) for a, b in zip(colonnes[i - 1], colonnes[i], strict=True) if a != " " and b != " "]
        # Des chiffres puis des lettres sur presque toutes les lignes : deux champs collés.
        if len(paires) >= max(3, 0.5 * len(lignes)):
            gauche, droite = {a for a, _ in paires}, {b for _, b in paires}
            if gauche <= {"0"} and droite <= {"a"} or gauche <= {"a"} and droite <= {"0"}:
                # Un code comme A12 a sa lettre au début : on ne coupe qu'après deux caractères du même genre.
                if i >= 2 and all(a in (" ", c) for a, c in zip(colonnes[i - 2], colonnes[i - 1], strict=True)) and i - coupes[-1] >= 2:
                    coupes.append(i)
    # Une ligne indentée commence tout de même à 0.
    premiere = next((i for i, v in enumerate(vides) if not v), 0)
    return [0] + [c for c in coupes[1:] if c > premiere]


def est_fixe(chemin: str) -> bool:
    """Un fichier texte sans séparateur régulier, mais dont les colonnes s'alignent."""
    try:
        _, lignes = lignes_de(chemin, combien=300)
    except (OSError, UnicodeError, ImportErreur):
        return False
    pleines = [x for x in lignes[:300] if x.strip()]
    if len(pleines) < 2:
        return False
    texte = "\n".join(pleines) + "\n"
    separateur = importer._separateur(texte)
    tailles = Counter(len(x) for x in importer._lignes(texte, separateur))
    largeur, combien = tailles.most_common(1)[0]
    # Une virgule toujours entre deux chiffres est celle des décimales, pas un séparateur.
    decimales = separateur == "," and all(re.fullmatch(r"(?:[^,]|(?<=\d),(?=\d))*", x) for x in pleines)
    if largeur > 1 and combien > 0.8 * tailles.total() and not decimales:
        return False
    corps = pleines[deviner_saut(pleines):]
    return len(deviner_coupes(corps)) > 1


def deviner_saut(lignes: list[str]) -> int:
    """Lignes de titre au-dessus d'un tableau à largeur fixe : elles n'ont pas la longueur des autres."""
    longueurs = [len(x.rstrip()) for x in lignes]
    pleines = sorted(n for n in longueurs if n)
    if len(pleines) < 4:
        return next((i for i, n in enumerate(longueurs) if n), 0)
    mediane = pleines[len(pleines) // 2]
    return next((i for i, n in enumerate(longueurs) if n >= 0.75 * mediane), 0)


def titres_fixes(lignes: list[str], coupes: list[int]) -> list[str] | None:
    """Noms écrits sur la première ligne, si elle ressemble à des titres et le reste à des données."""
    if len(lignes) < 2:
        return None
    morceaux = [lignes[0][a:b].strip() for a, b in zip(coupes, [*coupes[1:], None], strict=True)]
    corps = [[x[a:b].strip() for a, b in zip(coupes, [*coupes[1:], None], strict=True)] for x in lignes[1:50] if x.strip()]
    chiffres = [i for i in range(len(coupes)) if corps and all(re.fullmatch(r"[-+\d][\d.,/ :-]*|", x[i]) for x in corps) and any(x[i] for x in corps)]
    if any(re.search(r"\d", morceaux[i]) and not re.search(r"[a-zA-Z]", morceaux[i]) for i in chiffres):
        return None
    if not chiffres or not any(morceaux) or not all(morceaux[i] for i in chiffres):
        return None
    return morceaux


def noms_fixes(titres: list[str] | None, combien: int) -> list[str]:
    noms: list[str] = []
    for i in range(combien):
        n = (titres[i] if titres and i < len(titres) else "") or f"colonne_{i + 1}"
        base_, k = n, 2
        while n in noms:
            n, k = f"{base_}_{k}", k + 1
        noms.append(n)
    return noms


def genre_de(chemin: str) -> str:
    """Genre d'un fichier d'après son nom, puis d'après ses premiers octets."""
    ext = os.path.splitext(chemin)[1].lower()
    if ext in GENRES:
        if ext == ".db" and _octets(chemin)[:15] != b"SQLite format 3":
            return "texte"
        return GENRES[ext]
    if ext in DIRECTS:
        return "direct"
    if ext in TEXTES:
        return "texte"
    tete = _octets(chemin)
    if tete.startswith(b"SQLite format 3"):
        return "sqlite"
    if tete.startswith(b"PAR1"):
        return "direct"
    debut = tete.lstrip(b"\xef\xbb\xbf \r\n\t")
    if debut.startswith(b"<?xml"):
        return "xml"
    if debut.startswith((b"[{", b'{"')):
        return "json"
    return "texte"


def _octets(chemin: str) -> bytes:
    try:
        with open(chemin, "rb") as f:
            return f.read(512)
    except OSError:
        return b""
