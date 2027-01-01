"""Traduit une formule de style Excel français en expression Polars.

    SI([montant] > 100; "grand"; "petit")
    SOMME([montant]) PAR [region]

La traduction ne dépend pas du schéma de la table. Une même formule donne donc
toujours le même code, ce qui permet de vérifier qu'une ligne du script
correspond encore à la formule écrite en commentaire.
"""

from __future__ import annotations

import ast
import json
import re
import unicodedata
from dataclasses import dataclass


class FormuleErreur(ValueError):
    """Formule invalide. `position` est l'indice du caractère fautif."""

    def __init__(self, message: str, position: int = 0):
        super().__init__(message)
        self.position = position


def chaine(texte: str) -> str:
    """Littéral Python entre guillemets doubles."""
    return json.dumps(texte, ensure_ascii=False)


# Priorités de Python, de la plus faible à la plus forte.
COMPARAISON, ET_BIT, SOMME, PRODUIT, UNAIRE, PUISSANCE, ATOME = range(1, 8)


@dataclass
class Noeud:
    code: str
    priorite: int = ATOME
    genre: str = "expr"  # expr, nombre, texte, bool

    def brut(self, minimum: int = 0) -> str:
        return f"({self.code})" if self.priorite < minimum else self.code

    def expr(self, minimum: int = 0) -> str:
        """Code qui est forcément une expression Polars."""
        if self.genre != "expr":
            return f"pl.lit({self.code})"
        return self.brut(minimum)

    def methode(self, appel: str) -> Noeud:
        return Noeud(f"{self.expr(ATOME)}.{appel}")


# --- Découpage en jetons ---------------------------------------------------

_JETONS = re.compile(
    r"""(?P<espace>\s+)
      | (?P<nombre>\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?)
      | (?P<colonne>\[[^\[\]]+\])
      | (?P<texte>"(?:[^"]|"")*")
      | (?P<nom>[^\W\d]\w*(?:\.[^\W\d]\w*)*)
      | (?P<op><>|<=|>=|[-+*/^&=<>%();,])""",
    re.VERBOSE,
)


def _jetons(source: str):
    position, sortie = 0, []
    while position < len(source):
        m = _JETONS.match(source, position)
        if not m:
            c = source[position]
            aide = {
                "[": "le crochet « [ » n'est pas refermé",
                '"': "le guillemet n'est pas refermé",
                "'": 'les textes se mettent entre guillemets doubles "…"',
            }.get(c, f"caractère inattendu « {c} »")
            raise FormuleErreur(aide, position)
        if m.lastgroup != "espace":
            sortie.append((m.lastgroup, m.group(), position))
        position = m.end()
    sortie.append(("fin", "", len(source)))
    return sortie


def _cle(nom: str) -> str:
    """Nom de fonction sans accents, en majuscules."""
    nom = unicodedata.normalize("NFD", nom)
    return "".join(c for c in nom if not unicodedata.combining(c)).upper()


# --- Fonctions -------------------------------------------------------------


@dataclass
class Fonction:
    construire: object
    mini: int
    maxi: int | None
    usage: str
    aide: str


FONCTIONS: dict[str, Fonction] = {}


def fonction(noms: str, mini: int, maxi: int | None, usage: str, aide: str):
    def enregistrer(f):
        fiche = Fonction(f, mini, maxi, usage, aide)
        for nom in noms.split():
            FONCTIONS[nom] = fiche
        return f

    return enregistrer


def _simple(noms, usage, aide, appel):
    fonction(noms, 1, 1, usage, aide)(lambda a: a[0].methode(appel))


def _entier(n: Noeud, quoi: str) -> int:
    if n.genre != "nombre" or not n.code.isdigit():
        raise FormuleErreur(f"{quoi} doit être un nombre entier positif")
    return int(n.code)


def _litteral_texte(n: Noeud, quoi: str) -> str:
    if n.genre != "texte":
        raise FormuleErreur(f'{quoi} doit être un texte entre guillemets, par exemple "abc"')
    return n.code


def _condition(n: Noeud) -> str:
    return n.expr()


@fonction("SI IF", 2, 3, "SI(condition; si vrai; si faux)", "Choisit une valeur selon une condition")
def _si(a):
    sinon = a[2].expr() if len(a) > 2 else "None"
    return Noeud(f"pl.when({_condition(a[0])}).then({a[1].expr()}).otherwise({sinon})")


@fonction("SI.CONDITIONS IFS", 2, None, "SI.CONDITIONS(cond1; val1; cond2; val2; …; sinon)", "Plusieurs conditions à la suite")
def _si_conditions(a):
    code = "pl"
    for i in range(0, len(a) - 1, 2):
        code += f".when({_condition(a[i])}).then({a[i + 1].expr()})"
    sinon = a[-1].expr() if len(a) % 2 else "None"
    return Noeud(f"{code}.otherwise({sinon})")


def _logique(op):
    def construire(a):
        if len(a) == 1:
            return a[0]
        return Noeud(f" {op} ".join(x.expr(ATOME) for x in a), COMPARAISON)

    return construire


fonction("ET AND", 1, None, "ET(cond1; cond2; …)", "Vrai si toutes les conditions sont vraies")(_logique("&"))
fonction("OU OR", 1, None, "OU(cond1; cond2; …)", "Vrai si une condition au moins est vraie")(_logique("|"))


@fonction("NON NOT", 1, 1, "NON(condition)", "Inverse une condition")
def _non(a):
    return Noeud(f"~{a[0].expr(ATOME)}", UNAIRE)


_simple("ESTVIDE ISBLANK", "ESTVIDE([a])", "Vrai si la valeur est vide", "is_null()")


@fonction("SI.VIDE COALESCE", 2, None, "SI.VIDE([a]; valeur)", "Remplace les valeurs vides")
def _si_vide(a):
    return Noeud(f"pl.coalesce({', '.join(x.expr() for x in a)})")


@fonction("DANS IN", 2, None, 'DANS([a]; "x"; "y")', "Vrai si la valeur fait partie de la liste")
def _dans(a):
    for x in a[1:]:
        if x.genre == "expr":
            return _dans_dates(a)
    codes = [x.code for x in a[1:]]
    if any(re.search(r"[.e]", x.code) for x in a[1:] if x.genre == "nombre"):
        codes = [f"{c}.0" if x.genre == "nombre" and re.fullmatch(r"-?\d+", c) else c for x, c in zip(a[1:], codes, strict=True)]
    return a[0].methode(f"is_in([{', '.join(codes)}])")


def _dans_dates(a):
    """Liste de DATE(…) ou de DATEHEURE(…) : Polars les veut dans une série."""
    lues = [re.fullmatch(r"pl\.(date|datetime)\(([\d, ]+)\)", x.code) for x in a[1:]]
    if None in lues or len({m[1] for m in lues}) > 1:
        raise FormuleErreur("DANS attend une liste de valeurs fixes, toutes du même type")
    textes = []
    for m in lues:
        n = [*map(int, m[2].split(","))]
        jour = f"{n[0]:04}-{n[1]:02}-{n[2]:02}"
        n += [0] * (7 - len(n))
        textes.append(chaine(jour if m[1] == "date" else f"{jour} {n[3]:02}:{n[4]:02}:{n[5]:02}" + (f".{n[6]:06}" if n[6] else "")))
    lire = "str.to_date()" if lues[0][1] == "date" else 'str.to_datetime("%Y-%m-%d %H:%M:%S%.f")'
    return a[0].methode(f"is_in(pl.Series([{', '.join(textes)}]).{lire}.implode())")


def _agregat(noms, usage, aide, methode, horizontal=None):
    """Un argument : toute la colonne. Plusieurs : les valeurs de la ligne."""

    def construire(a):
        if len(a) == 1:
            return a[0].methode(methode)
        return Noeud(f"pl.{horizontal}({', '.join(x.expr() for x in a)})")

    fonction(noms, 1, None if horizontal else 1, usage, aide)(construire)


_agregat("SOMME SUM", "SOMME([a]) ou SOMME([a]; [b])", "Total de la colonne, ou de la ligne si plusieurs colonnes", "sum()", "sum_horizontal")
_agregat("MOYENNE AVERAGE", "MOYENNE([a]) ou MOYENNE([a]; [b])", "Moyenne de la colonne ou de la ligne", "mean()", "mean_horizontal")
_agregat("MIN", "MIN([a]) ou MIN([a]; [b])", "Plus petite valeur", "min()", "min_horizontal")
_agregat("MAX", "MAX([a]) ou MAX([a]; [b])", "Plus grande valeur", "max()", "max_horizontal")
_agregat("MEDIANE MEDIAN", "MEDIANE([a])", "Médiane de la colonne", "median()")
_agregat("ECARTYPE STDEV", "ECARTYPE([a])", "Écart-type de la colonne", "std()")
_agregat("VAR", "VAR([a])", "Variance de la colonne", "var()")
_agregat("NBVAL COUNTA", "NBVAL([a])", "Nombre de valeurs non vides", "count()")
_agregat("NB.UNIQUE", "NB.UNIQUE([a])", "Nombre de valeurs différentes", "n_unique()")


@fonction("NB.LIGNES", 0, 0, "NB.LIGNES() PAR [a]", "Nombre de lignes")
def _nb_lignes(a):
    return Noeud("pl.len()")


@fonction("NO.LIGNE", 0, 0, "NO.LIGNE() PAR [a] TRI [b]", "Numéro de ligne, en partant de 1")
def _no_ligne(a):
    return Noeud("pl.int_range(1, pl.len() + 1)")


_simple("CUMUL", "CUMUL([a]) PAR [b] TRI [date]", "Total cumulé ligne après ligne", "cum_sum()")
_simple("RANG RANK", "RANG([a]) PAR [b]", "Rang, 1 pour la plus grande valeur", 'rank("min", descending=True)')


@fonction("PRECEDENT", 1, 2, "PRECEDENT([a]; 1) TRI [date]", "Valeur d'une ligne précédente")
def _precedent(a):
    return a[0].methode(f"shift({_entier(a[1], 'Le décalage') if len(a) > 1 else 1})")


@fonction("SUIVANT", 1, 2, "SUIVANT([a]; 1) TRI [date]", "Valeur d'une ligne suivante")
def _suivant(a):
    return a[0].methode(f"shift(-{_entier(a[1], 'Le décalage') if len(a) > 1 else 1})")


# Nombres
@fonction("ARRONDI ROUND", 1, 2, "ARRONDI([a]; 2)", "Arrondit à n décimales")
def _arrondi(a):
    n = _entier(a[1], "Le nombre de décimales") if len(a) > 1 else 0
    return a[0].methode(f'round({n}, mode="half_away_from_zero")')


def _multiple(nom):
    def construire(a):
        if len(a) == 1:
            return a[0].methode(f"{nom}()")
        pas = a[1].brut(ATOME)
        return Noeud(f"({a[0].expr(PRODUIT)} / {pas}).{nom}() * {pas}", PRODUIT)

    return construire


fonction("PLAFOND CEILING", 1, 2, "PLAFOND([a]; 5)", "Arrondit au multiple supérieur")(_multiple("ceil"))
fonction("PLANCHER FLOOR", 1, 2, "PLANCHER([a]; 5)", "Arrondit au multiple inférieur")(_multiple("floor"))
_simple("ENT INT", "ENT([a])", "Partie entière", "floor().cast(pl.Int64)")
_simple("ABS", "ABS([a])", "Valeur absolue", "abs()")
_simple("RACINE SQRT", "RACINE([a])", "Racine carrée", "sqrt()")
_simple("EXP", "EXP([a])", "Exponentielle", "exp()")
_simple("LN", "LN([a])", "Logarithme népérien", "log()")
_simple("LOG10", "LOG10([a])", "Logarithme décimal", "log10()")


@fonction("PUISSANCE POWER", 2, 2, "PUISSANCE([a]; 2)", "Élève à une puissance")
def _puissance(a):
    return Noeud(f"{a[0].expr(ATOME)} ** {a[1].brut(ATOME)}", PUISSANCE)


@fonction("MOD", 2, 2, "MOD([a]; 7)", "Reste de la division")
def _mod(a):
    return Noeud(f"{a[0].expr(PRODUIT)} % {a[1].brut(UNAIRE)}", PRODUIT)


# Textes
@fonction("GAUCHE LEFT", 1, 2, "GAUCHE([a]; 3)", "Premiers caractères")
def _gauche(a):
    return a[0].methode(f"str.head({_entier(a[1], 'Le nombre de caractères') if len(a) > 1 else 1})")


@fonction("DROITE RIGHT", 1, 2, "DROITE([a]; 3)", "Derniers caractères")
def _droite(a):
    return a[0].methode(f"str.tail({_entier(a[1], 'Le nombre de caractères') if len(a) > 1 else 1})")


@fonction("STXT MID", 3, 3, "STXT([a]; 2; 4)", "Extrait des caractères : début, longueur")
def _stxt(a):
    debut = _entier(a[1], "La position de départ")
    if debut < 1:
        raise FormuleErreur("La position de départ commence à 1")
    return a[0].methode(f"str.slice({debut - 1}, {_entier(a[2], 'La longueur')})")


_simple("NBCAR LEN", "NBCAR([a])", "Nombre de caractères", "str.len_chars()")
_simple("MAJUSCULE UPPER", "MAJUSCULE([a])", "Met en majuscules", "str.to_uppercase()")
_simple("MINUSCULE LOWER", "MINUSCULE([a])", "Met en minuscules", "str.to_lowercase()")
_simple("NOMPROPRE PROPER", "NOMPROPRE([a])", "Met une majuscule à chaque mot", "str.to_titlecase()")


@fonction("SUPPRESPACE TRIM", 1, 1, "SUPPRESPACE([a])", "Retire les espaces en trop")
def _supprespace(a):
    return a[0].methode(r'str.strip_chars().str.replace_all(r" {2,}", " ")')


# Recherches : majuscules et minuscules sont confondues, sauf si le dernier argument est VRAI.
RECHERCHES = {"SUBSTITUE": 3, "SUBSTITUTE": 3, "CONTIENT": 2, "COMMENCE.PAR": 2, "FINIT.PAR": 2}
_CASSE = "Ajoutez VRAI à la fin pour distinguer les majuscules"


def _respecter(a, i: int) -> bool:
    if len(a) <= i:
        return False
    if a[i].genre != "bool":
        raise FormuleErreur("Le dernier argument est VRAI pour distinguer les majuscules, ou FAUX")
    return a[i].code == "True"


def _motif(n: Noeud, quoi: str, avant="", apres="") -> str:
    """Le texte cherché, en expression régulière qui ignore la casse."""
    texte = ast.literal_eval(_litteral_texte(n, quoi))
    return chaine("(?i)" + avant + re.sub(r"([\\.+*?()|\[\]{}^$])", r"\\\1", texte) + apres)


@fonction("SUBSTITUE SUBSTITUTE", 3, 4, 'SUBSTITUE([a]; "x"; "y")', f"Remplace un texte par un autre. {_CASSE}")
def _substitue(a):
    x, y = _litteral_texte(a[1], "Le texte cherché"), _litteral_texte(a[2], "Le remplacement")
    if _respecter(a, 3):
        return a[0].methode(f"str.replace_all({x}, {y}, literal=True)")
    return a[0].methode(f"str.replace_all({_motif(a[1], 'Le texte cherché')}, {y.replace('$', '$$')})")


@fonction("CONTIENT", 2, 3, 'CONTIENT([a]; "x")', f"Vrai si le texte contient x. {_CASSE}")
def _contient(a):
    if _respecter(a, 2):
        return a[0].methode(f"str.contains({_litteral_texte(a[1], 'Le texte cherché')}, literal=True)")
    return a[0].methode(f"str.contains({_motif(a[1], 'Le texte cherché')})")


@fonction("COMMENCE.PAR", 2, 3, 'COMMENCE.PAR([a]; "x")', f"Vrai si le texte commence par x. {_CASSE}")
def _commence(a):
    if _respecter(a, 2):
        return a[0].methode(f"str.starts_with({_litteral_texte(a[1], 'Le début')})")
    return a[0].methode(f"str.contains({_motif(a[1], 'Le début', avant='^')})")


@fonction("FINIT.PAR", 2, 3, 'FINIT.PAR([a]; "x")', f"Vrai si le texte finit par x. {_CASSE}")
def _finit(a):
    if _respecter(a, 2):
        return a[0].methode(f"str.ends_with({_litteral_texte(a[1], 'La fin')})")
    return a[0].methode(f"str.contains({_motif(a[1], 'La fin', apres='$')})")


def distinguer_casse(source: str) -> str:
    """La même formule, où chaque recherche distingue les majuscules : c'était la règle jusqu'à la version 0.7."""
    jetons, pile, ajouts = _jetons(source), [], []
    for k, (genre, texte, position) in enumerate(jetons):
        if texte == "(" and genre == "op":
            avant = jetons[k - 1] if k else ("", "", 0)
            pile.append([RECHERCHES.get(_cle(avant[1])) if avant[0] == "nom" else None, 1])
        elif texte == ";" and genre == "op" and pile:
            pile[-1][1] += 1
        elif texte == ")" and genre == "op" and pile:
            attendus, n = pile.pop()
            if n == attendus:
                ajouts.append(position)
    for p in reversed(ajouts):
        source = source[:p] + "; VRAI" + source[p:]
    return source


@fonction("REGEX.EXTRAIRE", 2, 2, r'REGEX.EXTRAIRE([a]; "(\d+)")', "Premier groupe d'une expression régulière")
def _regex(a):
    return a[0].methode(f"str.extract({_litteral_texte(a[1], 'Le motif')}, 1)")


def _concat(a):
    return Noeud(f"pl.concat_str([{', '.join(x.expr() for x in a)}], ignore_nulls=True)")


fonction("CONCAT CONCATENER", 1, None, 'CONCAT([a]; " "; [b])', "Colle des textes, comme &")(_concat)


# Conversions
_FORMATS = [("aaaa", "%Y"), ("yyyy", "%Y"), ("aa", "%y"), ("yy", "%y"), ("jj", "%d"), ("hh", "%H"), ("ss", "%S")]


def format_date(modele: str) -> str:
    """jj/mm/aaaa hh:mm:ss vers le format strftime. mm vaut minutes après hh."""
    sortie, apres_heure, i = "", False, 0
    while i < len(modele):
        reste = modele[i:].lower()
        for motif, code in _FORMATS:
            if reste.startswith(motif):
                sortie, i, apres_heure = sortie + code, i + len(motif), code == "%H"
                break
        else:
            if reste.startswith("mm"):
                sortie, i, apres_heure = sortie + ("%M" if apres_heure else "%m"), i + 2, False
            else:
                sortie, i = sortie + modele[i].replace("%", "%%"), i + 1
    return sortie


@fonction("TEXTE TEXT", 1, 2, 'TEXTE([a]) ou TEXTE([date]; "jj/mm/aaaa")', "Convertit en texte")
def _texte(a):
    if len(a) == 1:
        return a[0].methode("cast(pl.String)")
    modele = json.loads(_litteral_texte(a[1], "Le format"))
    code = format_date(modele)
    if "%" not in code:
        raise FormuleErreur('Seuls les formats de date sont reconnus, par exemple "jj/mm/aaaa"')
    return a[0].methode(f"dt.strftime({chaine(code)})")


@fonction("CNUM VALUE", 1, 1, 'CNUM([a])', "Convertit un texte comme « 1 234,5 » en nombre")
def _cnum(a):
    return a[0].methode(r'str.replace_all(r"\s", "").str.replace(",", ".", literal=True).cast(pl.Float64)')


@fonction("DATEVAL DATEVALUE", 1, 2, 'DATEVAL([a]; "jj/mm/aaaa")', "Convertit un texte en date")
def _dateval(a):
    modele = json.loads(_litteral_texte(a[1], "Le format")) if len(a) > 1 else "jj/mm/aaaa"
    return a[0].methode(f"str.to_date({chaine(format_date(modele))})")


# Dates
@fonction("DATE", 3, 3, "DATE(2026; 12; 31)", "Construit une date : année, mois, jour")
def _date(a):
    return Noeud(f"pl.date({', '.join(x.brut() for x in a)})")


@fonction("DATEHEURE", 6, 7, "DATEHEURE(2026; 12; 31; 23; 59; 0)", "Construit une date avec l'heure")
def _dateheure(a):
    return Noeud(f"pl.datetime({', '.join(x.brut() for x in a)})")


_simple("ANNEE YEAR", "ANNEE([date])", "Année", "dt.year()")
_simple("MOIS MONTH", "MOIS([date])", "Mois, de 1 à 12", "dt.month()")
_simple("JOUR DAY", "JOUR([date])", "Jour du mois", "dt.day()")
_simple("TRIMESTRE", "TRIMESTRE([date])", "Trimestre, de 1 à 4", "dt.quarter()")
_simple("NO.SEMAINE", "NO.SEMAINE([date])", "Numéro de semaine ISO", "dt.week()")
_simple("HEURE HOUR", "HEURE([date])", "Heure", "dt.hour()")
_simple("MINUTE", "MINUTE([date])", "Minutes", "dt.minute()")
_simple("SECONDE SECOND", "SECONDE([date])", "Secondes", "dt.second()")
_simple("DEBUT.MOIS", "DEBUT.MOIS([date])", "Premier jour du mois", "dt.month_start()")


@fonction("JOURSEM WEEKDAY", 1, 2, "JOURSEM([date]; 2)", "Jour de la semaine : 1 = dimanche, ou 1 = lundi avec le type 2")
def _joursem(a):
    genre = _entier(a[1], "Le type") if len(a) > 1 else 1
    if genre == 2:
        return a[0].methode("dt.weekday()")
    if genre == 1:
        return Noeud(f"{a[0].expr(ATOME)}.dt.weekday() % 7 + 1", SOMME)
    raise FormuleErreur("Le type vaut 1 (dimanche = 1) ou 2 (lundi = 1)")


@fonction("JOURS DAYS", 2, 2, "JOURS([fin]; [debut])", "Nombre de jours entre deux dates")
def _jours(a):
    return Noeud(f"({a[0].expr(SOMME)} - {a[1].expr(PRODUIT)}).dt.total_days()")


@fonction("MOIS.DECALER EDATE", 2, 2, "MOIS.DECALER([date]; 3)", "Ajoute ou retire des mois")
def _mois_decaler(a):
    m = re.fullmatch(r"-?\d+", a[1].code) if a[1].genre == "nombre" else None
    if not m:
        raise FormuleErreur("Le nombre de mois doit être un entier")
    return a[0].methode(f'dt.offset_by("{m.group()}mo")')


@fonction("FIN.MOIS EOMONTH", 1, 1, "FIN.MOIS([date])", "Dernier jour du mois")
def _fin_mois(a):
    return a[0].methode("dt.month_end()")


_REFUS = {
    "RECHERCHEV": "RECHERCHEV se fait avec « Ramener une valeur », dans le menu « Champ »",
    "RECHERCHEX": "RECHERCHEX se fait avec « Ramener une valeur », dans le menu « Champ »",
    "VLOOKUP": "VLOOKUP se fait avec « Ramener une valeur », dans le menu « Champ »",
    "SOMME.SI": "Écrivez SOMME(SI(condition; [a]; 0)) PAR [b]",
    "NB.SI": "Écrivez SOMME(SI(condition; 1; 0)) PAR [b]",
    "AUJOURDHUI": "Écrivez une date fixe, par exemple DATE(2026; 12; 31), pour que le résultat reste reproductible",
    "MAINTENANT": "Écrivez une date fixe avec DATEHEURE, pour que le résultat reste reproductible",
}


# --- Analyse ---------------------------------------------------------------


class _Analyse:
    def __init__(self, source: str):
        self.jetons = _jetons(source)
        self.i = 0

    @property
    def jeton(self):
        return self.jetons[self.i]

    def avancer(self):
        j = self.jeton
        self.i += 1
        return j

    def est(self, *textes):
        return self.jeton[0] == "op" and self.jeton[1] in textes

    def mot(self, *mots):
        return self.jeton[0] == "nom" and _cle(self.jeton[1]) in mots

    def attendre(self, texte, message):
        if not self.est(texte):
            raise FormuleErreur(message, self.jeton[2])
        self.avancer()

    def tout(self) -> Noeud:
        if self.jeton[0] == "fin":
            raise FormuleErreur("La formule est vide")
        n = self.comparaison()
        if self.jeton[0] != "fin":
            texte = self.jeton[1]
            aide = f"« {texte} » n'est pas attendu ici"
            if texte == ",":
                aide = "Les arguments se séparent par un point-virgule « ; »"
            raise FormuleErreur(aide, self.jeton[2])
        return n

    def comparaison(self) -> Noeud:
        g = self.concatenation()
        if self.est("=", "<>", "<", ">", "<=", ">="):
            op = self.avancer()[1]
            d = self.concatenation()
            if g.genre != "expr" and d.genre != "expr":
                g = Noeud(g.expr())
            if op == "<>":
                # Comme dans Excel, une cellule vide est différente de « x ».
                g = Noeud(f"{g.expr(ATOME)}.ne_missing({d.brut()})")
            else:
                op = "==" if op == "=" else op
                g = Noeud(f"{g.brut(SOMME)} {op} {d.brut(SOMME)}", COMPARAISON)
            if self.est("=", "<>", "<", ">", "<=", ">="):
                raise FormuleErreur("Pour combiner des comparaisons, utilisez ET(…; …)", self.jeton[2])
        return g

    def concatenation(self) -> Noeud:
        morceaux = [self.somme()]
        while self.est("&"):
            self.avancer()
            morceaux.append(self.somme())
        return morceaux[0] if len(morceaux) == 1 else _concat(morceaux)

    def _gauche(self, suivant, ops, priorite):
        g = suivant()
        while self.est(*ops):
            _, op, position = self.avancer()
            d = suivant()
            for x in (g, d):
                if x.genre == "texte":
                    raise FormuleErreur("Un texte ne se calcule pas. Pour coller des textes, utilisez &", position)
            gauche = g.brut(priorite) if d.genre == "expr" else g.expr(priorite)
            g = Noeud(f"{gauche} {op} {d.brut(priorite + 1)}", priorite)
        return g

    def somme(self):
        return self._gauche(self.produit, "+-", SOMME)

    def produit(self):
        return self._gauche(self.puissance, "*/", PRODUIT)

    def puissance(self):
        g = self.unaire()
        while self.est("^"):
            self.avancer()
            d = self.unaire()
            # Python associe ** à droite, Excel à gauche : parenthèses si besoin.
            g = Noeud(f"{g.expr(ATOME)} ** {d.brut(ATOME)}", PUISSANCE)
        return g

    def unaire(self):
        if self.est("-", "+"):
            _, op, position = self.avancer()
            n = self.unaire()
            if op == "+":
                return n
            if n.genre == "texte":
                raise FormuleErreur("Un texte ne se calcule pas", position)
            return Noeud(f"-{n.brut(ATOME)}", UNAIRE, n.genre)
        n = self.atome()
        while self.est("%"):
            self.avancer()
            n = Noeud(f"{n.expr(PRODUIT)} / 100", PRODUIT)
        return n

    def atome(self) -> Noeud:
        genre, texte, position = self.avancer()
        if genre == "nombre":
            return Noeud(re.sub(r"^0+(?=\d)", "", texte.replace(",", ".")), ATOME, "nombre")
        if genre == "texte":
            return Noeud(chaine(texte[1:-1].replace('""', '"')), ATOME, "texte")
        if genre == "colonne":
            return Noeud(f"pl.col({chaine(texte[1:-1])})")
        if genre == "op" and texte == "(":
            n = self.comparaison()
            self.attendre(")", "Il manque une parenthèse fermante")
            return n
        if genre == "nom":
            cle = _cle(texte)
            if self.est("("):
                return self.appel(cle, texte, position)
            if cle in ("VRAI", "TRUE"):
                return Noeud("True", ATOME, "bool")
            if cle in ("FAUX", "FALSE"):
                return Noeud("False", ATOME, "bool")
            return Noeud(f"pl.col({chaine(texte)})")
        if genre == "fin":
            raise FormuleErreur("La formule est incomplète", position)
        raise FormuleErreur(f"« {texte} » n'est pas attendu ici", position)

    def appel(self, cle, texte, position):
        self.avancer()
        args = []
        if not self.est(")"):
            args.append(self.comparaison())
            while self.est(";"):
                self.avancer()
                args.append(self.comparaison())
        if self.est(","):
            raise FormuleErreur("Les arguments se séparent par un point-virgule « ; »", self.jeton[2])
        self.attendre(")", f"Il manque la parenthèse fermante de {texte}")
        if cle in _REFUS:
            raise FormuleErreur(_REFUS[cle], position)
        f = FONCTIONS.get(cle)
        if not f:
            raise FormuleErreur(f"Fonction inconnue : {texte}", position)
        if len(args) < f.mini or (f.maxi is not None and len(args) > f.maxi):
            raise FormuleErreur(f"Utilisation : {f.usage}", position)
        try:
            n = f.construire(args)
        except FormuleErreur as e:
            raise FormuleErreur(str(e), position) from None
        return self.fenetre(n)

    def fenetre(self, n: Noeud) -> Noeud:
        """PAR [a], [b] TRI [c] DECROISSANT, à la manière de SQL."""
        par, tri, sens = [], [], False
        if self.mot("PAR"):
            self.avancer()
            par = self.colonnes("PAR")
        if self.mot("TRI"):
            self.avancer()
            tri = self.colonnes("TRI")
            if self.mot("CROISSANT", "DECROISSANT"):
                sens = _cle(self.avancer()[1]) == "DECROISSANT"
        if not par and not tri:
            return n
        args = [f"[{', '.join(par)}]"] if par else []
        if tri:
            args.append(f"order_by=[{', '.join(tri)}]")
            if sens:
                args.append("descending=True")
        return n.methode(f"over({', '.join(args)})")

    def colonnes(self, mot):
        noms = []
        while True:
            genre, texte, position = self.avancer()
            if genre == "colonne":
                noms.append(chaine(texte[1:-1]))
            elif genre == "nom":
                noms.append(chaine(texte))
            else:
                raise FormuleErreur(f"{mot} attend une colonne, par exemple {mot} [region]", position)
            if not self.est(","):
                return noms
            self.avancer()


def traduire(source: str) -> str:
    """Code Python de l'expression Polars équivalente à la formule."""
    decalage = len(source) - len(source.lstrip())
    corps = source.strip()
    if corps.startswith("="):
        corps, decalage = corps[1:], decalage + 1
    try:
        return _Analyse(corps).tout().expr()
    except FormuleErreur as e:
        e.position += decalage
        raise


def crochets(colonne: str) -> str:
    if "[" in colonne or "]" in colonne:
        raise FormuleErreur(f"La colonne « {colonne} » contient un crochet : renommez-la d'abord")
    return f"[{colonne}]"


def valeur(v, genre: str) -> str:
    """Valeur d'une cellule écrite comme dans une formule."""
    if genre == "Boolean":
        return "VRAI" if v else "FAUX"
    if genre == "Date":
        a, m, j = v.split("-")
        return f"DATE({int(a)}; {int(m)}; {int(j)})"
    if genre.startswith("Datetime"):
        parties = [int(x) for x in re.split(r"[-T:. ]", v)]
        return f"DATEHEURE({'; '.join(map(str, parties))})"
    if isinstance(v, (int, float)):
        return repr(v).replace(".", ",").replace("e+", "e")
    texte = str(v).replace('"', '""')
    return f'"{texte}"'
