"""Devine comment lire un CSV, sans le lire en entier.

Des extraits répartis dans tout le fichier suffisent à choisir l'encodage, le
séparateur et les types. Un CSV de 100 Go est donc analysé en un instant.
"""

from __future__ import annotations

import ast
import csv
import io
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from statistics import median

from .formule import chaine
from .operations import _litteral, decomposer

EXTRAITS = 64
TAILLE_EXTRAIT = 128 * 1024
SEPARATEURS = [(";", "Point-virgule"), (",", "Virgule"), ("\t", "Tabulation"), ("|", "Barre verticale")]
ENCODAGES = [("utf-8", "UTF-8"), ("cp1252", "Windows (cp1252)"), ("iso-8859-15", "ISO 8859-15"), ("utf-16", "UTF-16")]
NULS = ["NA", "N/A", "NULL", "null", "NaN", "nan", "#N/A", "-"]
ENTIER_MAX = 2**63 - 1
DOUTE = "que des nombres, gardés en texte dans le doute"
TYPE_VIDE = "colonne vide dans les extraits"
IGNORER = "Ignorer"  # type d'une colonne que l'on n'importe pas

# Un identifiant reste en texte, même fait de chiffres : on ne l'additionne pas, et un zéro en tête compte.
IDENTIFIANTS = set(
    "code cod num numero no n nr ref refs reference id ident identifiant siren siret nir iban rib bic ean gtin isbn sku tel telephone portable "
    "mobile fax cp postal matricule uuid guid cle key clef number".split()
)
MESURES = set(
    "montant montants mt mnt mtt ht ttc tva taxe taxes taux tx prix pu puht puttc pv pa tarif cout couts frais total totaux ttl solde soldes debit "
    "debits credit credits remise remises rabais ristourne marge marges ca chiffre base assiette valeur val somme cumul budget salaire brut net "
    "prime ecart qte qtes qt quantite quantites nb nbre nombre effectif stock poids masse volume surface superficie longueur largeur hauteur "
    "profondeur distance km kg duree heures jours minutes age score note pourcentage pourcent pct ratio coef coefficient coeff moyenne min max "
    "eur euro euros amount amounts price prices cost costs qty quantity rate rates percent tax vat balance sum avg average count revenue sales "
    "discount weight height width length size temperature temp population latitude longitude lat lon lng".split()
)

FORMATS_DATE = [
    ("%d/%m/%Y", re.compile(r"(\d{2})/(\d{2})/(\d{4})$"), (3, 2, 1)),
    ("%Y-%m-%d", re.compile(r"(\d{4})-(\d{2})-(\d{2})$"), (1, 2, 3)),
    ("%d-%m-%Y", re.compile(r"(\d{2})-(\d{2})-(\d{4})$"), (3, 2, 1)),
    ("%d.%m.%Y", re.compile(r"(\d{2})\.(\d{2})\.(\d{4})$"), (3, 2, 1)),
    ("%m/%d/%Y", re.compile(r"(\d{2})/(\d{2})/(\d{4})$"), (3, 1, 2)),
]
_HEURE = re.compile(r"(?P<date>\S{10})(?P<sep>[ T])\d{2}:\d{2}(?P<s>:\d{2})?$")


@dataclass
class Colonne:
    nom: str
    type: str  # String, Int64, Float64, Date, Datetime, Ignorer ; vide : tel que le fichier le donne
    format: str = ""  # dates seulement
    note: str = field(default="", compare=False)
    origine: str = field(default="String", compare=False)  # type donné par le fichier


@dataclass
class Lecture:
    """Réglages de lecture d'un CSV ; c'est aussi ce qui est écrit dans le script."""

    chemin: str
    encodage: str = "utf-8"
    separateur: str = ";"
    virgule: bool = False
    nuls: list = field(default_factory=list)
    colonnes: list[Colonne] = field(default_factory=list)
    sauter: int = 0  # lignes du fichier avant les titres
    entete: bool = True  # la première ligne lue contient les titres
    apercu: list[list[str]] = field(default_factory=list, compare=False)


class ImportErreur(ValueError):
    pass


def _extraits(chemin: str) -> list[bytes]:
    """Blocs de lignes entières ; le premier contient l'en-tête."""
    taille = os.path.getsize(chemin)
    if not taille:
        raise ImportErreur("Ce fichier est vide")
    blocs = []
    with open(chemin, "rb") as f:
        if taille <= EXTRAITS * TAILLE_EXTRAIT:
            return [f.read()]
        for i in range(EXTRAITS):
            f.seek(i * (taille - TAILLE_EXTRAIT) // (EXTRAITS - 1))
            bloc = f.read(TAILLE_EXTRAIT)
            if i:
                bloc = bloc[bloc.find(b"\n") + 1:]
            if i < EXTRAITS - 1:
                bloc = bloc[: bloc.rfind(b"\n") + 1]
            blocs.append(bloc)
    return blocs


def _encodage(blocs: list[bytes]) -> str:
    if blocs[0].startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        for b in blocs:
            b.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "cp1252"


def _lignes(texte: str, separateur: str) -> list[list[str]]:
    return [x for x in csv.reader(texte.splitlines(keepends=True), delimiter=separateur) if x]


_LONGUES = tuple(m for m in MESURES if len(m) >= 5)  # « montantht », écrit d'un seul mot


def mots(nom: str) -> list[str]:
    """« TxTaxe_2 » -> ["tx", "taxe"] : les mots d'un nom de colonne, sans accents ni majuscules."""
    nom = "".join(c for c in unicodedata.normalize("NFD", nom) if not unicodedata.combining(c)).replace("°", " ")
    return [m.lower() for m in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", nom)]


def role(nom: str) -> str:
    """Ce que dit le nom d'une colonne : « identifiant », « mesure », ou rien de sûr."""
    m = mots(nom)
    if any(x in IDENTIFIANTS or x.startswith(("code", "num", "ref")) for x in m):
        return "identifiant"
    return "mesure" if "%" in nom or "€" in nom or any(x in MESURES or x.startswith(_LONGUES) for x in m) else ""


def deviner_titres(lignes: list[list]) -> int:
    """Rang de la ligne de titres : la première presque aussi remplie que le tableau.

    Un titre de rapport, une date d'édition ou une ligne vide n'occupent qu'une ou deux cases.
    """
    remplies = [sum(1 for v in x if v not in (None, "") and str(v).strip()) for x in lignes]
    if not remplies or max(remplies) < 2:
        return 0
    # Le corps du tableau donne la largeur attendue ; une seule ligne très longue ne compte pas.
    corps = median(n for n in remplies if n >= max(remplies) / 2)
    return next((i for i, n in enumerate(remplies) if n >= max(2, 0.6 * corps)), 0)


def _sans_titres(premiere: list[str], valeurs: list[set[str]]) -> bool:
    """La première ligne ressemble-t-elle à des données plutôt qu'à des titres ?"""
    if any(not v.strip() for v in premiere) or len(set(premiere)) < len(premiere):
        return False
    typees = [i for i, v in enumerate(valeurs) if v - {""} and all(re.fullmatch(r"[-+\d][\d.,/ :-]*", x) for x in v - {""})]
    textes = [i for i in range(len(valeurs)) if i not in typees]
    if not typees or not all(re.fullmatch(r"[-+\d][\d.,/ :-]*", premiere[i]) for i in typees):
        return False
    if all(re.fullmatch(r"(19|20)\d\d", premiere[i]) for i in typees):
        return False  # des années en titres
    return not textes or any(premiere[i] in valeurs[i] for i in textes)


def _separateur(texte: str) -> str:
    """Celui qui découpe les premières lignes le plus régulièrement."""
    meilleur, note = ",", (0.0, 0)
    for s, _ in SEPARATEURS:
        tailles = Counter(len(x) for x in _lignes("".join(texte.splitlines(keepends=True)[:200]), s))
        if not tailles:
            continue
        largeur, n = tailles.most_common(1)[0]
        if largeur > 1 and (n / tailles.total(), largeur) > note:
            meilleur, note = s, (n / tailles.total(), largeur)
    return meilleur


def _date(v: str, motif, ordre) -> bool:
    m = motif.match(v)
    if not m:
        return False
    a, mois, j = (int(m.group(i)) for i in ordre)
    longueurs = (31, 29 if a % 4 == 0 and (a % 100 or a % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    return 1 <= mois <= 12 and 1 <= j <= longueurs[mois - 1]


def _type(nom: str, valeurs: set[str], virgule: bool) -> Colonne:
    valeurs = valeurs - {""}
    if not valeurs:
        return Colonne(nom, "String", note=TYPE_VIDE)
    if all(re.fullmatch(r"-?\d+", v) for v in valeurs):
        if any(re.match(r"-?0\d", v) for v in valeurs):
            return Colonne(nom, "String", note="zéros en tête conservés")
        if any(abs(int(v)) > ENTIER_MAX for v in valeurs):
            return Colonne(nom, "String", note="nombres trop longs pour un entier")
        if role(nom) != "mesure":
            return Colonne(nom, "String", note=DOUTE)
        return Colonne(nom, "Int64")
    point = "," if virgule else r"\."
    if all(re.fullmatch(rf"-?\d+(?:{point}\d+)?(?:[eE][-+]?\d+)?", v) for v in valeurs):
        if any(re.match(r"-?0\d", v) for v in valeurs):
            return Colonne(nom, "String", note="zéros en tête conservés")
        if role(nom) == "identifiant":
            return Colonne(nom, "String", note=DOUTE)
        return Colonne(nom, "Float64")
    for code, motif, ordre in FORMATS_DATE:
        if all(_date(v, motif, ordre) for v in valeurs):
            return Colonne(nom, "Date", code)
    heures = [_HEURE.match(v) for v in valeurs]
    if all(heures):
        formes = {(h["sep"], bool(h["s"])) for h in heures}
        if len(formes) == 1:
            sep, secondes = formes.pop()
            for code, motif, ordre in FORMATS_DATE:
                if all(_date(h["date"], motif, ordre) for h in heures):
                    return Colonne(nom, "Datetime", f"{code}{sep}%H:%M" + (":%S" if secondes else ""))
    return Colonne(nom, "String")


def _textes(chemin: str, encodage: str | None) -> tuple[str, list[str]]:
    """Encodage, et extraits décodés du fichier."""
    blocs = _extraits(chemin)
    encodage = encodage or _encodage(blocs)
    if encodage == "utf-16":
        # Une coupure au milieu d'un caractère rendrait les extraits illisibles.
        with open(chemin, encoding="utf-16", newline="") as f:
            textes = [f.read(EXTRAITS * TAILLE_EXTRAIT)]
    else:
        textes = [b.decode(encodage, "replace") for b in blocs]
    textes[0] = textes[0].removeprefix("\ufeff")
    if "\0" in textes[0]:
        raise ImportErreur("Ce fichier n'est pas un fichier texte")
    return encodage, textes


def _debut(texte: str, separateur: str, combien=60) -> list[tuple[int, list[str]]]:
    """Premières lignes non vides, avec le nombre de lignes du fichier qui les précèdent."""
    lecteur, sortie, avant = csv.reader(io.StringIO(texte, newline="\n"), delimiter=separateur), [], 0
    for x in lecteur:
        if x:
            sortie.append((avant, x))
        avant = lecteur.line_num
        if len(sortie) == combien:
            break
    return sortie


def analyser(
    chemin: str, encodage: str | None = None, separateur: str | None = None, virgule: bool | None = None,
    sauter: int | None = None, entete: bool | None = None,
) -> Lecture:
    """Réglages proposés ; ceux qui sont donnés sont gardés."""
    encodage, textes = _textes(chemin, encodage)
    separateur = separateur or _separateur(textes[0])
    if sauter is None:
        debut = _debut(textes[0], separateur)
        sauter = debut[deviner_titres([x for _, x in debut])][0] if debut else 0
    if sauter:
        textes[0] = "".join(io.StringIO(textes[0], newline="\n").readlines()[sauter:])
    premier = _lignes(textes[0], separateur)
    if not premier:
        raise ImportErreur("Ce fichier ne contient aucune ligne" if not sauter else "Toutes les lignes sont sautées : diminuez le nombre de lignes à sauter")
    if entete is None:
        corps = [x for x in premier[1:2000] if len(x) == len(premier[0])]
        entete = not corps or not _sans_titres(premier[0], [set(c) for c in zip(*corps, strict=True)])
    noms = _noms_uniques(premier[0]) if entete else [f"column_{i}" for i in range(len(premier[0]))]
    lignes = premier[1:] if entete else list(premier)
    for t in textes[1:]:
        lignes += _lignes(t, separateur)
    # Une coupure dans un texte entre guillemets donne des lignes bancales.
    utiles = [x for x in lignes if len(x) == len(noms)]
    colonnes = [set(c) for c in zip(*utiles, strict=True)] if utiles else [set() for _ in noms]
    if virgule is None:
        virgule = separateur != "," and any(
            any(re.fullmatch(r"-?\d+,\d+", v) for v in c) and all(re.fullmatch(r"(-?\d+(,\d+)?)?", v) or v in NULS for v in c)
            for c in colonnes
        )
    lecture = Lecture(chemin, encodage, separateur, virgule, sauter=sauter, entete=entete, apercu=lignes[:100])
    nuls = set()
    for nom, valeurs in zip(noms, colonnes, strict=True):
        presents = valeurs & set(NULS)
        c = _type(nom, valeurs - presents, virgule)
        if presents and (c.type != "String" or c.note == DOUTE):
            nuls |= presents
        elif presents:
            c = _type(nom, valeurs, virgule)
        if not valeurs - {""} and utiles and sans_nom(nom):
            c = Colonne(nom, IGNORER, note="vide et sans titre")
        lecture.colonnes.append(c)
    lecture.nuls = sorted(nuls)
    return lecture


def sans_nom(nom: str) -> bool:
    """Titre vide, ou inventé par Polars faute de mieux."""
    return bool(re.fullmatch(r"\s*|_duplicated_\d+|__UNNAMED__\d+|column_\d+", nom))


def _noms_uniques(entete: list[str]) -> list[str]:
    """Mêmes noms que Polars pour les titres vides ou répétés, sinon une erreur claire."""
    doubles = [n for n, k in Counter(entete).items() if k > 1]
    if doubles:
        # Polars numérote lui-même les doublons.
        vus, sortie = Counter(), []
        for n in entete:
            sortie.append(f"{n}_duplicated_{vus[n] - 1}" if vus[n] else n)
            vus[n] += 1
        return sortie
    return entete


# --- Écriture et relecture dans le script ----------------------------------


def ecrire(nom: str, l: Lecture) -> str:
    source = chaine(l.chemin)
    if l.encodage != "utf-8":
        source = f"en_utf8({source}, {chaine(l.encodage)})"
    args = [source, f"separator={chaine(l.separateur)}"]
    if l.sauter:
        args.append(f"skip_lines={l.sauter}")
    if not l.entete:
        args.append("has_header=False")
    if l.virgule:
        args.append("decimal_comma=True")
    if l.nuls:
        args.append(f"null_values=[{', '.join(map(chaine, l.nuls))}]")
    types = ", ".join(f"{chaine(c.nom)}: pl.{'String' if c.type in ('Date', 'Datetime', IGNORER) else c.type}" for c in l.colonnes)
    args.append(f"schema_overrides={{{types}}}")
    code = f"{nom} = pl.scan_csv({', '.join(args)}){sans_ignorees(l.colonnes)}"
    dates = [
        f"pl.col({chaine(c.nom)}).str.{'to_date' if c.type == 'Date' else 'to_datetime'}({chaine(c.format)})"
        for c in l.colonnes
        if c.type in ("Date", "Datetime")
    ]
    return code + (f".with_columns({', '.join(dates)})" if dates else "")


def sans_ignorees(colonnes: list[Colonne]) -> str:
    ignorees = [chaine(c.nom) for c in colonnes if c.type == IGNORER]
    if colonnes and len(ignorees) == len(colonnes):
        raise ImportErreur("Gardez au moins une colonne")
    return f".drop([{', '.join(ignorees)}])" if ignorees else ""


def lire(code: str) -> tuple[str, Lecture] | None:
    """Inverse de `ecrire`. None si la ligne a été écrite autrement."""
    try:
        noeud = ast.parse(code).body[0]
        ins = decomposer(noeud)
        methode, args, kw = ins.appels[0]
        if ins.base != "pl" or methode != "scan_csv" or len(ins.appels) > 3:
            return None
        source, encodage = args[0], "utf-8"
        if isinstance(source, ast.Call):
            source, encodage = (_litteral(a) for a in source.args)
        types = kw["schema_overrides"]
        colonnes = [Colonne(k.value, v.attr) for k, v in zip(types.keys, types.values, strict=True)]
        par_nom = {c.nom: c for c in colonnes}
        suite = ins.appels[1:]
        if suite and suite[0][0] == "drop":
            for c in suite.pop(0)[1][0]:
                par_nom[c].type = IGNORER
        if suite:
            for a in suite[0][1]:
                c = par_nom[a.func.value.value.args[0].value]
                c.type = {"to_date": "Date", "to_datetime": "Datetime"}[a.func.attr]
                c.format = a.args[0].value
        l = Lecture(source, encodage, kw["separator"], kw.get("decimal_comma", False), kw.get("null_values", []), colonnes, kw.get("skip_lines", 0), kw.get("has_header", True))
        if ast.dump(ast.parse(ecrire(ins.cible, l)).body[0]) == ast.dump(noeud):
            return ins.cible, l
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, SyntaxError):  # ImportErreur en est une
        pass
    return None


def en_texte(code: str, colonne: str) -> str | None:
    """Même lecture, mais avec cette colonne en texte."""
    trouve = lire(code)
    if not trouve:
        return None
    nom, l = trouve
    for c in l.colonnes:
        if c.nom == colonne and c.type != "String":
            c.type, c.format = "String", ""
            return ecrire(nom, l)
    return None
