"""Catalogue des opérations proposées en graphique.

Chaque opération sait écrire sa ligne de Python et relire cette même ligne.
Une ligne n'est reconnue que si la régénérer donne exactement le même code :
le formulaire ne peut donc pas afficher autre chose que ce qui est exécuté.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from difflib import SequenceMatcher

from . import conversion
from .formule import FormuleErreur, chaine, crochets, distinguer_casse, traduire


@dataclass
class Champ:
    nom: str
    titre: str
    genre: str  # colonne, colonnes, choix, texte, nombre, bool, table, tables, formule, valeurs, lignes
    defaut: object = None
    choix: list = field(default_factory=list)  # [(valeur, libellé)]
    sous: list = field(default_factory=list)  # champs d'une ligne répétée
    aide: str = ""
    optionnel: bool = False
    source: str = ""  # champ « table » dont viennent les colonnes
    mot: str = ""  # dans une ligne répétée, mot placé devant ; « a|b » : a sur la première ligne, b sur les suivantes
    ajout: str = ""  # bouton qui ajoute une ligne
    section: str = ""  # intertitre placé avant


TYPES = [
    ("String", "Texte"),
    ("Int64", "Entier"),
    ("Float64", "Décimal"),
    ("Boolean", "Vrai/Faux"),
    ("Date", "Date"),
    ("Datetime", "Date et heure"),
]
LIBELLES_TYPES = dict(TYPES)

FONCTIONS_GROUPE = [
    ("sum", "Somme"),
    ("mean", "Moyenne"),
    ("median", "Médiane"),
    ("min", "Minimum"),
    ("max", "Maximum"),
    ("len", "Nombre de lignes"),
    ("count", "Nombre de valeurs"),
    ("n_unique", "Nombre de valeurs différentes"),
    ("first", "Première valeur"),
    ("std", "Écart-type"),
]


def libelle_type(dtype: str) -> str:
    if dtype.startswith(("Int", "UInt")):
        return "entier"
    if dtype.startswith(("Float", "Decimal")):
        return "décimal"
    if dtype.startswith("Datetime"):
        return "date et heure"
    connus = {
        "String": "texte", "Boolean": "vrai/faux", "Date": "date", "Time": "heure",
        "Null": "vide", "Categorical": "catégorie", "Duration": "durée",
    }
    return connus.get(dtype.split("(")[0], dtype)


def liste(noms) -> str:
    return "[" + ", ".join(chaine(n) for n in noms) + "]"


def identifiant(texte: str) -> str:
    """Nom de table utilisable comme variable Python."""
    import keyword
    import unicodedata

    texte = unicodedata.normalize("NFKD", texte)
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    nom = re.sub(r"[^0-9a-zA-Z]+", "_", texte).strip("_").lower() or "table"
    if nom[0].isdigit() or keyword.iskeyword(nom) or nom in ("pl", "lf", "en_utf8", "lire_xml", "lire_sqlite", "lire_dbf", "reperer"):
        nom = "t_" + nom
    return nom


class SaisieErreur(ValueError):
    pass


def exiger(condition, message):
    if not condition:
        raise SaisieErreur(message)


# --- Lecture d'une instruction --------------------------------------------


@dataclass
class Instruction:
    """`cible = base.m1(...).m2(...)` décomposé."""

    cible: str
    base: str  # nom de table, ou "pl"
    appels: list  # [(méthode, args, kwargs)] ; valeurs littérales ou nœuds ast


def _litteral(noeud):
    try:
        return ast.literal_eval(noeud)
    except (ValueError, TypeError, SyntaxError):
        return noeud


def decomposer(noeud: ast.stmt) -> Instruction | None:
    if not (isinstance(noeud, ast.Assign) and len(noeud.targets) == 1 and isinstance(noeud.targets[0], ast.Name)):
        return None
    appels, e = [], noeud.value
    while isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute):
        kwargs = {k.arg: _litteral(k.value) for k in e.keywords}
        appels.append((e.func.attr, [_litteral(a) for a in e.args], kwargs))
        e = e.func.value
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id.startswith("lire_"):
        # Fonction d'aide qui lit un fichier : elle tient la place de `pl.scan_…`.
        appels.append(("", [_litteral(a) for a in e.args], {k.arg: _litteral(k.value) for k in e.keywords}))
        e = e.func
    if not isinstance(e, ast.Name):
        return None
    return Instruction(noeud.targets[0].id, e.id, appels[::-1])


def _expr(noeud) -> tuple[str, list] | None:
    """`pl.col("a").x().y(1)` -> ("a", [("x", [], {}), ("y", [1], {})])."""
    appels = []
    while isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Attribute):
        if isinstance(noeud.func.value, ast.Name) and noeud.func.value.id == "pl":
            appels.append((noeud.func.attr, [_litteral(a) for a in noeud.args], {}))
            racine = appels.pop()
            nom = racine[1][0] if racine[0] == "col" and racine[1] else None
            return nom, racine[0], appels[::-1]
        appels.append((noeud.func.attr, [_litteral(a) for a in noeud.args], {k.arg: _litteral(k.value) for k in noeud.keywords}))
        noeud = noeud.func.value
        while isinstance(noeud, ast.Attribute):  # espaces de noms : .str, .dt
            noeud = noeud.value
    return None


# --- Opérations ------------------------------------------------------------


class Operation:
    id = ""
    titre = ""
    icone = "applications-science-symbolic"
    champs: list[Champ] = []
    nouvelle_table = False  # résultat proposé dans une nouvelle table

    def appel(self, table: str, p: dict) -> str:
        """Partie droite de l'affectation."""
        raise NotImplementedError

    def commentaire(self, p: dict) -> str:
        return ""

    def lire(self, ins: Instruction, commentaire: str) -> dict | None:
        raise NotImplementedError

    def resume(self, p: dict) -> str:
        return ""

    def nom_propose(self, table: str, p: dict) -> str:
        return table

    def ecrire(self, table: str, p: dict, cible: str | None = None) -> str:
        code = f"{cible or table} = {self.appel(table, p)}"
        c = self.commentaire(p)
        return f"{code}  # {c}" if c else code


def _formule_en_ligne(f: str) -> str:
    f = " ".join(f.split("\n")).strip()
    return f[1:].strip() if f.startswith("=") else f


class Filtrer(Operation):
    DETAIL = " du détail"  # posé par un double clic dans une totalisation : le suivant le remplace
    id, titre, icone = "filtrer", "Filtrer", "funnel-symbolic"
    champs = [Champ("formule", "Garder les lignes où", "formule", "", aide='Exemple : ET([montant] > 100; [region] = "Bretagne")')]

    def appel(self, table, p):
        return f"{table}.filter({traduire(p['formule'])})"

    def commentaire(self, p):
        return f"filtre{self.DETAIL if p.get('detail') else ''} : {_formule_en_ligne(p['formule'])}"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] != ["filter"]:
            return None
        if commentaire.startswith("filtre : "):
            return {"formule": commentaire[len("filtre : "):]}
        if commentaire.startswith(debut := f"filtre{self.DETAIL} : "):
            return {"formule": commentaire[len(debut):], "detail": True}

    def resume(self, p):
        return _formule_en_ligne(p["formule"])


class Colonne(Operation):
    id, titre, icone = "colonne", "Ajouter un champ", "list-add-symbolic"
    champs = [
        Champ("nom", "Nom du nouveau champ", "texte", ""),
        Champ("formule", "Formule", "formule", "", aide="Exemple : [montant] * 1,2"),
        Champ("type", "Type du résultat", "choix", "auto", [("auto", "Automatique"), *TYPES]),
        Champ("tolerer", "Vider les valeurs impossibles à convertir", "bool", False),
    ]

    def appel(self, table, p):
        nom = p["nom"].strip()
        exiger(nom, "Donnez un nom au champ")
        code = traduire(p["formule"])
        if p.get("type", "auto") != "auto":
            strict = ", strict=False" if p.get("tolerer") else ""
            code = f"({code}).cast(pl.{p['type']}{strict})"
        else:
            code = f"({code})"
        return f"{table}.with_columns({code}.alias({chaine(nom)}))"

    def commentaire(self, p):
        return f"{p['nom'].strip()} = {_formule_en_ligne(p['formule'])}"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] != ["with_columns"] or len(ins.appels[0][1]) != 1:
            return None
        arg = ins.appels[0][1][0]
        if not (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "alias" and arg.args):
            return None
        nom = _litteral(arg.args[0])
        if not isinstance(nom, str) or not commentaire.startswith(nom + " = "):
            return None
        p = {"nom": nom, "type": "auto", "formule": commentaire[len(nom) + 3:], "tolerer": False}
        cast = arg.func.value
        if isinstance(cast, ast.Call) and isinstance(cast.func, ast.Attribute) and cast.func.attr == "cast" and cast.args:
            t = cast.args[0]
            if isinstance(t, ast.Attribute) and t.attr in LIBELLES_TYPES:
                # La formule peut elle-même finir par une conversion.
                if not self._identique(ins, p):
                    p |= {"type": t.attr, "tolerer": bool(cast.keywords)}
        return p

    def _identique(self, ins, p):
        try:
            a = ast.parse(self.appel(ins.base, p), mode="eval").body
        except (FormuleErreur, SaisieErreur):
            return False
        return ast.dump(a.args[0]) == ast.dump(ins.appels[0][1][0])

    def resume(self, p):
        return f"{p['nom']} = {_formule_en_ligne(p['formule'])}"


class Trier(Operation):
    id, titre, icone = "trier", "Trier", "view-sort-ascending-symbolic"
    champs = [
        Champ("cles", "Trier par", "lignes", ajout="Ajouter un tri en cas d'égalité", sous=[
            Champ("colonne", "Champ", "colonne", mot="D'abord|Puis"),
            Champ("sens", "Ordre", "choix", "asc", [("asc", "Croissant"), ("desc", "Décroissant")]),
        ])
    ]

    def appel(self, table, p):
        exiger(p["cles"], "Choisissez au moins un champ")
        noms = liste(c["colonne"] for c in p["cles"])
        sens = [c["sens"] == "desc" for c in p["cles"]]
        return f"{table}.sort({noms}, descending={sens}, nulls_last=True, maintain_order=True)"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["sort"]:
            _, args, kw = ins.appels[0]
            return {"cles": [
                {"colonne": c, "sens": "desc" if d else "asc"}
                for c, d in zip(args[0], kw["descending"], strict=True)
            ]}

    def resume(self, p):
        return ", ".join(c["colonne"] + (" ↓" if c["sens"] == "desc" else " ↑") for c in p["cles"])


class Garder(Operation):
    id, titre, icone = "garder", "Choisir les champs", "view-list-symbolic"
    champs = [Champ("colonnes", "Champs à garder, dans cet ordre", "colonnes", [], aide="Les autres champs quittent la table. Le fichier n'est pas touché.")]

    def appel(self, table, p):
        exiger(p["colonnes"], "Gardez au moins un champ")
        return f"{table}.select({liste(p['colonnes'])})"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["select"]:
            return {"colonnes": ins.appels[0][1][0]}

    def resume(self, p):
        return ", ".join(p["colonnes"])


class Supprimer(Garder):
    id, titre, icone = "supprimer", "Supprimer des champs", "user-trash-symbolic"
    champs = [Champ("colonnes", "Champs à supprimer", "colonnes", [], aide="Le fichier n'est pas touché.")]

    def appel(self, table, p):
        exiger(p["colonnes"], "Choisissez au moins un champ")
        return f"{table}.drop({liste(p['colonnes'])})"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["drop"]:
            return {"colonnes": ins.appels[0][1][0]}


class Renommer(Operation):
    id, titre, icone = "renommer", "Renommer des champs", "document-edit-symbolic"
    champs = [
        Champ("noms", "Champs à renommer", "lignes", ajout="Renommer un autre champ", sous=[
            Champ("colonne", "Champ", "colonne"),
            Champ("nouveau", "Nouveau nom", "texte", "", mot="devient"),
        ])
    ]

    def appel(self, table, p):
        exiger(p["noms"], "Choisissez au moins un champ")
        exiger(all(n["nouveau"].strip() for n in p["noms"]), "Donnez un nouveau nom à chaque champ")
        paires = ", ".join(f"{chaine(n['colonne'])}: {chaine(n['nouveau'].strip())}" for n in p["noms"])
        return f"{table}.rename({{{paires}}})"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["rename"]:
            return {"noms": [{"colonne": a, "nouveau": b} for a, b in ins.appels[0][1][0].items()]}

    def resume(self, p):
        return ", ".join(f"{n['colonne']} → {n['nouveau']}" for n in p["noms"])


class Convertir(Operation):
    id, titre, icone = "convertir", "Changer le type", "preferences-other-symbolic"
    champs = [
        Champ("types", "Champs à convertir", "lignes", ajout="Convertir un autre champ", sous=[
            Champ("colonne", "Champ", "colonne"),
            Champ("type", "Nouveau type", "choix", "String", TYPES, mot="devient"),
            Champ("format", "Format de la date", "format_date", ""),
            Champ("remplacer", "Caractères à remplacer", "remplacements", []),
        ]),
        Champ("tolerer", "Vider les valeurs impossibles à convertir", "bool", False),
    ]

    @staticmethod
    def completer(p, colonnes):
        """Ajoute le type actuel de chaque colonne : c'est lui qui décide de la façon de convertir."""
        types = dict(colonnes)
        return p | {"types": [t | {"origine": conversion.origine(types.get(t["colonne"], ""))} for t in p["types"]]}

    def appel(self, table, p):
        exiger(p["types"], "Choisissez au moins un champ")
        noms = [t["colonne"] for t in p["types"]]
        exiger(len(set(noms)) == len(noms), "Le même champ est choisi deux fois")
        try:
            morceaux = [
                conversion.ecrire(chaine(t["colonne"]), t["type"], t.get("origine", "autre"), t.get("format", ""), p.get("tolerer", False), t.get("remplacer")) for t in p["types"]
            ]
        except conversion.ConversionErreur as e:
            raise SaisieErreur(str(e)) from None
        return f"{table}.with_columns({', '.join(morceaux)})"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] != ["with_columns"] or commentaire:
            return None
        lus = [self._lire_une(arg) for arg in ins.appels[0][1]]
        if not lus or None in lus:
            return None
        # Une conversion sans valeur à vider s'écrit pareil dans les deux cas.
        tolerer = any([t.pop("tolerer") for t in lus])
        return {"types": lus, "tolerer": tolerer}

    @staticmethod
    def _lire_une(arg):
        """Retrouve l'origine et le type en comparant au code que chaque choix écrirait."""
        nom, _, appels = _expr(arg)
        attendu = ast.dump(arg)
        format_ = next((conversion.modele(a[0]) for m, a, _ in appels if m in ("to_date", "to_datetime", "to_string") and a), "")
        if any(m == "sub" for m, _, _ in appels):
            format_ = conversion.NUMERO_EXCEL
        remplacer = []
        for m, a, k in appels:
            if m != "replace_all" or not k.get("literal"):
                break
            remplacer.append(a)
        plus = {"remplacer": remplacer} if remplacer else {}
        for origine in conversion.ORIGINES:
            for type_, _ in TYPES:
                for tolerer in (False, True):
                    try:
                        code = conversion.ecrire(chaine(nom), type_, origine, format_, tolerer, remplacer)
                    except conversion.ConversionErreur:
                        continue
                    if ast.dump(ast.parse(code, mode="eval").body) == attendu:
                        return {"colonne": nom, "type": type_, "format": format_, "origine": origine, "tolerer": tolerer} | plus
        return None

    def resume(self, p):
        return ", ".join(f"{t['colonne']} : {LIBELLES_TYPES[t['type']].lower()}" for t in p["types"])


class Dedoublonner(Operation):
    id, titre, icone = "dedoublonner", "Supprimer les doublons", "edit-copy-symbolic"
    champs = [Champ("colonnes", "Champs à comparer", "colonnes", [], optionnel=True, aide="Deux lignes sont des doublons quand elles ont les mêmes valeurs dans ces champs. La première est gardée.")]

    def appel(self, table, p):
        sous = f"subset={liste(p['colonnes'])}, " if p["colonnes"] else ""
        return f'{table}.unique({sous}keep="first", maintain_order=True)'

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["unique"]:
            return {"colonnes": ins.appels[0][2].get("subset", [])}

    def resume(self, p):
        return ", ".join(p["colonnes"]) or "tous les champs"


class RetirerVides(Operation):
    id, titre, icone = "retirer_vides", "Supprimer les lignes vides", "edit-clear-all-symbolic"
    champs = [Champ("colonnes", "Champs à vérifier", "colonnes", [], optionnel=True, aide="Une ligne est supprimée dès qu'un de ces champs y est vide.")]

    def appel(self, table, p):
        return f"{table}.drop_nulls({liste(p['colonnes']) if p['colonnes'] else ''})"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["drop_nulls"]:
            args = ins.appels[0][1]
            return {"colonnes": args[0] if args else []}

    resume = Dedoublonner.resume


class Limiter(Operation):
    id, titre, icone = "limiter", "Garder les premières lignes", "go-top-symbolic"
    champs = [Champ("n", "Nombre de lignes", "nombre", 1000)]

    def appel(self, table, p):
        return f"{table}.head({int(p['n'])})"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["head"]:
            return {"n": ins.appels[0][1][0]}

    def resume(self, p):
        return f"{p['n']} lignes"


class Regrouper(Operation):
    id, titre, icone = "regrouper", "Regrouper", "view-grid-symbolic"
    nouvelle_table = True
    champs = [
        Champ("cles", "1. Regrouper par", "colonnes", [], optionnel=True, aide="Le résultat aura une ligne par valeur différente : par client, par mois…"),
        Champ("calculs", "2. Calculer pour chaque groupe", "lignes", ajout="Ajouter un calcul", sous=[
            Champ("fonction", "Calcul", "choix", "sum", FONCTIONS_GROUPE),
            Champ("colonne", "Champ", "colonne", mot="de"),
            Champ("nom", "Nom du résultat", "texte", "", optionnel=True, mot="nommé"),
        ]),
    ]

    @staticmethod
    def _nom(c):
        if c.get("nom", "").strip():
            return c["nom"].strip()
        return "nb_lignes" if c["fonction"] == "len" else f"{c['colonne']}_{c['fonction']}"

    def appel(self, table, p):
        exiger(p["calculs"], "Ajoutez au moins un calcul")
        aggs = []
        for c in p["calculs"]:
            base = "pl.len()" if c["fonction"] == "len" else f"pl.col({chaine(c['colonne'])}).{c['fonction']}()"
            aggs.append(f"{base}.alias({chaine(self._nom(c))})")
        if not p["cles"]:
            return f"{table}.select({', '.join(aggs)})"
        cles = liste(p["cles"])
        return f"{table}.group_by({cles}).agg({', '.join(aggs)}).sort({cles})"

    def lire(self, ins, commentaire):
        noms = [a[0] for a in ins.appels]
        if noms == ["group_by", "agg", "sort"]:
            cles, args = ins.appels[0][1][0], ins.appels[1][1]
        elif noms == ["select"] and ins.appels[0][1] and isinstance(ins.appels[0][1][0], ast.Call):
            cles, args = [], ins.appels[0][1]
        else:
            return None
        calculs = []
        for arg in args:
            colonne, racine, appels = _expr(arg)
            f = "len" if racine == "len" else appels[0][0]
            calculs.append({"fonction": f, "colonne": colonne or "", "nom": appels[-1][1][0]})
        return {"cles": cles, "calculs": calculs}

    def resume(self, p):
        return f"par {', '.join(p['cles'])}" if p["cles"] else "toute la table"

    def nom_propose(self, table, p):
        return identifiant("par_" + "_".join(p["cles"][:2])) if p.get("cles") else f"{table}_total"


def paire_probable(gauche: list, droite: list, cle: str = "") -> tuple[str, str]:
    """Les deux colonnes dont les noms se ressemblent le plus, entre deux tables ; `cle` impose celle de gauche."""
    def mots(nom):
        return " ".join(re.split(r"[\W_]+", identifiant(nom)))

    paires = [(SequenceMatcher(None, mots(a), mots(b)).ratio(), a, b) for a, _ in gauche for b, _ in droite if not cle or a == cle]
    if not paires:
        return cle, ""
    note, a, b = max(paires, key=lambda x: x[0])
    return (a, b) if note >= 0.5 else (cle or paires[0][1], paires[0][2])


class Correspondance(Operation):
    """RECHERCHEV réduit à l'essentiel : une référence de chaque côté et une valeur à ramener."""

    id, titre, icone = "correspondance", "Ramener une valeur", "edit-find-symbolic"
    champs = [
        Champ("autre", "Dans la table", "table", section="1. Valeur à ramener"),
        Champ("valeur", "Prendre le champ", "colonne", source="autre"),
        Champ("cle", "La même référence dans ma table", "colonne", section="2. Référence commune aux deux tables"),
        Champ("reference", "Sa référence", "colonne", source="autre"),
        Champ("nom", "Nom du nouveau champ", "texte", section="3. Résultat"),
    ]

    @staticmethod
    def completer(p, gauche, droite):
        """Ajoute ce que les types des deux tables imposent, et refuse ce qui donnerait un résultat faux."""
        exiger(p["autre"], "Choisissez la table de correspondance")
        exiger(p["cle"] and p["reference"], "Choisissez la référence dans les deux tables")
        exiger(p["nom"].strip() not in dict(gauche), f"Votre table a déjà un champ « {p['nom'].strip()} » : choisissez un autre nom")
        a, b = dict(gauche)[p["cle"]], dict(droite)[p["reference"]]
        if a == b:
            return p | {"type": ""}
        # Un décimal lu comme un texte ou un entier perdrait ou inventerait des correspondances : 5.0 n'est pas « 5 ».
        possible = a.isalnum() and a not in ("Null", "Categorical") and not (b.startswith(("Float", "Decimal")) and not a.startswith("Float"))
        exiger(possible, f"Les deux références n'ont pas le même type ({libelle_type(a)} et {libelle_type(b)}) : changez d'abord le type de l'une des deux")
        return p | {"type": a}

    def appel(self, table, p):
        nom, cle = p["nom"].strip(), p["cle"]
        exiger(nom, "Donnez un nom au nouveau champ")
        ref = f"pl.col({chaine(p['reference'])})"
        if p.get("type"):
            ref += f".cast(pl.{p['type']}, strict=False)"
        # Une référence répétée garde sa première valeur : le nombre de lignes de la table ne change jamais.
        choix = f"{p['autre']}.select({ref}.alias({chaine(cle)}), pl.col({chaine(p['valeur'])}).alias({chaine(nom)}))"
        return f'{table}.join({choix}.unique(subset=[{chaine(cle)}], keep="first", maintain_order=True), on={chaine(cle)}, how="left", maintain_order="left")'

    def commentaire(self, p):
        return f"{p['nom'].strip()} = {p['autre']}[{p['valeur']}] pour {crochets(p['cle'])}"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] != ["join"]:
            return None
        _, args, kw = ins.appels[0]
        choix = args[0].func.value  # table.select(référence, valeur)
        (reference, _, ref), (valeur, _, val) = map(_expr, choix.args)
        dtype = ref[0][1][0].attr if ref[0][0] == "cast" else ""
        return {"autre": choix.func.value.id, "reference": reference, "valeur": valeur, "cle": kw["on"], "nom": val[-1][1][0], "type": dtype}

    def resume(self, p):
        return f"{p['nom']} depuis {p['autre']}, selon {p['cle']}"


class Reperer(Operation):
    """RECHERCHEV partiel et multiple : tous les textes d'une autre table, cherchés à l'intérieur de libellés."""

    id, titre, icone = "reperer", "Chercher une liste", "system-search-symbolic"
    PLUSIEURS = [
        ("reunir", "Toutes, réunies"),
        ("lignes", "Une ligne par texte"),
        ("premiere", "Seulement la première"),
    ]
    champs = [
        Champ("dans", "Chercher dans ces champs", "colonnes", [], section="1. Libellés où chercher"),
        Champ("autre", "Dans la table", "table", section="2. Liste des textes à trouver"),
        Champ("cherche", "Tous les textes du champ", "colonne", source="autre"),
        Champ("mots", "Mots entiers : « vin » n'est pas trouvé dans « vinaigre »", "bool", False),
        Champ("exact", "Distinguer les majuscules et les accents", "bool", False),
        Champ("rend", "Pour chaque texte trouvé, ramener", "colonne", source="autre", section="3. Résultat"),
        Champ("plusieurs", "S'il y en a plusieurs", "choix", "reunir", PLUSIEURS),
        Champ("nom", "Nom du nouveau champ", "texte"),
    ]

    @staticmethod
    def completer(p, gauche, droite):
        exiger(p["dans"], "Choisissez au moins un champ où chercher")
        exiger(p["autre"], "Choisissez la table qui contient la liste")
        exiger(p["cherche"] and p["rend"], "Choisissez les champs de la liste")
        exiger(p["nom"].strip() not in dict(gauche), f"Votre table a déjà un champ « {p['nom'].strip()} » : choisissez un autre nom")
        return p

    def appel(self, table, p):
        nom = p["nom"].strip()
        exiger(nom, "Donnez un nom au nouveau champ")
        options = f', plusieurs="{p["plusieurs"]}"' if p.get("plusieurs", "reunir") != "reunir" else ""
        options += "".join(f", {x}=True" for x in ("mots", "exact") if p.get(x))
        return f"{table}.pipe(reperer, {p['autre']}, {liste(p['dans'])}, {chaine(p['cherche'])}, {chaine(p['rend'])}, {chaine(nom)}{options})"

    def commentaire(self, p):
        return f"{p['nom'].strip()} = {p['autre']}[{p['rend']}] pour chaque {crochets(p['cherche'])} trouvé dans {', '.join(map(crochets, p['dans']))}"

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] != ["pipe"]:
            return None
        _, (fonction, autre, dans, cherche, rend, nom), kw = ins.appels[0]
        if fonction.id != "reperer":
            return None
        return {"dans": dans, "autre": autre.id, "cherche": cherche, "rend": rend, "nom": nom, "plusieurs": "reunir", "mots": False, "exact": False} | kw

    def resume(self, p):
        return f"{p['nom']} : {p['cherche']} de {p['autre']}, dans {', '.join(p['dans'])}"


class Joindre(Operation):
    id, titre, icone = "joindre", "Joindre", "insert-link-symbolic"
    MODES = [
        ("left", "Garder toutes mes lignes"),
        ("inner", "Garder les lignes présentes des deux côtés"),
        ("full", "Garder toutes les lignes des deux tables"),
        ("semi", "Seulement filtrer : lignes ayant une correspondance"),
        ("anti", "Seulement filtrer : lignes sans correspondance"),
    ]
    champs = [
        Champ("autre", "Avec la table", "table"),
        Champ("mode", "Résultat", "choix", "left", MODES),
        Champ("cles", "Champs qui correspondent", "lignes", ajout="Ajouter une correspondance", aide="À gauche, le champ de votre table. À droite, celui de l'autre table.", sous=[
            Champ("gauche", "Ma table", "colonne"),
            Champ("droite", "Autre table", "colonne", source="autre", mot="="),
        ]),
        Champ("premiere", "Une seule correspondance par ligne, comme RECHERCHEV", "bool", True),
    ]

    def appel(self, table, p):
        exiger(p["autre"], "Choisissez la table à joindre")
        exiger(p["cles"], "Indiquez les champs qui correspondent")
        gauche, droite = (liste(c[k] for c in p["cles"]) for k in ("gauche", "droite"))
        autre, mode = p["autre"], p["mode"]
        if p.get("premiere") and mode in ("left", "inner", "full"):
            autre += f'.unique(subset={droite}, keep="first", maintain_order=True)'
        fin = ""
        if mode in ("left", "inner", "full"):
            fin = f', suffix="{p.get("suffixe") or "_" + p["autre"]}"'
        if mode == "full":
            fin += ', coalesce=True, maintain_order="left_right"'
        elif mode in ("left", "inner"):
            fin += ', maintain_order="left"'
        return f'{table}.join({autre}, left_on={gauche}, right_on={droite}, how="{mode}"{fin})'

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] != ["join"]:
            return None
        _, args, kw = ins.appels[0]
        n, mode = args[0], kw["how"]
        premiere = isinstance(n, ast.Call)
        if premiere:
            n = n.func.value
        cles = [{"gauche": a, "droite": b} for a, b in zip(kw["left_on"], kw["right_on"], strict=True)]
        p = {"autre": n.id, "mode": mode, "cles": cles, "premiere": premiere}
        # Une table renommée garde le suffixe d'origine : les noms de colonnes ne changent pas.
        return p | {"suffixe": kw["suffix"]} if kw.get("suffix", f"_{n.id}") != f"_{n.id}" else p

    def resume(self, p):
        return f"avec {p['autre']} sur {', '.join(c['gauche'] for c in p['cles'])}"


class Empiler(Operation):
    id, titre, icone = "empiler", "Empiler des tables", "view-continuous-symbolic"
    nouvelle_table = True
    champs = [Champ("tables", "Ajouter à la suite les lignes de", "tables", [], aide="Les champs de même nom se mettent ensemble. Un champ absent d'une table y reste vide.")]

    def appel(self, table, p):
        exiger(p["tables"], "Choisissez au moins une table")
        return f'pl.concat([{", ".join([table, *p["tables"]])}], how="diagonal_relaxed")'

    def lire(self, ins, commentaire):
        if ins.base == "pl" and [a[0] for a in ins.appels] == ["concat"]:
            noms = [e.id for e in ins.appels[0][1][0].elts]
            return {"_table": noms[0], "tables": noms[1:]}

    def resume(self, p):
        return "avec " + ", ".join(p["tables"])

    def nom_propose(self, table, p):
        return f"{table}_ensemble"


class VersLong(Operation):
    id, titre, icone = "vers_long", "Colonnes en lignes", "object-rotate-right-symbolic"
    nouvelle_table = True
    champs = [
        Champ("colonnes", "1. Champs à mettre en lignes", "colonnes", [], aide="Par exemple janvier, février et mars : chaque ligne en donnera trois, une par mois."),
        Champ("fixes", "2. Champs à répéter sur chaque ligne", "colonnes", [], optionnel=True, aide="Par exemple le client. Un champ qui n'est choisi nulle part ne sera pas dans le résultat."),
        Champ("variable", "Nom du champ qui reçoit les anciens titres", "texte", "variable", section="3. Résultat"),
        Champ("valeur", "Nom du champ qui reçoit les valeurs", "texte", "valeur"),
    ]

    def appel(self, table, p):
        exiger(p["colonnes"], "Choisissez les champs à transformer")
        return (
            f"{table}.unpivot(on={liste(p['colonnes'])}, index={liste(p['fixes'])}, "
            f"variable_name={chaine(p['variable'])}, value_name={chaine(p['valeur'])})"
        )

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["unpivot"]:
            kw = ins.appels[0][2]
            return {"colonnes": kw["on"], "fixes": kw["index"], "variable": kw["variable_name"], "valeur": kw["value_name"]}

    def resume(self, p):
        return ", ".join(p["colonnes"])

    def nom_propose(self, table, p):
        return f"{table}_long"


class VersLarge(Operation):
    id, titre, icone = "vers_large", "Tableau croisé", "object-rotate-left-symbolic"
    nouvelle_table = True
    FONCTIONS = [("sum", "Somme"), ("mean", "Moyenne"), ("min", "Minimum"), ("max", "Maximum"), ("len", "Nombre de lignes"), ("first", "Première valeur")]
    champs = [
        Champ("index", "En lignes", "colonnes", []),
        Champ("colonne", "En colonnes", "colonne"),
        Champ("titres", "Valeurs à mettre en colonnes", "valeurs", [], source="colonne"),
        Champ("valeur", "Valeurs à calculer", "colonne"),
        Champ("fonction", "Calcul", "choix", "sum", FONCTIONS),
    ]

    def appel(self, table, p):
        exiger(p["index"], "Choisissez au moins un champ en lignes")
        exiger(p["titres"], "Choisissez les valeurs à mettre en colonnes")
        dates = isinstance(p["titres"][0], date)
        titres = "[" + ", ".join(chaine(str(t)) if dates or isinstance(t, str) else repr(t) for t in p["titres"]) + "]"
        if dates:
            titres = f"pl.Series({titres}).str.to_date()"
        index = liste(p["index"])
        return (
            f"{table}.pivot(on={chaine(p['colonne'])}, on_columns={titres}, index={index}, "
            f"values={chaine(p['valeur'])}, aggregate_function=\"{p['fonction']}\").sort({index})"
        )

    def origine(self, p) -> dict:
        return {str(t).lower() if isinstance(t, bool) else str(t): [(p["colonne"], t)] for t in p["titres"]}

    def lire(self, ins, commentaire):
        if [a[0] for a in ins.appels] == ["pivot", "sort"]:
            kw = dict(ins.appels[0][2])
            if isinstance(kw["on_columns"], ast.AST):
                kw["on_columns"] = [date.fromisoformat(t) for t in ast.literal_eval(kw["on_columns"].func.value.value.args[0])]
            return {"index": kw["index"], "colonne": kw["on"], "titres": kw["on_columns"], "valeur": kw["values"], "fonction": kw["aggregate_function"]}

    def resume(self, p):
        return f"{', '.join(p['index'])} × {p['colonne']}"

    def nom_propose(self, table, p):
        return f"{table}_croise"


def titre_colonne(valeurs) -> str:
    """Titre d'une colonne de tableau croisé, d'après les valeurs qu'elle rassemble."""
    def dire(v):
        if v is None:
            return "(vide)"
        if isinstance(v, bool):
            return "VRAI" if v else "FAUX"
        if isinstance(v, float):
            return (str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)).replace(".", ",")
        if isinstance(v, datetime):
            return v.strftime("%d/%m/%Y %H:%M:%S").removesuffix(":00")
        return v.strftime("%d/%m/%Y") if isinstance(v, date) else str(v) or "(texte vide)"

    return " - ".join(map(dire, valeurs))


class TableauCroise(Operation):
    """Les quatre zones d'Excel : filtres, colonnes, lignes et valeurs, chacune avec autant de champs que voulu."""

    id, titre, icone = "croise", "Tableau croisé", "object-rotate-left-symbolic"
    nouvelle_table = True
    FONCTIONS = [
        ("sum", "Somme"), ("count", "Nombre"), ("mean", "Moyenne"), ("max", "Maximum"), ("min", "Minimum"), ("median", "Médiane"),
        ("n_unique", "Valeurs différentes"), ("len", "Lignes"), ("first", "Première valeur"), ("std", "Écart-type"),
    ]
    TOTAL = "Total général"
    MARQUE = "tableau croisé"  # en commentaire : sans colonnes, le code est celui d'un regroupement

    @classmethod
    def nom_valeur(cls, v) -> str:
        return (v.get("nom") or "").strip() or f"{dict(cls.FONCTIONS)[v['fonction']]} de {v['colonne']}"

    def appel(self, table, p):
        # Sans champ, le tableau est vide ; avec des lignes seules, il liste leurs valeurs.
        noms = [self.nom_valeur(v) for v in p["valeurs"]]
        exiger(not p["colonnes"] or not noms or p["titres"], "Aucune valeur à mettre en colonnes")
        cellules = []
        for alias, v, valeurs in self._resultats(p):
            base = f"pl.col({chaine(v['colonne'])})"
            if valeurs is not None:
                base += f".filter({', '.join(map(self._egal, p['colonnes'], valeurs))})"
            cellules.append((alias, f"{base}.{v['fonction']}().alias({chaine(alias)})"))
        titres = [*p["index"], *(a for a, _ in cellules)]
        double = next((t for i, t in enumerate(titres) if t in titres[:i]), None)
        exiger(double is None, f"Deux colonnes s'appelleraient « {double} » : renommez une valeur")
        debut = f"{table}.filter({traduire(p['filtre'])})" if p.get("filtre") else table
        aggs = ", ".join(c for _, c in cellules)
        if not p["index"]:
            return f"{debut}.select({aggs})"
        cles = liste(p["index"])
        return f"{debut}.group_by({cles}).agg({aggs}).sort({cles})"

    def _resultats(self, p):
        """(titre, valeur calculée, valeurs mises en colonnes ou None) pour chaque colonne de résultat."""
        groupes = [(t, titre_colonne(t)) for t in p["titres"]] if p["colonnes"] else [(None, "")]
        if p["colonnes"] and p.get("total"):
            groupes.append((None, self.TOTAL))
        for valeurs, titre in groupes:
            for v in p["valeurs"]:
                yield " - ".join([*([titre] if titre else []), *([self.nom_valeur(v)] if not titre or len(p["valeurs"]) > 1 else [])]), v, valeurs

    def origine(self, p) -> dict:
        """Titre d'une colonne de résultat -> [(colonne de départ, valeur)]."""
        return {alias: list(zip(p["colonnes"], valeurs, strict=True)) for alias, _, valeurs in self._resultats(p) if valeurs is not None}

    @staticmethod
    def _egal(colonne, v):
        c = f"pl.col({chaine(colonne)})"
        if v is None:
            return f"{c}.is_null()"
        if isinstance(v, datetime):
            return f"{c} == pl.datetime({', '.join(map(str, (v.year, v.month, v.day, v.hour, v.minute, v.second, v.microsecond)))})"
        return f"{c} == {f'pl.date({v.year}, {v.month}, {v.day})' if isinstance(v, date) else chaine(v) if isinstance(v, str) else repr(v)}"

    def commentaire(self, p):
        return self.MARQUE + (f" ; filtre : {_formule_en_ligne(p['filtre'])}" if p.get("filtre") else "")

    @staticmethod
    def _lire_egal(n):
        """`pl.col("a") == valeur` ou `pl.col("a").is_null()` -> (colonne, valeur)."""
        if isinstance(n, ast.Call):
            return n.func.value.args[0].value, None
        v = n.comparators[0]
        if isinstance(v, ast.Call):
            return n.left.args[0].value, {"date": date, "datetime": datetime}[v.func.attr](*(a.value for a in v.args))
        return n.left.args[0].value, ast.literal_eval(v)

    def lire(self, ins, commentaire):
        appels = list(ins.appels)
        filtre, commentaire = "", commentaire.removeprefix(self.MARQUE).lstrip(" ;")
        if appels[0][0] == "filter":
            if not commentaire.startswith("filtre : "):
                return None
            appels, filtre = appels[1:], commentaire[len("filtre : "):]
        if [a[0] for a in appels] == ["group_by", "agg", "sort"]:
            index, args = appels[0][1][0], appels[1][1]
        elif [a[0] for a in appels] == ["select"]:
            index, args = [], appels[0][1]
        else:
            return None
        colonnes, titres, valeurs, total = [], [], [], False
        for arg in args:
            nom, _, suite = _expr(arg)
            alias, preds = suite[-1][1][0], suite[0][1] if suite[0][0] == "filter" else None
            fonction = suite[1 if preds else 0][0]
            if preds:
                egaux = [self._lire_egal(x) for x in preds]
                colonnes = [c for c, _ in egaux]
                t = [v for _, v in egaux]
                if t not in titres:
                    titres.append(t)
                if len(titres) > 1:
                    continue
                prefixe = titre_colonne(t)
                alias = alias.removeprefix(prefixe).removeprefix(" - ")
            elif colonnes:
                total = True
                continue
            valeurs.append({"colonne": nom, "fonction": fonction, "nom": alias})
        return {"filtre": filtre, "index": index, "colonnes": colonnes, "titres": titres, "valeurs": valeurs, "total": total}

    def resume(self, p):
        zones = " × ".join(filter(None, (", ".join(p["index"]), ", ".join(p["colonnes"]))))
        return " : ".join(filter(None, (zones, ", ".join(map(self.nom_valeur, p["valeurs"]))))) or "vide"

    def nom_propose(self, table, p):
        return f"{table}_croise"


OPERATIONS: dict[str, Operation] = {
    o.id: o
    for o in (
        Filtrer(), Colonne(), Trier(), Garder(), Supprimer(), Renommer(), Convertir(), Dedoublonner(),
        RetirerVides(), Limiter(), Regrouper(), Correspondance(), Reperer(), Joindre(), Empiler(), VersLong(), VersLarge(), TableauCroise(),
    )
}


def _ecrit(op, table, p, cible) -> str:
    return ast.dump(ast.parse(op.ecrire(table, p, cible)).body[0])


def reconnaitre(noeud: ast.stmt, commentaire: str = ""):
    """(opération, table lue, table écrite, paramètres), ou None."""
    ins = decomposer(noeud)
    if ins is None or not ins.appels:
        return None
    attendu = ast.dump(noeud)
    croise = OPERATIONS["croise"]
    for op in (croise, *OPERATIONS.values()) if commentaire.startswith(croise.MARQUE) else OPERATIONS.values():
        # `lire` suppose la forme du code ; tout écart signifie « pas celle-ci ».
        try:
            p = op.lire(ins, commentaire)
            if p is None:
                continue
            table = p.pop("_table", ins.base)
            if table == "pl":
                continue
            if _ecrit(op, table, p, ins.cible) == attendu:
                return op, table, ins.cible, p
            if "formule" in p and (f := distinguer_casse(p["formule"])) != p["formule"]:
                p = p | {"formule": f}  # script d'une version qui distinguait toujours les majuscules
                if _ecrit(op, table, p, ins.cible) == attendu:
                    return op, table, ins.cible, p
        except (AttributeError, KeyError, IndexError, TypeError, ValueError, SyntaxError):
            continue
    return None


def formule_remplir(colonne: str, methode: str, valeur: str) -> str:
    """Remplir les vides revient à recalculer la colonne avec SI.VIDE."""
    c = crochets(colonne)
    return {
        "valeur": f"SI.VIDE({c}; {valeur or '0'})",
        "moyenne": f"SI.VIDE({c}; MOYENNE({c}))",
        "mediane": f"SI.VIDE({c}; MEDIANE({c}))",
    }[methode]
