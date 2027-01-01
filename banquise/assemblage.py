"""Processus d'assemblage : réunit des milliers de fichiers différents en une seule table Parquet.

1. `analyser` lit le début et la fin de chaque fichier : encodage, séparateur, ligne de titres, genre de chaque colonne.
2. `rapprocher` propose quels titres vont ensemble ; l'utilisateur corrige dans la fenêtre.
3. `assembler` lit chaque fichier en entier, met les dates et les nombres sous la même forme et écrit la table.

Rien n'est perdu en silence : une ligne écartée ou une valeur illisible est écrite dans un fichier de contrôle.
Dialogue : une requête JSON par ligne, une réponse par ligne, et des lignes d'avancement (identifiant 0) entre les deux.
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from statistics import median

from . import importer, moteur, sources
from .moteur import pl  # réglé par lui avant son import
from .rapprocher import IGNORE, nettoyer_titre, plat, termes

TETE, QUEUE = 192 * 1024, 32 * 1024
HAUTEUR_TITRES = 40  # lignes où chercher les titres
GROUPE = 1_000_000  # lignes par morceau écrit
CONTROLE_MAX = 500_000
NULS = [x.lower() for x in importer.NULS] + ["--", "---", "?", "n.d.", "nd", "n.a.", "néant", "neant", "none", "#n/a", "#ref!", "#valeur!", "#value!", "#div/0!", "(vide)"]
MOIS = {
    1: "janvier janv jan january", 2: "février fevrier févr fevr fév fev feb february", 3: "mars mar march", 4: "avril avr apr april", 5: "mai may", 6: "juin jun june",
    7: "juillet juil jul july", 8: "août aout aou aoû aug august", 9: "septembre sept sep september", 10: "octobre oct october", 11: "novembre nov november",
    12: "décembre decembre déc dec december",
}
NUM_MOIS = {m: n for n, mots in MOIS.items() for m in mots.split()}
_NOMS_MOIS = "|".join(sorted(NUM_MOIS, key=len, reverse=True))
_MOIS = re.compile(rf"(?i)(?<=[\d \-./])({_NOMS_MOIS})\b\.?")
_MOIS_DEVANT = re.compile(rf"(?i)^({_NOMS_MOIS})\.? +(\d{{1,2}}),? +(\d{{4}})")
_JOUR = re.compile(r"(?i)^(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|lun|mar|mer|jeu|ven|sam|dim|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun)\.?,? +")
DATE = re.compile(r"(\d{1,4})(?:er)?\s?[/.\- ]\s?(\d{1,2})\s?[/.\- ]\s?(\d{4}|\d{1,2})(?:(?:[T ]|, ?| à )+(\d{1,2})[:hH](\d{2})?(?::(\d{2}))?(?:[.,]\d+)?\s?(Z|[+-]\d\d:?\d\d)?)?$")
_MONNAIE = re.compile(r"(?i)[\s\u00a0\u202f'’€$£%]|\b(?:eur|euros?|usd|chf|gbp)\b|(?<=\d)(?:eur|euros?|usd|chf)\b")
_NOMBRE = re.compile(r"[-+]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][-+]?\d+)?$")
_TOTAL = re.compile(r"(?i)^\s*(sous[- ]?tot|s/?s?[- ]?total|tota(l|ux)\b|grand total|cumul\b|somme\b|subtotal|report\b|à reporter)")
COLONNES_CONTROLE = ["fichier", "feuille", "ligne", "motif", "colonne", "valeur"]


# --- Valeurs --------------------------------------------------------------------


def lire_date(v: str) -> tuple[int, int, int, bool] | None:
    """Les trois nombres d'une date dans l'ordre écrit, et la présence d'une heure. None si ce n'en est pas une."""
    if not 6 <= len(v) <= 45:
        return None
    if v[-1:].isalpha() or any(c.isalpha() for c in v[:12]):
        v = _MOIS_DEVANT.sub(lambda m: f"{m[3]}-{NUM_MOIS[m[1].lower()]}-{m[2]}", _JOUR.sub("", v))
        v = _MOIS.sub(lambda m: str(NUM_MOIS[m[1].lower()]), v)
    m = DATE.match(v)
    if not m:
        return None
    a, b, c = int(m[1]), int(m[2]), int(m[3])
    if len(m[1]) == 4:
        bonne = 1 <= b <= 12 and 1 <= c <= 31
    else:
        bonne = len(m[1]) <= 2 and len(m[3]) > 1 and 1 <= min(a, b) and max(a, b) <= 31 and min(a, b) <= 12
    return (a, b, c, bool(m[4] and (int(m[4]), int(m[5] or 0), int(m[6] or 0)) != (0, 0, 0))) if bonne else None


def lire_nombre(v: str) -> str | None:
    """Chiffres et signes d'un nombre, sans monnaie ni espaces. None si ce n'en est pas un."""
    if len(v) > 40 or not any(c.isdigit() for c in v):
        return None
    if not v.isdigit():
        v = _MONNAIE.sub("", v).replace("−", "-")
        if v[:1] == "(" and v[-1:] == ")":
            v = "-" + v[1:-1]
        elif v[-1:] == "-":
            v = "-" + v[:-1]
    return v if _NOMBRE.match(v) else None


def decimale(nombres: list[str]) -> str:
    """Signe décimal d'une colonne, si ses valeurs le montrent."""
    virgule = point = 0
    for v in nombres:
        a, b = v.rfind(","), v.rfind(".")
        if a < 0 and b < 0:
            continue
        if a >= 0 and b >= 0:
            virgule, point = virgule + (a > b), point + (b > a)
        else:
            s, fin = ("," if a >= 0 else "."), len(v) - max(a, b) - 1
            if v.count(s) > 1:
                virgule, point = virgule + (s == "."), point + (s == ",")
            elif fin != 3 or v.lstrip("-+").startswith("0"):
                virgule, point = virgule + (s == ","), point + (s == ".")
    return "," if virgule > point else "." if point else ""


def _forme(v: str) -> str:
    return re.sub(r"a{2,}", "a", re.sub(r"[^\W\d_]", "a", re.sub(r"\d", "9", v[:24])))[:12]


def profil(titre: str, valeurs: list[str]) -> dict:
    """Genre d'une colonne, d'après un extrait."""
    pleines = [v for v in valeurs if v and v.lower() not in NULS]
    p = {"famille": "vide", "type": "", "valeurs": [], "formes": {}, "mediane": None, "entiers": 1.0, "ordre": "", "exemples": [], "n": len(pleines)}
    if not pleines:
        return p
    p["exemples"] = list(dict.fromkeys(pleines))[:4]
    seuil = 0.85 * len(pleines)
    if any(c.isdigit() for c in pleines[0]) or any(c.isdigit() for c in pleines[-1]):
        dates = [d for d in map(lire_date, pleines) if d]
        if len(dates) >= seuil:
            p |= {"famille": "date", "type": "Datetime" if any(d[3] for d in dates) else "Date"}
            courtes = [d for d in dates if d[0] < 32]
            jma, mja = any(d[0] > 12 for d in courtes), any(d[1] > 12 for d in courtes)
            p["ordre"] = "jma" if jma and not mja else "mja" if mja and not jma else ""
            return p
        nombres = [n for n in map(lire_nombre, pleines) if n]
        if len(nombres) >= seuil:
            entiers = [n for n in nombres if n.lstrip("-+").isdigit()]
            if len(entiers) == len(nombres):
                if all(len(n) == 8 and 1900 <= int(n[:4]) <= 2100 and 1 <= int(n[4:6]) <= 12 and 1 <= int(n[6:]) <= 31 for n in entiers) and importer.role(titre) != "mesure":
                    return p | {"famille": "date", "type": "Date"}
                if "date" in termes(titre) and all(len(n) == 8 and 1 <= int(n[:2]) <= 31 and 1 <= int(n[2:4]) <= 12 and 1900 <= int(n[4:]) <= 2100 for n in entiers):
                    return p | {"famille": "date", "type": "Date"}
                if termes(titre) & {"date", "echeance", "naissance"} and all(20_000 <= int(n) <= 60_000 for n in entiers):
                    return p | {"famille": "date", "type": "Date"}  # nombres de jours d'Excel
            p["famille"] = "chiffres"
            p["formes"] = dict(Counter(map(_forme, pleines)).most_common(8))
            p["valeurs"] = list(dict.fromkeys(pleines))[:30]
            if len(entiers) == len(nombres) and any(re.match(r"[-+]?0\d", n) or len(n) > 15 for n in entiers):
                p["type"] = "String"  # un zéro en tête compte
                return p
            d = decimale(nombres)
            lus = [float(n.replace(".", "").replace(",", ".") if d == "," else n.replace(",", "")) for n in nombres if n.count(".") < 2 or d == ","]
            p["type"] = "Float64" if any(x != int(x) for x in lus if abs(x) < 1e300) or len(entiers) < 0.5 * len(nombres) and d else "Int64"
            p["mediane"] = median(map(abs, lus)) if lus else None
            p["entiers"] = len(entiers) / len(nombres)
            return p
    chiffres = sum(1 for v in pleines if " " not in v and any(c.isdigit() for c in v))
    mots = sum(1 for v in pleines if not any(c.isdigit() for c in v))
    p["famille"] = "chiffres" if chiffres >= 0.9 * len(pleines) else "mots" if mots >= 0.9 * len(pleines) else "libre"
    p["type"] = "String"
    p["formes"] = dict(Counter(map(_forme, pleines)).most_common(8))
    p["valeurs"] = list(dict.fromkeys(plat(v)[:40] for v in pleines))[:30]
    return p


# --- Lecture d'un fichier ---------------------------------------------------------


def _decoder(octets: bytes, coupe=False) -> tuple[str, str]:
    """Encodage et texte. `coupe` : la fin des octets peut couper un caractère en deux."""
    if octets.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16", octets.decode("utf-16", "replace")
    if octets[:200].count(0) > 20 and octets[1:200:2].count(0) > 20:
        return "utf-16-le", octets.decode("utf-16-le", "replace")
    for fin in range(4 if coupe else 1):
        try:
            return "utf-8", octets[: len(octets) - fin].decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
    # L'ancien DOS ou Windows : celui qui donne le plus de lettres françaises.
    hauts = bytes(b for b in octets if b >= 0x80)
    dos, windows = (sum(map(hauts.decode(e, "replace").count, "éèêëàâäçùûüîïôöœÉÈÊËÀÂÇÙÛÎÏÔŒ€°«»")) for e in ("cp850", "cp1252"))
    encodage = "cp850" if dos > windows else "cp1252"
    return encodage, octets.decode(encodage, "replace")


def _lignes_csv(texte: str, separateur: str, guillemets=True) -> list[list[str]]:
    options = {"delimiter": separateur} if guillemets else {"delimiter": separateur, "quoting": csv.QUOTE_NONE}
    return [[v.strip() for v in x] for x in csv.reader(io.StringIO(texte, newline=""), **options)]


def _vide(ligne) -> bool:
    return not any(ligne)


def _est_page_web(octets: bytes) -> bool:
    return bool(re.match(rb"(?is)\s*(?:<!doctype html|<html|<table|<meta|<style)", octets[:300].removeprefix(b"\xef\xbb\xbf")))


def _tables_html(octets: bytes) -> list[list[str]]:
    """Plus grand tableau d'une page web : beaucoup de « .xls » exportés par des logiciels en sont."""
    from html.parser import HTMLParser

    class Lecteur(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tables, self.ligne, self.case = [[]], None, None

        def handle_starttag(self, balise, attributs):
            if balise == "table":
                self.tables.append([])
            elif balise == "tr":
                self.ligne = []
                self.tables[-1].append(self.ligne)
            elif balise in ("td", "th") and self.ligne is not None:
                self.case, self.etendue = [], min(200, int(dict(attributs).get("colspan") or 1) if (dict(attributs).get("colspan") or "1").isdigit() else 1)
            elif balise == "br" and self.case is not None:
                self.case.append(" ")

        def handle_endtag(self, balise):
            if balise in ("td", "th") and self.case is not None:
                self.ligne += [" ".join("".join(self.case).split())] + [""] * (self.etendue - 1)
                self.case = None

        def handle_data(self, texte):
            if self.case is not None:
                self.case.append(texte)

    l = Lecteur()
    l.feed(_decoder(octets)[1])
    return max(l.tables, key=lambda t: sum(map(len, t)))


def _cadre(lignes: list[list[str]], largeur: int) -> pl.DataFrame:
    lignes = [(x + [""] * largeur)[:largeur] for x in lignes]
    return pl.DataFrame(lignes, schema=[(f"c{i}", pl.String) for i in range(largeur)], orient="row")


def _classeur(chemin: str):
    import fastexcel

    return fastexcel.read_excel(chemin)


def _feuille(classeur, nom: str) -> pl.DataFrame:
    df = classeur.load_sheet(nom, header_row=None, skip_rows=0, dtypes="string").to_polars()
    return df.rename({c: f"c{i}" for i, c in enumerate(df.columns)})


def _source_autre(chemin: str, genre: str, options=None) -> tuple[dict, pl.DataFrame]:
    """Formats qui nomment déjà leurs colonnes."""
    if genre == "direct":
        ext = os.path.splitext(chemin)[1].lower()
        lf = getattr(pl, sources.DIRECTS.get(ext, "scan_parquet"))(chemin)
        o = {}
    else:
        if options is None:
            r = moteur.op_source({"genre": genre, "chemin": chemin, "options": {}})
            genre, options = r["genre"], r["options"]
        o = {"genre": genre, "options": options}
        lf = eval(sources.base(sources.Source(chemin, genre, options)), moteur._espace())
    df = lf.collect()
    df = df.select(pl.col(c) for c, t in df.schema.items() if not t.is_nested())
    return o, df


def lire_entier(u: dict) -> pl.DataFrame:
    """Toutes les cases d'un fichier, en texte, dans des colonnes c0, c1… ; `n` est le numéro de ligne."""
    genre, chemin = u["lecture"], u["chemin"]
    if genre == "texte":
        with open(chemin, "rb") as f:
            octets = f.read()
        if u["encodage"] != "utf-8" or octets.startswith(b"\xef\xbb\xbf"):
            encodage = "utf-8-sig" if u["encodage"] == "utf-8" else u["encodage"]
            octets = octets.decode(encodage, "replace").encode()
        else:
            try:
                octets.decode("utf-8")
            except UnicodeDecodeError:  # le début était sans accents
                octets = _decoder(octets)[1].encode()
        octets = octets.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        largeur = u["largeur"] + 1  # une colonne de trop révèle les lignes trop longues
        try:
            df = pl.read_csv(
                io.BytesIO(octets), has_header=False, separator=u["separateur"], infer_schema=False, truncate_ragged_lines=True, missing_columns="insert",
                schema={f"c{i}": pl.String for i in range(largeur)}, quote_char='"' if u["guillemets"] else None,
            )
        except pl.exceptions.PolarsError:
            df = _cadre(_lignes_csv(octets.decode(), u["separateur"], u["guillemets"]), largeur)
    elif genre == "fixe":
        with open(chemin, "rb") as f:
            texte = _decoder(f.read())[1]
        lignes = pl.Series("l", [x.expandtabs() for x in texte.splitlines()], dtype=pl.String)
        coupes = u["coupes"]
        df = pl.DataFrame({f"c{i}": lignes.str.slice(a, b - a if b else None) for i, (a, b) in enumerate(zip(coupes, [*coupes[1:], None], strict=True))})
    elif genre == "excel":
        df = _feuille(_classeur(chemin), u["feuille"])
    elif genre == "html":
        with open(chemin, "rb") as f:
            lignes = _tables_html(f.read())
        df = _cadre(lignes, max(map(len, lignes), default=0))
    else:
        _, brut = _source_autre(chemin, u["genre"], u.get("options"))
        df = brut.select(pl.col(c).cast(pl.String).alias(f"c{i}") for i, c in enumerate(brut.columns))
    if u["couche"]:
        colonnes = df.transpose().cast(pl.String)
        df = colonnes.rename({c: f"c{i}" for i, c in enumerate(colonnes.columns)})
    return df.with_columns(pl.all().str.strip_chars().replace("", None)).with_row_index("n", 1)


# --- Ligne de titres ------------------------------------------------------------------


@lru_cache(maxsize=100_000)
def _typee(v: str) -> bool:
    """Un nombre ou une date."""
    return lire_nombre(v) is not None or lire_date(v) is not None


def trouver_titres(lignes: list[list[str]], connus: Counter | None = None) -> tuple[int | None, float]:
    """Rang de la ligne de titres, et une note. None si le tableau n'en a pas.

    Une ligne de titres est aussi remplie que le tableau, faite de textes tous différents, au-dessus de dates ou de nombres.
    `connus` : titres vus dans les autres fichiers.
    """
    remplies = [sum(1 for v in x if v) for x in lignes]
    typee = [[_typee(v) if v else None for v in x] for x in lignes[: HAUTEUR_TITRES + 40]]
    meilleur, note_max = None, -1.0
    for i, ligne in enumerate(lignes[:HAUTEUR_TITRES]):
        if remplies[i] < 2 and max(remplies, default=0) >= 2 or not remplies[i]:
            continue
        suite = [k for k in range(i + 1, min(i + 40, len(lignes))) if remplies[k]]
        corps = median([remplies[k] for k in suite if remplies[k] >= 2] or [remplies[i]])
        cases = [v for v in ligne if v]
        types = [t for t in typee[i] if t is not None]
        texte = 1 - sum(types) / len(types)
        note = min(1.0, remplies[i] / corps) + texte + 0.5 * (len({plat(v) for v in cases}) / len(cases)) - 0.03 * i
        contraste = regardees = 0
        for c, v in enumerate(ligne):
            if not v or not suite:
                continue
            dessous = [typee[k][c] for k in suite[:12] if c < len(typee[k]) and typee[k][c] is not None]
            if dessous:
                regardees += 1
                contraste += not typee[i][c] and sum(dessous) >= 0.7 * len(dessous)
        note += contraste / regardees if regardees else 0
        note += 0.3 * (sum(1 for v in cases if len(v) <= 40) / len(cases) - 1)
        if connus:
            note += 2.0 * sum(1 for v in cases if connus[plat(nettoyer_titre(v))]) / len(cases)
        else:
            note += 0.4 * sum(1 for v in cases if termes(v) & _COURANTS) / len(cases)
        if note > note_max and texte >= (0.5 if not connus else 0.3):
            meilleur, note_max = i, note
    if meilleur is None:
        return None, 0.0
    # Des données sous forme de textes ne sont pas des titres : la même valeur revient plus bas, et les types ne changent pas.
    suite = [x for x in lignes[meilleur + 1:] if sum(1 for v in x if v) >= 2]
    titres = lignes[meilleur]
    reconnus = any(termes(v) & _COURANTS or connus and connus[plat(nettoyer_titre(v))] for v in titres if v)
    if suite and not reconnus:
        colonnes = [{x[c] for x in suite if c < len(x) and x[c]} for c in range(len(titres))]
        typees = [c for c, v in enumerate(colonnes) if v and all(map(_typee, v))]
        memes = [c for c in typees if titres[c] and _typee(titres[c])]
        if typees and len(memes) >= 0.5 * len(typees) or not typees and any(titres[c] in colonnes[c] for c in range(len(titres)) if titres[c]):
            return None, note_max
    return meilleur, note_max


_COURANTS = frozenset(
    "montant quantite date numero code identifiant reference libelle client fournisseur facture commande livraison echeance produit prix unitaire telephone adresse ville "
    "pays postal region departement nom prenom societe naissance courriel taux total debut fin statut categorie commentaire paiement compte tva ttc ht vendeur magasin "
    "debit credit solde annee mois type unite service devise remise".split()
)


def _nommer(lignes: list[list[str]], rang: int | None, largeur: int) -> list[tuple[int, str]]:
    """Titre de chaque colonne utile. Une colonne vide et sans titre n'en est pas une."""
    titres = [nettoyer_titre(v) for v in lignes[rang]] if rang is not None else []
    titres += [""] * (largeur - len(titres))
    presents = [t for t in titres if t]
    if rang and len({plat(t) for t in presents}) < len(presents):
        # « Montant | Quantité » au-dessus de « 2023 | 2024 | 2023 | 2024 » : le titre du groupe précise celui de la colonne.
        dessus, groupe = lignes[rang - 1], ""
        if sum(1 for v in dessus if v) >= 2:
            vus = Counter(plat(t) for t in presents)
            for c in range(largeur):
                groupe = nettoyer_titre(dessus[c]) if c < len(dessus) and dessus[c] else groupe
                if groupe and titres[c] and vus[plat(titres[c])] > 1:
                    titres[c] = f"{groupe} {titres[c]}"
    corps = lignes[rang + 1 if rang is not None else 0:]
    sortie, vus = [], Counter()
    for c in range(largeur):
        t = titres[c]
        if not t and not any(c < len(x) and x[c] for x in corps):
            continue
        t = t or "(sans titre)"
        vus[plat(t)] += 1
        sortie.append((c, f"{t} ({vus[plat(t)]})" if vus[plat(t)] > 1 else t))
    return sortie


# --- Analyse ------------------------------------------------------------------------------


def _empreinte(chemin: str, taille: int) -> str:
    h = hashlib.blake2b(digest_size=12)
    with open(chemin, "rb") as f:
        if taille > 50_000_000:
            return ""  # trop long à lire deux fois
        h.update(f.read())
    return f"{taille}-{h.hexdigest()}"


def ouvrir(chemin: str) -> list[dict]:
    """Un fichier, ou chaque feuille utile d'un classeur, avec ses premières lignes dans `_lignes`."""
    taille = os.path.getsize(chemin)
    if not taille:
        raise ValueError("Ce fichier est vide")
    genre = sources.genre_de(chemin)
    u = {"chemin": chemin, "feuille": "", "genre": genre, "couche": False}
    with open(chemin, "rb") as f:
        tete = f.read(TETE)
        queue = b""
        if taille > TETE:
            f.seek(max(TETE, taille - QUEUE))
            queue = f.read()
    if genre == "excel" and not tete.startswith((b"PK", b"\xd0\xcf\x11\xe0")):
        genre = "texte"  # un texte ou une page web qui porte l'extension d'Excel
    if genre == "texte" and _est_page_web(tete):
        with open(chemin, "rb") as f:
            return [u | {"lecture": "html", "_lignes": _tables_html(f.read())}]
    if genre == "excel":
        classeur, sortie = _classeur(chemin), []
        for nom in classeur.sheet_names:
            df = _feuille(classeur, nom)
            lignes = [[(v or "").strip() for v in x] for x in df.head(400).rows()]
            if sum(1 for x in lignes if sum(map(bool, x)) >= 2) >= 2:
                sortie.append(u | {"lecture": "excel", "feuille": nom, "_lignes": lignes})
        if not sortie:
            raise ValueError("Aucun tableau trouvé dans ce classeur")
        return sortie
    if genre != "texte":
        o, df = _source_autre(chemin, genre)
        lignes = [[(v or "").strip() for v in x] for x in df.head(400).cast(pl.String).rows()]
        return [u | {"lecture": "autre", **o, "noms": df.columns, "_lignes": lignes}]
    encodage, texte = _decoder(tete, coupe=taille > TETE)
    texte = texte.replace("\r\n", "\n").replace("\r", "\n")
    if taille > TETE:
        texte = texte[: texte.rfind("\n") + 1]
    if not texte.strip():
        raise ValueError("Ce fichier est vide")
    separateur = importer._separateur(texte)
    guillemets = True
    lignes = _lignes_csv(texte[:TETE], separateur)[:400]
    brutes = texte.count("\n")
    if len(lignes) < 0.5 * min(400, brutes) and '"' in texte:
        guillemets = False  # un guillemet isolé avalerait les lignes suivantes
        lignes = _lignes_csv(texte, separateur, False)[:400]
    largeurs = Counter(len(x) for x in lignes if not _vide(x))
    irreguliere = separateur == "," or largeurs.most_common(1)[0][1] < 0.8 * largeurs.total()
    if largeurs.most_common(1)[0][0] < 2 or os.path.splitext(chemin)[1].lower() not in (".csv", ".tsv") and irreguliere:
        if sources.est_fixe(chemin):
            pleines = [x.expandtabs() for x in texte.split("\n")[:400]]
            utiles = [x for x in pleines if x.strip()]
            coupes = sources.deviner_coupes(utiles[sources.deviner_saut(utiles):])
            lignes = [[x[a:b].strip() for a, b in zip(coupes, [*coupes[1:], None], strict=True)] for x in pleines]
            return [u | {"lecture": "fixe", "coupes": coupes, "_lignes": lignes}]
    if queue:
        fin = _decoder(queue[queue.find(b"\n") + 1:])[1] if encodage not in ("utf-16", "utf-16-le") else ""
        try:
            lignes += _lignes_csv(fin.replace("\r\n", "\n"), separateur, guillemets)[-60:]
        except csv.Error:
            pass
    # Une seule ligne trop longue ne fait pas une colonne de plus : elle sera signalée.
    courante = largeurs.most_common(1)[0][0]
    largeur = max(n for n, k in largeurs.items() if n == courante or k >= max(2, 0.05 * largeurs.total()))
    return [u | {"lecture": "texte", "encodage": encodage, "separateur": separateur, "guillemets": guillemets, "largeur": largeur, "_lignes": lignes}]


def _structurer(u: dict, connus: Counter | None = None, garder: int = 60):
    """Trouve les titres de l'unité et relève un extrait de chaque colonne."""
    lignes = u["_lignes"]
    if u["lecture"] == "autre":
        u["titres"], u["note"] = -1, 9.0
        noms, corps = list(enumerate(u["noms"])), lignes
    else:
        rang, note = trouver_titres(lignes, connus)
        if connus and len(lignes) >= 2 and max(map(len, lignes)) >= 2:
            # Les titres sont-ils dans une colonne, et non sur une ligne ?
            places = Counter(c for x in lignes[:60] for c, v in enumerate(x[:3]) if v and connus[plat(nettoyer_titre(v))])
            en_ligne = sum(1 for v in lignes[rang] if v and connus[plat(nettoyer_titre(v))]) if rang is not None else 0
            if places and places.most_common(1)[0][1] >= max(3, 2 * en_ligne + 1):
                u["couche"] = True
                largeur = max(map(len, lignes))
                lignes = u["_lignes"] = [[x[c] if c < len(x) else "" for x in lignes] for c in range(largeur)]
                rang, note = trouver_titres(lignes, connus)
                u["largeur_couche"] = len(lignes[0])
        u["titres"], u["note"] = rang, note
        largeur = u.get("largeur") if u["lecture"] == "texte" and not u["couche"] else max(map(len, lignes))
        noms, corps = _nommer(lignes, rang, largeur), lignes[rang + 1 if rang is not None else 0:]
    if not noms:
        raise ValueError("Aucune colonne trouvée")
    utiles = [x for x in corps if sum(map(bool, x)) > (1 if len(noms) >= 3 else 0)]
    if len(utiles) > garder:
        # Le début, puis des lignes réparties jusqu'à la fin.
        pas = (len(utiles) - garder // 2) / (garder - garder // 2)
        utiles = utiles[: garder // 2] + [utiles[int(garder // 2 + k * pas)] for k in range(garder - garder // 2)]
    utiles = [x for x in utiles if not _TOTAL.match(next((v for v in x if v), ""))] or utiles
    u["_profils"] = [(c, t, profil(t, [x[c] for x in utiles if c < len(x)])) for c, t in noms]
    u["extrait"] = len(utiles)


class Assemblage:
    """Les fichiers analysés. Gardés aussi sur le disque, pour survivre à un calcul annulé."""

    def __init__(self, avancer=lambda *_: None):
        self.avancer = avancer
        self.etat = None
        self.unites: list[dict] = []

    # -- analyse --

    def lister(self, chemins: list[str], sous_dossiers: bool) -> tuple[list[str], int]:
        """Fichiers de données, dans l'ordre naturel (2 avant 10), et nombre de fichiers d'un autre genre."""
        connus = {*sources.TEXTES, *sources.GENRES, *sources.DIRECTS}
        trouves, autres = [], 0
        for chemin in chemins:
            if os.path.isfile(chemin):
                trouves.append(chemin)
                continue
            for dossier, sous, noms in os.walk(chemin):
                sous[:] = sorted(s for s in sous if not s.startswith(".")) if sous_dossiers else []
                presents = set(noms)
                for n in noms:
                    base, ext = os.path.splitext(n)
                    if n.startswith((".", "~$")) or n.endswith(".modele.json"):
                        continue
                    # Le résultat d'un assemblage précédent n'est pas une source.
                    if f"{base.removesuffix('_controle')}.modele.json" in presents and (ext == ".parquet" or n.endswith("_controle.csv")):
                        continue
                    if ext.lower() in connus:
                        trouves.append(os.path.join(dossier, n))
                    else:
                        autres += 1
        return sorted(dict.fromkeys(trouves), key=lambda c: [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", c.lower()) if x]), autres

    def analyser(self, chemins: list[str], sous_dossiers: bool = True, garder_copies: bool = False) -> dict:
        fichiers, autres = self.lister(chemins, sous_dossiers)
        if not fichiers:
            raise ValueError("Aucun fichier de données trouvé ici")
        garder = max(40, min(400, 400_000 // len(fichiers)))
        unites, illisibles, empreintes, copies = [], [], {}, []
        racine = os.path.dirname(fichiers[0]) if len(fichiers) == 1 else os.path.commonpath([os.path.dirname(f) for f in fichiers]) if len({os.path.splitdrive(f)[0] for f in fichiers}) == 1 else ""

        def nom(chemin):
            return os.path.relpath(chemin, racine).replace(os.sep, "/") if racine else chemin.replace(os.sep, "/")

        def une(chemin):
            """Lecture et premier avis, dans un fil : chaque fichier est indépendant."""
            try:
                lues = ouvrir(chemin)
                for u in lues:
                    _structurer(u, garder=garder)
                    u["_lignes"] = u["_lignes"][: max(garder, HAUTEUR_TITRES) + 20]
                return chemin, _empreinte(chemin, os.path.getsize(chemin)), lues
            except Exception as e:  # un fichier abîmé ne doit pas arrêter les autres
                return chemin, None, _raison(e)

        with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as fils:
            lus = []
            for k, (chemin, empreinte, r) in enumerate(fils.map(une, fichiers), 1):
                if empreinte is None:
                    illisibles.append([nom(chemin), r, chemin])
                else:
                    lus.append((chemin, empreinte, r))
                    if empreinte and (empreinte not in empreintes or len(chemin) < len(empreintes[empreinte])):
                        empreintes[empreinte] = chemin  # « ventes.csv » plutôt que « ventes - copie.csv »
                self.avancer("analyse", k, len(fichiers))
        for chemin, empreinte, r in lus:
            if not garder_copies and empreintes.get(empreinte, chemin) != chemin:
                copies.append([nom(chemin), nom(empreintes[empreinte]), chemin])
            else:
                unites += r
        if not unites:
            raise ValueError(f"Aucun de ces fichiers n'a pu être lu. {illisibles[0][0] if illisibles else ''} : {illisibles[0][1] if illisibles else ''}")
        unites = self._reviser(unites, garder)
        feuilles = Counter(u["chemin"] for u in unites)
        for u in unites:
            u["nom"] = nom(u["chemin"]) + (f" › {u['feuille']}" if feuilles[u["chemin"]] > 1 else "")
        resultat = self._resumer(unites)
        self.unites = [{k: v for k, v in u.items() if not k.startswith("_")} for u in unites]
        self._garder()
        return resultat | {
            "etat": self.etat, "fichiers": len(fichiers), "copies": copies, "illisibles": illisibles, "autres": autres, "racine": racine,
        }

    def _reviser(self, unites, garder):
        """Les titres fréquents aident à lire les fichiers dont la structure était incertaine, et à écarter les feuilles étrangères."""
        connus: Counter = Counter()
        for u in unites:
            for cle in {plat(t) for _, t, _ in u["_profils"]}:
                connus[cle] += 1
        seuil = max(2, 0.01 * len(unites))
        connus = Counter({c: n for c, n in connus.items() if n >= seuil and len(c) >= 2 and not c.startswith("(sans titre)") and lire_nombre(c) is None and lire_date(c) is None})
        for u in unites:
            if u["lecture"] == "autre" or not connus:
                continue
            vus = [bool(connus[plat(t)]) for _, t, _ in u["_profils"]]
            if sum(vus) < 0.6 * len(vus):
                avant = {k: u[k] for k in ("titres", "note", "couche", "_profils", "extrait", "_lignes")}
                try:
                    _structurer(u, connus, garder)
                except (ValueError, IndexError):
                    u.update(avant)
        # Dans un classeur, ne garder que les feuilles qui ressemblent à la plus proche du reste.
        par_fichier = defaultdict(list)
        for u in unites:
            par_fichier[u["chemin"]].append(u)
        sortie = []
        for groupe in par_fichier.values():
            if len(groupe) > 1:
                notes = [sum(1 for _, t, _ in u["_profils"] if connus[plat(t)]) for u in groupe]
                modele = groupe[max(range(len(groupe)), key=lambda i: (notes[i], groupe[i]["extrait"], -i))]
                attendus = {termes(t) for _, t, _ in modele["_profils"]}
                groupe = [u for u in groupe if u is modele or len({termes(t) for _, t, _ in u["_profils"]} & attendus) >= 0.5 * len(attendus)]
            sortie += groupe
        return sortie

    def _resumer(self, unites) -> dict:
        """Réunit les releves par titre, puis les fichiers par présentation."""
        par_titre: dict[str, list] = defaultdict(list)
        for u in unites:
            for c, t, p in u["_profils"]:
                par_titre[plat(t)].append((u, c, t, p))
        titres, cles = {}, {}
        for base, releves in par_titre.items():
            familles: Counter = Counter()
            for _, _, _, p in releves:
                if p["famille"] in ("date", "chiffres", "mots") and (p["n"] >= 3 or p["famille"] == "date"):
                    familles[p["famille"]] += 1
                elif p["famille"] == "libre":
                    familles["libre"] += 1
            principale = familles.most_common(1)[0][0] if familles else "vide"
            groupes = defaultdict(list)
            for r in releves:
                f = r[3]["famille"]
                # Même titre, mais des dates ici et des textes là : ce sont sans doute deux choses différentes.
                autre = f != principale and (f == "date" or principale == "date" and f != "vide" or {f, principale} == {"chiffres", "mots"} and r[3]["n"] >= 3)
                groupes[f if autre else ""].append(r)
            for variante, rs in groupes.items():
                cle = f"{base}\x1f{variante}" if variante else base
                for u, c, _, _ in rs:
                    cles[id(u), c] = cle
                titres[cle] = self._fiche(rs, variante)
        presentations: dict[frozenset, list] = defaultdict(list)
        for u in unites:
            u["colonnes"] = [[c, cles[id(u), c]] for c, _, _ in u["_profils"]]
            u["ordres"] = {cles[id(u), c]: p["ordre"] for c, _, p in u["_profils"] if p["ordre"]}
            ensemble = frozenset(x for _, x in u["colonnes"])
            u["presentation"] = hashlib.blake2b("\n".join(sorted(ensemble)).encode(), digest_size=6).hexdigest()
            presentations[ensemble].append(u)
        tries = sorted(presentations.items(), key=lambda x: -len(x[1]))
        return {
            "titres": titres,
            "ensembles": [[sorted(e), len(us)] for e, us in tries],
            "presentations": [self._presentation(us) for _, us in tries],
            "tables": len(unites),
        }

    @staticmethod
    def _fiche(rs, variante) -> dict:
        pleins = [p for _, _, _, p in rs if p["famille"] != "vide"]
        types, familles, formes, ordres = Counter(p["type"] for p in pleins), Counter(p["famille"] for p in pleins), Counter(), Counter(p["ordre"] for p in pleins if p["ordre"])
        for p in pleins[:300]:
            formes.update(p["formes"])
        medianes = [p["mediane"] for p in pleins if p["mediane"] is not None]
        exemples = []
        for p in pleins[:: max(1, len(pleins) // 6)]:
            exemples += [v for v in p["exemples"][:2] if v not in exemples]
        nom = Counter(t for _, _, t, _ in rs).most_common(1)[0][0]
        # Un nombre décimal dans un seul fichier suffit à faire une colonne décimale.
        genre = "Float64" if types["Float64"] and types["Float64"] + types["Int64"] >= 0.8 * types.total() else "Datetime" if types["Datetime"] else types.most_common(1)[0][0] if types else ""
        valeurs: Counter = Counter()
        for p in pleins[:: max(1, len(pleins) // 60)]:
            valeurs.update(p["valeurs"])
        return {
            "titre": nom, "famille": familles.most_common(1)[0][0] if familles else "vide", "type": genre, "fichiers": len({id(u) for u, *_ in rs}),
            "rang": sum(c / max(1, len(u["_profils"])) for u, c, *_ in rs) / len(rs), "valeurs": [v for v, _ in valeurs.most_common(60)], "formes": dict(formes.most_common(12)),
            "mediane": median(medianes) if medianes else None, "entiers": sum(p["entiers"] for p in pleins) / len(pleins) if pleins else 1.0, "exemples": exemples[:8],
            "sans_titre": nom.startswith("(sans titre)"), "variante": variante, "ordre": [ordres.most_common(1)[0][0], len(ordres) == 1] if ordres else None, "ou": [u["chemin"] for u, *_ in rs[:3]],
        }

    @staticmethod
    def _presentation(us) -> dict:
        u = us[0]
        lectures = Counter({"texte": "texte délimité", "fixe": "largeur fixe", "excel": "classeur", "html": "page web", "autre": x["genre"]}[x["lecture"]] for x in us)
        debuts = sorted({x["titres"] + 1 for x in us if x["titres"] is not None and x["titres"] >= 0})
        return {
            "id": u["presentation"], "titres": [x for _, x in u["colonnes"]], "fichiers": len(us), "noms": [x["nom"] for x in us[:200]], "genres": [g for g, _ in lectures.most_common()],
            "lignes_titres": debuts, "sans_titres": sum(x["titres"] is None for x in us), "couches": sum(x["couche"] for x in us),
        }

    def _garder(self):
        f, self.etat = tempfile.mkstemp(prefix="assemblage-", suffix=".json", dir=moteur.dossier_cache())
        with os.fdopen(f, "w", encoding="utf-8") as s:
            json.dump(self.unites, s, ensure_ascii=False)
        for n in os.listdir(moteur.dossier_cache()):
            c = os.path.join(moteur.dossier_cache(), n)
            if n.startswith("assemblage-") and time.time() - os.path.getmtime(c) > 7 * 86400:
                shutil.rmtree(c, ignore_errors=True) if os.path.isdir(c) else os.remove(c)

    def reprendre(self, etat: str):
        if etat != self.etat:
            with open(etat, encoding="utf-8") as f:
                self.unites = json.load(f)
            self.etat = etat

    # -- une table --

    def convertir(self, u: dict, plan: dict, limite: int | None = None) -> tuple[pl.DataFrame, pl.DataFrame, dict]:
        """Les lignes d'un fichier dans les colonnes communes, ce qui a été écarté, et des mesures."""
        brut = lire_entier(u)
        if u["titres"] is not None and u["titres"] >= 0:
            titres = brut.slice(u["titres"], 1)
            brut = brut.slice(u["titres"] + 1)
        else:
            titres = None
        decalage = 2 if u["lecture"] == "autre" else 0
        places = {c: cle for c, cle in u["colonnes"]}
        presentes = [f"c{c}" for c in places if f"c{c}" in brut.columns]
        rempli = pl.sum_horizontal([pl.col(c).is_not_null().cast(pl.Int32) for c in presentes]) if presentes else pl.lit(0)
        debord = f"c{u['largeur']}" if u["lecture"] == "texte" and not u["couche"] else None
        premiere = pl.coalesce([pl.col(c) for c in presentes]) if presentes else pl.lit(None, pl.String)
        brut = brut.with_columns(rempli.alias("_r"), premiere.alias("_p")).filter(pl.col("_r") > 0)
        if limite:
            brut = brut.head(limite + 20)
        habituel = brut["_r"].median() or 0
        motif = pl.lit(None, pl.String)
        if u["lecture"] != "autre":
            if titres is not None and len(presentes) > 1 and brut.height:
                egales = pl.sum_horizontal([(pl.col(c) == titres[c][0]).fill_null(False).cast(pl.Int32) for c in presentes if titres[c][0] is not None] or [pl.lit(0)])
                motif = pl.when(egales >= max(2, 0.6 * titres.select(presentes).transpose().to_series().count())).then(pl.lit("titres répétés"))
            else:
                motif = pl.when(pl.lit(False)).then(pl.lit(""))
            motif = motif.when(pl.col("_p").str.contains(_TOTAL.pattern) & (pl.col("_r") < habituel)).then(pl.lit("ligne de total"))
            if habituel >= 3:
                motif = motif.when(pl.col("_r") <= 1).then(pl.lit("une seule case remplie"))
            motif = motif.otherwise(None)
        brut = brut.with_columns(motif.alias("_m"))
        controle = []
        if brut["_m"].null_count() < brut.height:
            ecartees = brut.filter(pl.col("_m").is_not_null())
            contenu = pl.concat_str([pl.col(c) for c in presentes], separator=" | ", ignore_nulls=True)
            controle.append(self._controle(u, ecartees.select((pl.col("n") + decalage).alias("ligne"), pl.col("_m").alias("motif"), pl.lit("").alias("colonne"), contenu.alias("valeur"))))
            brut = brut.filter(pl.col("_m").is_null())
        if debord and debord in brut.columns:
            if brut[debord].null_count() < brut.height:
                trop = brut.filter(pl.col(debord).is_not_null())
                controle.append(self._controle(u, trop.select((pl.col("n") + decalage).alias("ligne"), pl.lit("plus de cases que de titres").alias("motif"), pl.lit("").alias("colonne"), pl.col(debord).alias("valeur"))))
        if limite:
            brut = brut.head(limite)

        exceptions = plan.get("exceptions", {}).get(u["presentation"], {})
        sources_de = defaultdict(list)
        for c, cle in places.items():
            champ = exceptions.get(cle, plan["titres"].get(cle, IGNORE))
            if f"c{c}" in brut.columns:
                sources_de[champ].append((f"c{c}", cle))
        champs = [k for k in plan["champs"] if k["garder"]]
        indices = self._indices(brut, [(c, k["type"]) for k in champs for c, _ in sources_de.get(k["id"], [])])
        ordres = Counter(u["ordres"].values())
        voisin = ordres.most_common(1)[0][0] if ordres else ""
        impose = plan.get("sens", {}).get(u["presentation"])
        signes = Counter(x for x in indices.values() if x in (",", "."))
        commun = signes.most_common(1)[0][0] if signes else "," if u["lecture"] in ("texte", "fixe", "html") and u.get("separateur") != "," else "."
        expressions, verifs, mesures = [], [], {"decimales": set(), "heures": set(), "supposes": 0}
        for k in champs:
            morceaux = []
            for c, cle in sources_de.get(k["id"], []):
                if k["type"] in ("Date", "Datetime"):
                    sens, sur = indices[c], True
                    if not sens:
                        # Aucun nombre au-dessus de 12 : les autres colonnes du fichier tranchent, puis les autres fichiers.
                        ailleurs, unanime = plan.get("ordres", {}).get(cle) or ("", False)
                        proche = u["ordres"].get(cle) or voisin
                        sens, sur = proche or ailleurs or "jma", bool(proche) or unanime or not indices[c, "courtes"]
                    if impose:
                        sens, sur = impose, True
                    mesures["supposes"] += not sur
                    e = expr_date(pl.col(c), sens, indices[c, "lettres"])
                elif k["type"] in ("Int64", "Float64"):
                    e = expr_nombre(pl.col(c), indices[c] or commun)
                else:
                    e = pl.col(c)
                morceaux.append(e)
                if k["type"] != "String":
                    verifs.append((k["nom"], c, e))
            vide = pl.Datetime("us") if k["type"] in ("Date", "Datetime") else pl.Float64 if k["type"] != "String" else pl.String
            expressions.append((pl.coalesce(morceaux) if morceaux else pl.lit(None, vide)).cast(vide).alias(k["nom"]))
        lus = [e.alias(f"\x00{i}") for i, (_, _, e) in enumerate(verifs)]
        tout = brut.select(pl.lit(u["nom"]).alias("\x00fichier"), (pl.col("n") + decalage).cast(pl.Int64).alias("\x00ligne"), *expressions, *lus)
        table = tout.drop([f"\x00{i}" for i in range(len(verifs))])
        for i, (nom, c, _) in enumerate(verifs):
            if tout[f"\x00{i}"].null_count() > brut[c].null_count():
                mauvais = pl.DataFrame({"ligne": table["\x00ligne"], "valeur": brut[c], "lu": tout[f"\x00{i}"]}).filter(
                    pl.col("valeur").is_not_null() & pl.col("lu").is_null() & ~pl.col("valeur").str.to_lowercase().is_in(NULS))
                if mauvais.height:
                    controle.append(self._controle(u, mauvais.select("ligne", pl.lit("valeur illisible").alias("motif"), pl.lit(nom).alias("colonne"), "valeur")))
        regards = [(pl.col(k["nom"]) % 1 != 0).any().alias(k["id"]) if k["type"] == "Int64" else (pl.col(k["nom"]).dt.time() != datetime.time(0)).any().alias(k["id"])
                   for k in champs if k["type"] in ("Int64", "Date")]
        vus = table.select(regards).row(0, named=True) if regards else {}
        for k in champs:
            if vus.get(k["id"]):
                mesures["decimales"].add(k["id"]) if k["type"] == "Int64" else mesures["heures"].add(k["nom"])
        return table, pl.concat(controle) if controle else _CONTROLE_VIDE, mesures

    @staticmethod
    def _indices(df, colonnes) -> dict:
        """Ce que les valeurs montrent : virgule ou point décimal, jour ou mois en premier. Vide si rien ne tranche."""
        demandes, lettres = {}, []
        for c, genre in colonnes:
            if genre in ("Int64", "Float64"):
                demandes[c] = (",", ".", *_signes(pl.col(c)))
            elif genre in ("Date", "Datetime"):
                demandes[c] = ("jma", "mja", *_sens(pl.col(c)))
                lettres.append(c)
        if not demandes:
            return {}
        r = df.select(
            *(x.alias(f"{c}:{i}") for c, d in demandes.items() for i, x in enumerate(d[2:])), *(pl.col(c).str.contains(r"\p{L}{3}").any().alias(f"{c}:l") for c in lettres),
            *(pl.col(c).str.contains(r"^\d{1,2}[/.\- ]\d{1,2}[/.\- ]").any().alias(f"{c}:c") for c in lettres),
        ).row(0, named=True)
        return {(c, "lettres"): r[f"{c}:l"] for c in lettres} | {(c, "courtes"): r[f"{c}:c"] for c in lettres} | {c: "" if not r[f"{c}:0"] and not r[f"{c}:1"] else a if r[f"{c}:0"] >= r[f"{c}:1"] else b for c, (a, b, *_) in demandes.items()}

    @staticmethod
    def _controle(u, df) -> pl.DataFrame:
        nom, _, feuille = u["nom"].partition(" › ")
        return df.select(
            pl.lit(nom).alias("fichier"), pl.lit(feuille or u["feuille"]).alias("feuille"), pl.col("ligne").cast(pl.Int64),
            "motif", "colonne", pl.col("valeur").str.slice(0, 500),
        )

    def _plan(self, q) -> dict:
        self.reprendre(q["etat"])
        plan = dict(q["plan"])
        plan["champs"] = [c for c in plan["champs"] if c["garder"]]
        if not plan["champs"]:
            raise ValueError("Gardez au moins une colonne")
        return plan

    def apercu(self, q: dict) -> dict:
        """Quelques lignes de présentations différentes, converties comme elles le seront."""
        plan = self._plan(q)
        exclus = set(q.get("exclus", []))
        unites, vues = [], Counter()
        for u in self.unites:
            if u["presentation"] in exclus and not q.get("presentation") or q.get("presentation") and u["presentation"] != q["presentation"]:
                continue
            if vues[u["presentation"]] < (4 if q.get("presentation") else 1):
                vues[u["presentation"]] += 1
                unites.append(u)
        priorite = set(q.get("titres", []))  # montrer d'abord les fichiers du champ regardé
        unites.sort(key=lambda u: not priorite & {x for _, x in u["colonnes"]})
        unites = unites[:12]
        morceaux = []
        for u in unites:
            try:
                morceaux.append(self.convertir(u, plan, 4 if len(unites) > 4 else 12)[0])
            except Exception as e:
                moteur.expliquer(e)
        if not morceaux:
            raise ValueError("Ces fichiers n'ont pas pu être relus")
        df = self._finir(pl.concat(morceaux).lazy(), plan, {"fichier": True}, set()).collect()
        return {"colonnes": [[c, str(t)] for c, t in df.schema.items()], "lignes": [[moteur._valeur(v) for v in x] for x in df.rows()]}

    @staticmethod
    def _finir(lf, plan, options, decimales):
        """Types définitifs, et colonnes qui disent d'où vient chaque ligne."""
        pris = {k["nom"].casefold() for k in plan["champs"]}
        sortie = []
        for interne, nom in (("\x00fichier", "fichier"), ("\x00ligne", "ligne")):
            if options.get(nom):
                sortie.append(pl.col(interne).alias(nom if nom not in pris else f"{nom}_source"))
        for k in plan["champs"]:
            c = pl.col(k["nom"])
            if k["type"] == "Date":
                c = c.dt.date()
            elif k["type"] == "Int64" and k["id"] not in decimales:
                c = c.cast(pl.Int64)
            sortie.append(c)
        return lf.select(sortie)

    def assembler(self, q: dict) -> dict:
        """Écrit la table, puis le fichier de contrôle et le modèle à côté."""
        debut = time.time()
        plan = self._plan(q)
        destination, options = q["destination"], q.get("options", {})
        exclus = set(q.get("exclus", []))
        unites = [u for u in self.unites if u["presentation"] not in exclus]
        if not unites:
            raise ValueError("Tous les fichiers sont écartés")
        if any(os.path.exists(destination) and os.path.samefile(u["chemin"], destination) for u in unites):
            raise ValueError("Ce fichier fait partie des fichiers à assembler : choisissez un autre nom")
        dossier = tempfile.mkdtemp(prefix="assemblage-", dir=moteur.dossier_cache())
        base = os.path.splitext(destination)[0]
        provisoire = f"{destination}.partiel"
        motifs, echecs, decimales, heures, lignes, illisibles, supposes = Counter(), [], set(), set(), 0, Counter(), []
        exemples: dict[str, list] = defaultdict(list)
        controle, ecrites, tampon, parties = [], 0, [], 0
        try:
            def une(u):
                try:
                    return u, self.convertir(u, plan)
                except Exception as e:
                    return u, _raison(e)

            def vider():
                nonlocal tampon, parties
                if tampon:
                    pl.concat(tampon).write_parquet(os.path.join(dossier, f"{parties:06}.parquet"))
                    tampon, parties = [], parties + 1

            en_attente = 0
            with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as fils:
                # Par paquets : la mémoire ne garde que les fichiers en cours.
                for i in range(0, len(unites), 32):
                    for j, (u, r) in enumerate(fils.map(une, unites[i:i + 32])):
                        if isinstance(r, str):
                            echecs.append([u["nom"], r])
                        else:
                            table, rejets, mesures = r
                            lignes += table.height
                            en_attente += table.height
                            tampon.append(table)
                            decimales |= mesures["decimales"]
                            heures |= mesures["heures"]
                            if mesures["supposes"]:
                                supposes.append(u["nom"])
                            if rejets.height:
                                for m, n in rejets["motif"].value_counts().rows():
                                    motifs[m] += n
                                for c, v, f in rejets.filter(pl.col("motif") == "valeur illisible").select("colonne", "valeur", "fichier").rows():
                                    illisibles[c] += 1
                                    if len(exemples[c]) < 3 and v not in [x[0] for x in exemples[c]]:
                                        exemples[c].append([v, f])
                                if ecrites < CONTROLE_MAX:
                                    controle.append(rejets)
                                    ecrites += rejets.height
                        self.avancer("assemblage", i + j + 1, len(unites))
                    if en_attente >= GROUPE or len(tampon) >= 500:
                        vider()
                        en_attente = 0
            vider()
            if not parties or not lignes:
                raise ValueError(f"Aucune ligne n'a pu être lue. {echecs[0][0]} : {echecs[0][1]}" if echecs else "Ces fichiers ne contiennent aucune ligne")
            self.avancer("ecriture", 1, 1)
            # « * » et « [ » ont un sens pour Polars : les morceaux sont donnés un à un, dans l'ordre.
            morceaux = pl.scan_parquet([os.path.join(dossier, f"{i:06}.parquet") for i in range(parties)], glob=False)
            self._finir(morceaux, plan, options, decimales).sink_parquet(provisoire)
            os.replace(provisoire, destination)
            for suffixe, contenu in (("_controle.csv", controle), (".modele.json", q.get("modele"))):
                chemin = base + suffixe
                if suffixe.endswith(".json"):
                    if contenu:
                        with open(chemin, "w", encoding="utf-8") as f:
                            json.dump(contenu, f, ensure_ascii=False, indent=1)
                elif contenu:
                    pl.concat(contenu).write_csv(chemin, separator=";", include_bom=True)
                elif os.path.exists(chemin):
                    os.remove(chemin)  # celui d'un assemblage précédent ne dirait plus vrai
        finally:
            shutil.rmtree(dossier, ignore_errors=True)
            if os.path.exists(provisoire):
                os.remove(provisoire)
        noms = {k["id"]: k["nom"] for k in plan["champs"]}
        return {
            "chemin": destination, "lignes": lignes, "colonnes": len(plan["champs"]), "fichiers": len({u["chemin"] for u in unites}) - len({u["chemin"] for u in unites if u["nom"] in {e[0] for e in echecs}}),
            "taille": os.path.getsize(destination), "motifs": dict(motifs), "illisibles": [[c, n, exemples[c]] for c, n in illisibles.most_common()], "echecs": echecs,
            "controle": f"{base}_controle.csv" if controle else "", "decimales": [noms[c] for c in decimales], "heures": sorted(heures), "supposes": supposes, "duree": time.time() - debut,
        }


_CONTROLE_VIDE = pl.DataFrame(schema={c: pl.Int64 if c == "ligne" else pl.String for c in COLONNES_CONTROLE})


def _raison(e: Exception) -> str:
    if isinstance(e, ValueError | OSError):
        return e.strerror or str(e) if isinstance(e, OSError) else str(e)
    return moteur.expliquer(e)["message"]


# --- Conversions, en Polars --------------------------------------------------------


def _chiffres(e: pl.Expr) -> pl.Expr:
    e = e.str.replace_all(r"(?i)[\s\u00a0\u202f'’€$£%]|eur(os?)?\b|usd\b|chf\b|gbp\b", "").str.replace("−", "-", literal=True)
    return e.str.replace(r"^\((.*)\)$", "-$1").str.replace(r"^([\d.,]+)-$", "-$1")


def _signes(colonne: pl.Expr) -> list[pl.Expr]:
    """Combien de valeurs montrent une virgule décimale, et combien un point."""
    e = _chiffres(colonne)
    virgule = e.str.contains(r"^[-+]?[\d.]*\d\.\d{3},\d+$|^[-+]?\d*,(\d{1,2}|\d{4,})$|^[-+]?0,\d+$|^[-+]?\d{1,3}(\.\d{3}){2,}$")
    point = e.str.contains(r"^[-+]?[\d,]*\d,\d{3}\.\d+$|^[-+]?\d*\.(\d{1,2}|\d{4,})$|^[-+]?0\.\d+$|^[-+]?\d{1,3}(,\d{3}){2,}$")
    return [virgule.sum(), point.sum()]


def _sens(colonne: pl.Expr) -> list[pl.Expr]:
    """Combien de dates ont un premier nombre au-dessus de 12, et combien un second."""
    fin = r"[/.\- ](?:\d{4}|\d{2})(?:\D|$)"
    return [colonne.str.contains(r"^(1[3-9]|[23]\d)[/.\- ]\d{1,2}" + fin).sum(), colonne.str.contains(r"^\d{1,2}[/.\- ](1[3-9]|[23]\d)" + fin).sum()]


def expr_nombre(e: pl.Expr, signe: str) -> pl.Expr:
    e = _chiffres(e)
    e = e.str.replace_all(".", "", literal=True).str.replace(",", ".", literal=True) if signe == "," else e.str.replace_all(",", "", literal=True)
    lu = e.str.replace(r"^\+", "").cast(pl.Float64, strict=False)
    return pl.when(lu.is_finite()).then(lu)


_HEURE = r"(?:(?:[T ]|, ?| à )+(\d{1,2})[:hH](\d{2})?(?::(\d{2}))?(?:[.,]\d+)?\s?(?:Z|[+-]\d\d:?\d\d)?)?$"
_DATE_RE = r"^(\d{1,4})\s?[/.\- ]\s?(\d{1,2})\s?[/.\- ]\s?(\d{4}|\d{1,2})" + _HEURE
# « mardi 3 janv. 2024 », « 1er-févr-24 », puis « January 15, 2024 »
_LETTRES_RE = r"^(?:\p{L}+\.?,? +)?(\d{1,2})(?:er)?[ \-./]*(\p{L}{3,})\.?[ \-./]*(\d{4}|\d{2})" + _HEURE
_MOIS_DEVANT_RE = r"^(?:\p{L}+,? +)?(\p{L}{3,})\.? +(\d{1,2}),? +(\d{4})" + _HEURE


def _assembler_date(an, mois, jour, g) -> pl.Expr:
    pivot = (datetime.date.today().year + 10) % 100
    n = an.cast(pl.Int32, strict=False)
    an = pl.when(an.str.len_chars() == 2).then(n + pl.when(n <= pivot).then(2000).otherwise(1900)).otherwise(n)
    heure = pl.concat_str([g.struct.field(str(i)).fill_null("0").str.zfill(2) for i in (4, 5, 6)], separator=":")
    texte = pl.concat_str([an.cast(pl.String).str.zfill(4), pl.lit("-"), mois.str.zfill(2), pl.lit("-"), jour.str.zfill(2), pl.lit(" "), heure])
    return texte.str.to_datetime("%Y-%m-%d %H:%M:%S", strict=False, time_unit="us")


def expr_date(e: pl.Expr, sens: str, lettres=True) -> pl.Expr:
    """Texte vers date et heure, quelle que soit son écriture ; `sens` ne sert qu'aux dates sans année en tête."""
    g = e.str.extract_groups(_DATE_RE)
    a, b, c = (g.struct.field(str(i)) for i in (1, 2, 3))
    devant, courte = a.str.len_chars() == 4, (a.str.len_chars() <= 2) & (c.str.len_chars() > 1)
    jour, mois = (a, b) if sens == "jma" else (b, a)
    formes = [
        pl.when(devant | courte).then(_assembler_date(pl.when(devant).then(a).otherwise(c), pl.when(devant).then(b).otherwise(mois), pl.when(devant).then(c).otherwise(jour), g)),
    ]
    if lettres:
        for motif, j, m in ((_LETTRES_RE, 1, 2), (_MOIS_DEVANT_RE, 2, 1)):
            g = e.str.extract_groups(motif)
            mois = g.struct.field(str(m)).str.to_lowercase().replace_strict({k: str(n) for k, n in NUM_MOIS.items()}, default=None, return_dtype=pl.String)
            formes.append(_assembler_date(g.struct.field("3"), mois, g.struct.field(str(j)), g))
    chiffres = e.str.contains(r"^\d{8}$")
    # Année en tête si elle est plausible, comme 20240131 ; sinon 31012024.
    colle = pl.coalesce(
        pl.when(chiffres & e.str.slice(0, 2).is_in(["19", "20"])).then(e).str.to_date("%Y%m%d", strict=False),
        pl.when(chiffres & e.str.slice(4, 2).is_in(["19", "20"])).then(e).str.to_date("%d%m%Y", strict=False),
    )
    jours = pl.when(e.str.contains(r"^[2-6]\d{4}([.,]\d+)?$")).then(e.str.replace(",", ".", literal=True).cast(pl.Float64, strict=False))
    excel = pl.lit(datetime.datetime(1899, 12, 30)).cast(pl.Datetime("us")) + pl.duration(seconds=(jours * 86400).round().cast(pl.Int64))
    return pl.coalesce(*formes, colle.cast(pl.Datetime("us")), excel)


# --- Dialogue ------------------------------------------------------------------------


def principal():
    dialogue = os.fdopen(os.dup(1), "w", encoding="utf-8")
    entree = os.fdopen(os.dup(0), "r", encoding="utf-8")
    nul = os.open(os.devnull, os.O_RDWR)
    try:
        os.fstat(2)
    except OSError:
        os.dup2(nul, 2)
    os.dup2(nul, 0)
    os.dup2(2, 1)
    dernier = 0.0

    def dire(r):
        dialogue.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
        dialogue.flush()

    def avancer(etape, fait, total):
        nonlocal dernier
        if fait == total or time.monotonic() - dernier > 0.1:
            dernier = time.monotonic()
            dire({"id": 0, "mots": {"etape": etape, "fait": fait, "total": total}})

    a = Assemblage(avancer)
    ops = {"analyser": lambda q: a.analyser(q["chemins"], q.get("sous_dossiers", True), q.get("copies", False)), "apercu": a.apercu, "assembler": a.assembler}
    for ligne in entree:
        q = json.loads(ligne)
        try:
            r = ops[q["op"]](q)
        except Exception as e:
            r = {"echec": {"message": _raison(e)}}
        dire({"id": q.get("id"), **r})


if __name__ == "__main__":
    sys.exit(principal())
