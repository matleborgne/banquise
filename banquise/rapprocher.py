"""Devine quelles colonnes de fichiers différents disent la même chose.

Chaque titre rencontré est comparé aux autres par son nom (accents, abréviations, mots anglais, fautes de frappe)
et par son contenu (dates, nombres, valeurs communes). Deux titres présents dans un même fichier ne sont jamais réunis.
Ce module ne lit aucun fichier : il reçoit ce que `assemblage` a relevé, et la fenêtre s'en sert pour appliquer les choix de l'utilisateur.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache

from .importer import role

SUR, ACCEPTE, ELIMINATION = 0.85, 0.5, 0.36
TOUTES, COMPARES = 150, 40  # au-delà de TOUTES, seuls les titres qui ont quelque chose en commun sont comparés
IGNORE = "-"  # champ d'un titre que l'on écarte

# Mots équivalents, sans accents : le premier sert de référence.
_EQUIVALENTS = """
montant mt mnt mtt montants amount amt valeur val value
quantite qte qt qtes quantites qty quantity nb nbre nombre count
date dt dte dat jour day
numero num no n nr nº number nbr
code cod cd
identifiant id ident identifier matricule
reference ref refs references
libelle lib libel designation desig description descr desc intitule label wording
client cli clt clients customer cust acheteur
fournisseur fourn frs four supplier vendor
facture fact fac fct facturation invoice inv
commande cde cmd cdes commandes order
livraison livr liv delivery
echeance ech due
produit prod article art item product sku
prix px price tarif pu
unitaire unit unite
telephone tel tele phone mobile portable
adresse adr addr address
ville city commune localite
pays country
postal cp zip
region reg
departement dept dep dpt
nom name
prenom firstname
societe ste entreprise company raison
naissance naiss birth
courriel mail email mel
taux tx rate pourcentage pct
total ttl tot
debut start
fin end
statut status etat
categorie cat category famille fam
commentaire com comment observation obs remarque note
paiement paie pmt payment reglement regl
compte cpte cpt account
tva vat taxe tax
ht net hors
ttc gross brut
vendeur commercial salesman seller representant
magasin mag store boutique agence agency
""".strip()
CANON = {m: ligne.split()[0] for ligne in _EQUIVALENTS.splitlines() for m in ligne.split()}
VIDES = set("de du des d la le les l et en au aux a of the sur par pour eur euro euros usd".split())
# Deux mots d'un même groupe ne désignent jamais la même colonne.
OPPOSES = [
    {"ht", "ttc", "tva"}, {"debit", "credit", "solde"}, {"debut", "fin"}, {"nom", "prenom"}, {"nom", "code", "numero", "identifiant", "libelle"},
    {"facture", "commande", "livraison", "echeance", "naissance", "paiement"}, {"client", "fournisseur", "produit", "vendeur", "magasin"},
    {"ville", "pays", "region", "departement", "postal", "adresse"}, {"min", "max", "moyenne"}, {"achat", "vente"}, {"prix", "quantite", "taux"},
]
IDENT = {"code", "numero", "identifiant", "reference"}


def plat(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.casefold()) if not unicodedata.combining(c))


def nettoyer_titre(texte) -> str:
    """Un titre sur une seule ligne, sans espaces, deux-points ni astérisque en trop."""
    return re.sub(r"\s+", " ", str(texte or "").replace("\ufeff", "")).strip(" :*\t").strip()


@lru_cache(maxsize=20_000)
def termes(titre: str) -> frozenset:
    """« Dt_Facture » et « Date de la facture » -> {date, facture}."""
    t = unicodedata.normalize("NFD", titre)
    t = "".join(c for c in t if not unicodedata.combining(c)).replace("N°", "Numero ").replace("n°", "numero ").replace("Nº", "Numero ")
    t = re.sub(r"(?<![A-Za-z])(?:[A-Za-z]\.){2,}[A-Za-z]?", lambda m: m[0].replace(".", "") + " ", t)  # « H.T. »
    mots = [m.lower() for m in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", t)]
    sortie = []
    for m in mots:
        if m in VIDES:
            continue
        if m in CANON or len(m) < 5:
            sortie.append(CANON.get(m, m))
            continue
        # Deux mots collés : « montantht », « codeclient ».
        for i in range(len(m) - 2, 2, -1):
            if m[:i] in CANON and (m[i:] in CANON or len(m) - i >= 4 and m[i:].rstrip("s") in CANON) and len(m[:i]) >= 4:
                sortie += [CANON[m[:i]], CANON.get(m[i:]) or CANON[m[i:].rstrip("s")]]
                break
        else:
            s = m.rstrip("s") if len(m) > 4 else m
            sortie.append(CANON.get(s, s))
    if "numero" in sortie and len(set(sortie)) > 2 and "identifiant" in sortie:
        sortie.remove("numero")
    if "postal" in sortie:  # « CP », « Code postal »
        sortie = [m for m in sortie if m != "code"]
    return frozenset(sortie)


def _proches(a: str, b: str) -> bool:
    if min(len(a), len(b)) < 4:
        return False
    # Une abréviation par le début (« quant », « quantite ») ou une faute de frappe.
    return a.startswith(b) or b.startswith(a) or SequenceMatcher(None, a, b).ratio() >= 0.82


# Ce que le contenu dit déjà : « Échéance » et « Date échéance », « Client » et « Nom du client », « HT » et « Montant HT ».
SOUS_ENTENDUS = {"date": {"date"}, "mots": {"nom", "libelle"}, "chiffres": {"montant", "total"}}


def note_nom(a: str, b: str, famille: str = "") -> float:
    """`famille` : genre du contenu, s'il est le même des deux côtés."""
    if plat(a) == plat(b):
        return 1.0
    x, y = termes(a), termes(b)
    if x != y and (muets := SOUS_ENTENDUS.get(famille)):
        x, y = x - muets or x, y - muets or y
    if not x or not y:
        return 0.0
    if x == y or "".join(sorted(x)) == "".join(sorted(y)):
        return 0.97
    seuls_x, seuls_y = set(x - y), set(y - x)
    communs = float(len(x & y))
    for m in sorted(seuls_x):
        proche = next((n for n in sorted(seuls_y) if _proches(m, n)), None)
        if proche:
            seuls_x.discard(m)
            seuls_y.discard(proche)
            communs += 0.92
    if not seuls_x and not seuls_y:
        return 0.93
    # Un numéro, un code et une référence se remplacent souvent : « N° client », « Code client ».
    if len(seuls_x) == 1 and len(seuls_y) == 1 and seuls_x | seuls_y <= IDENT:
        return 0.8 if communs else 0.6
    note = communs / (communs + len(seuls_x) + len(seuls_y))
    for groupe in OPPOSES:
        if x & groupe and y & groupe and not (x & groupe) & (y & groupe):
            return note * 0.15
    if seuls_x and seuls_y:
        note *= 0.5  # chacun précise autre chose : « date pièce », « date saisie »
    return note


def _cos(a: dict, b: dict) -> float:
    n = math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))
    return sum(v * b.get(k, 0) for k, v in a.items()) / n if n else 0.0


def note_contenu(a: dict, b: dict) -> tuple[float, list[str]]:
    """Ressemblance des contenus, et valeurs communes. Une colonne vide ne dit rien."""
    fa, fb = a["famille"], b["famille"]
    if "vide" in (fa, fb):
        return 0.5, []
    if fa == "date" or fb == "date":
        return (0.9 if fa == fb else 0.0), []
    if {fa, fb} == {"mots", "chiffres"}:
        return 0.0, []
    if a.get("mediane") is not None and b.get("mediane") is not None:
        ecart = abs(math.log10(a["mediane"] + 0.01) - math.log10(b["mediane"] + 0.01))
        return 0.45 + 0.3 * math.exp(-ecart) + 0.25 * (1 - abs(a["entiers"] - b["entiers"])), []
    va, vb = a["valeurs"], b["valeurs"]
    communes = [v for v in va if v in set(vb)]
    partage = len(communes) / min(len(va), len(vb)) if va and vb else 0.0
    if len(va) < 3 or len(vb) < 3:
        partage *= 0.5
    return 0.3 + 0.7 * max(partage, 0.6 * _cos(a["formes"], b["formes"])), communes if partage >= 0.4 else []


def comparer(a: dict, b: dict) -> tuple[float, str]:
    """Note de 0 à 1, et ce qui la justifie."""
    nom = note_nom(a["titre"], b["titre"], a["famille"] if a["famille"] == b["famille"] else "")
    contenu, communes = note_contenu(a, b)
    if nom == 1:
        if contenu == 0:
            return 0.4, "même titre, mais contenu d'un autre genre"
        return 0.7 + 0.3 * max(contenu, 0.5), "même titre"
    if nom >= 0.92:
        return (0.64 + 0.36 * max(contenu, 0.6) if contenu else 0.3), "même titre, écrit autrement"
    note = 0.6 * nom + 0.4 * contenu
    if communes and contenu >= 0.65:
        # Les mêmes valeurs des deux côtés parlent plus que le titre, sauf si les titres s'opposent.
        note = max(note, 0.5 + 0.25 * contenu)
        return note, "mêmes valeurs : " + ", ".join(communes[:3])
    return note, "titres voisins" if nom >= 0.3 else "contenu du même genre"


# --- Regrouper les titres en champs ------------------------------------------


def _candidats(ordre: list[str], titres: dict[str, dict], total: int):
    """Paires de titres à comparer, le plus fréquent d'abord. Toutes s'il y en a peu ; sinon, celles qui partagent un mot, son début, sa fin ou une valeur."""
    if len(ordre) <= TOUTES:
        yield from ((a, b) for i, a in enumerate(ordre) for b in ordre[i + 1:])
        return
    index = defaultdict(list)
    for k, cle in enumerate(ordre):
        t = titres[cle]
        marques = {x for m in termes(t["titre"]) for x in (m, m[:4], "-" + m[-4:])} | {"=" + v for v in t["valeurs"] if len(v) > 2}
        marques.add("".join(sorted(termes(t["titre"]))))
        for m in marques:
            index[m].append(k)
    paires = {(a, b) for rangs in index.values() for i, a in enumerate(rangs[:COMPARES]) for b in rangs[i + 1:]}
    # Un champ présent presque partout est comparé à tous : il peut manquer ailleurs.
    frequents = [k for k, c in enumerate(ordre[:COMPARES]) if titres[c]["fichiers"] >= 0.5 * total]
    paires |= {(a, b) for a in frequents for b in range(a + 1, len(ordre))}
    yield from ((ordre[a], ordre[b]) for a, b in sorted(paires))


def rapprocher(titres: dict[str, dict], ensembles: list[tuple[frozenset, int]], modele: dict | None = None) -> dict:
    """Propose les champs de la table.

    `titres` : clé -> {titre, famille, type, fichiers, rang, valeurs, formes, mediane, entiers, sans_titre}.
    `ensembles` : titres présents ensemble, et nombre de fichiers ainsi faits.
    Rend {"champs": [{id, nom, type, garder}], "titres": {clé: {champ, confiance, raison}}}.
    """
    total = sum(n for _, n in ensembles)
    titres = dict(titres)
    groupes: dict[int, set] = {}
    place: dict[str, int] = {}
    figes: dict[int, dict] = {}  # champs venus d'un modèle : ils ne se mélangent pas
    ignores = set((modele or {}).get("ignores", []))
    for c in (modele or {}).get("champs", []):
        g = len(groupes)
        groupes[g], figes[g] = set(), c
        for cle in c["titres"]:
            if cle not in titres:  # un titre connu, absent cette fois, aide encore à reconnaître les nouveaux
                titres[cle] = {"titre": cle.split("\x1f")[0], "famille": "vide", "type": "", "fichiers": 0, "rang": 1, "valeurs": [], "formes": {}}
            groupes[g].add(cle)
            place[cle] = g
    for cle in titres:
        if cle not in place and cle not in ignores:
            place[cle] = len(groupes)
            groupes[place[cle]] = {cle}

    ensemble_de: dict[str, set] = defaultdict(set)
    for i, (e, _) in enumerate(ensembles):
        for cle in e:
            ensemble_de[cle].add(i)
    presents = {g: set().union(*(ensemble_de[c] for c in m)) if m else set() for g, m in groupes.items()}

    ordre = sorted(place, key=lambda c: (-titres[c]["fichiers"], c))
    paires = []
    for a, b in _candidats(ordre, titres, total):
        if place[a] == place[b] or ensemble_de[a] & ensemble_de[b]:
            continue
        note, raison = comparer(titres[a], titres[b])
        if note >= ELIMINATION:
            paires.append((note, a, b, raison))
    paires.sort(key=lambda p: (-p[0], p[1], p[2]))
    notes = {(a, b): n for n, a, b, _ in paires}
    liens: dict[str, list] = defaultdict(list)

    def reunir(a, b, note, raison):
        g, h = place[a], place[b]
        if g == h or presents[g] & presents[h] or (g in figes and h in figes):
            return
        if h in figes or (g not in figes and max(titres[c]["fichiers"] for c in groupes[h]) > max(titres[c]["fichiers"] for c in groupes[g])):
            g, h = h, g
        for c in groupes[h]:
            place[c] = g
        groupes[g] |= groupes.pop(h)
        presents[g] |= presents.pop(h)
        liens[a].append((b, note, raison))
        liens[b].append((a, note, raison))

    def moyenne(g, h):
        """Deux groupes ne se réunissent pas sur la foi d'un seul titre si leurs autres titres s'opposent."""
        n = [notes.get((a, b), notes.get((b, a), 0.0)) for a in groupes[g] for b in groupes[h]]
        return sum(n) / len(n) if n else 0.0

    for note, a, b, raison in paires:
        if note < ACCEPTE:
            break
        if place[a] != place[b] and moyenne(place[a], place[b]) >= 0.4:
            reunir(a, b, note, raison)
    # Par élimination : un champ présent presque partout manque dans ces fichiers, et un seul titre y ressemble.
    restes = [p for p in paires if p[0] < ACCEPTE and place[p[1]] != place[p[2]]]
    candidats: dict[int, set] = defaultdict(set)
    poids = {g: sum(ensembles[i][1] for i in p) for g, p in presents.items()}
    for _, a, b, _ in restes:
        g, h = place[a], place[b]
        if g in presents and h in presents and not presents[g] & presents[h]:
            candidats[g].add(h)
            candidats[h].add(g)
    for note, a, b, _ in restes:
        g, h = place[a], place[b]
        if g == h or g not in presents or h not in presents:
            continue
        grand, petit = (g, h) if poids[g] >= poids[h] else (h, g)
        if poids[grand] >= 0.5 * total and poids[petit] < 0.5 * total and candidats[petit] == {grand} and titres[a]["famille"] not in ("vide", "libre") and titres[a]["famille"] == titres[b]["famille"]:
            reunir(a, b, note, "par élimination : le seul contenu de ce genre sans correspondance")

    champs, sortie = [], {c: {"champ": IGNORE, "confiance": "choisi", "raison": "écarté dans le modèle"} for c in ignores if c in titres}
    rang = {g: sum(titres[c]["rang"] * titres[c]["fichiers"] for c in m) / max(1, sum(titres[c]["fichiers"] for c in m)) for g, m in groupes.items()}
    tries = sorted(groupes, key=lambda g: (0, list(figes).index(g)) if g in figes else (1, rang[g]))
    pris: set[str] = set()
    for k, g in enumerate(tries):
        membres = sorted(groupes[g], key=lambda c: (-titres[c]["fichiers"], c))
        tous = [titres[c] for c in membres]
        fixe = figes.get(g)
        nom = fixe["nom"] if fixe else nom_unique(_plus_lisible(tous), pris)
        pris.add(nom.casefold())
        vide = all(t["famille"] == "vide" for t in tous)
        garder = fixe["garder"] if fixe else not (vide and all(t.get("sans_titre") for t in tous))
        champs.append({"id": f"c{k}", "nom": nom, "type": fixe["type"] if fixe else type_commun(tous), "garder": garder})
        connus = set(fixe["titres"]) if fixe else {membres[0]} if membres else set()
        # La confiance suit le chemin le plus sûr depuis le titre principal.
        surete = {c: (1.0, "choisi dans le modèle" if fixe else "titre le plus fréquent") for c in connus}
        file = list(connus)
        while file:
            c = file.pop()
            for d, note, raison in liens[c]:
                n = min(surete[c][0], note)
                if d not in surete or n > surete[d][0]:
                    surete[d] = (n, raison)
                    file.append(d)
        for c in membres:
            n, raison = surete.get(c, (0.5, "à confirmer"))
            sortie[c] = {"champ": f"c{k}", "confiance": "sur" if n >= SUR else "douteux", "raison": raison}
    for c, t in titres.items():
        if t.get("sans_titre") and t["famille"] != "vide" and c in sortie and c not in place_modele(modele):
            sortie[c]["confiance"] = "douteux"
            sortie[c]["raison"] = "colonne sans titre" if len([1 for x in sortie.values() if x["champ"] == sortie[c]["champ"]]) == 1 else "sans titre, " + sortie[c]["raison"]
    return {"champs": champs, "titres": {c: v for c, v in sortie.items() if titres[c]["fichiers"]}}


def _plus_lisible(titres: list[dict]) -> str:
    """Le titre le plus fréquent, sauf si un autre, assez courant, se lit mieux que « MT_HT »."""
    def poids(t):
        nom = t["titre"]
        return t["fichiers"] * (1 if re.match(r"[^\W\d_]", nom) and nom[0].isupper() and nom != nom.upper() and not re.search(r"[_.]|[a-z][A-Z]", nom) else 0.2)

    nommes = [t for t in titres if not t.get("sans_titre")]
    return max(nommes, key=poids)["titre"] if nommes else "sans_titre"


def place_modele(modele) -> set:
    return {t for c in (modele or {}).get("champs", []) for t in c["titres"]}


def nom_unique(nom: str, pris: set[str]) -> str:
    """`pris` contient des noms en minuscules."""
    n, k = nom, 2
    while n.casefold() in pris:
        n, k = f"{nom} ({k})", k + 1
    return n


def type_commun(titres: list[dict]) -> str:
    """Type du champ : celui de la plupart des fichiers. Un identifiant reste en texte."""
    votes: Counter = Counter()
    for t in titres:
        if t["famille"] != "vide":
            votes[t["type"]] += t["fichiers"]
    total = votes.total()
    if not total:
        return "String"
    if votes["Date"] + votes["Datetime"] >= 0.7 * total:
        return "Datetime" if votes["Datetime"] else "Date"
    if votes["Int64"] + votes["Float64"] >= 0.7 * total:
        roles = {role(t["titre"]) or ("identifiant" if termes(t["titre"]) & IDENT else "") for t in titres}
        if "identifiant" in roles and not votes["Float64"] or not votes["Float64"] and "mesure" not in roles:
            return "String"
        return "Float64" if votes["Float64"] else "Int64"
    return "String"


# --- Ce que l'utilisateur change ---------------------------------------------


class Plan:
    """Champs de la table et titres qui les alimentent. C'est aussi ce que reçoit le moteur, par `donnees`."""

    def __init__(self, analyse: dict):
        self.infos: dict[str, dict] = analyse["titres"]
        self.ensembles = [(frozenset(e), n) for e, n in analyse["ensembles"]]
        self.fichiers = sum(n for _, n in self.ensembles)
        self.places: dict[str, list[int]] = defaultdict(list)  # titre -> rangs des ensembles où il est
        for i, (e, _) in enumerate(self.ensembles):
            for t in e:
                self.places[t].append(i)
        self.champs: list[dict] = []
        self.titres: dict[str, dict] = {}
        self.exceptions: dict[str, dict] = {}  # présentation -> {titre: champ}
        self.sens: dict[str, str] = {}  # présentation -> « jma » ou « mja », quand l'utilisateur tranche
        self.exclus: set[str] = set()  # présentations que l'on n'assemble pas
        self.options = {"fichier": True, "ligne": False}  # colonnes ajoutées à la table
        self.proposer()

    def proposer(self, modele: dict | None = None):
        r = rapprocher(self.infos, self.ensembles, modele)
        self.champs, self.titres, self.exceptions, self.exclus, self.sens = r["champs"], r["titres"], {}, set(), {}
        self.suivant = len(self.champs)

    def champ(self, ident: str) -> dict | None:
        return next((c for c in self.champs if c["id"] == ident), None)

    def par_champ(self) -> dict[str, list[str]]:
        """Titres de chaque champ, les plus fréquents d'abord."""
        sortie = defaultdict(list)
        for t in sorted(self.titres, key=lambda t: (-self.infos[t]["fichiers"], t)):
            sortie[self.titres[t]["champ"]].append(t)
        return sortie

    def titres_de(self, ident: str) -> list[str]:
        return sorted((t for t, v in self.titres.items() if v["champ"] == ident), key=lambda t: (-self.infos[t]["fichiers"], t))

    def couverture(self, ident: str, titres=None) -> int:
        """Nombre de fichiers où le champ est présent."""
        return sum(self.ensembles[i][1] for i in {i for t in titres or self.titres_de(ident) for i in self.places[t]})

    def doubles(self, ident: str, titres=None) -> list[tuple[str, str, int]]:
        """Titres d'un même champ présents ensemble dans des fichiers."""
        par_ensemble, vus = defaultdict(list), Counter()
        for t in sorted(titres or self.titres_de(ident)):
            for i in self.places[t]:
                par_ensemble[i].append(t)
        for i, communs in par_ensemble.items():
            for k, a in enumerate(communs):
                for b in communs[k + 1:]:
                    vus[a, b] += self.ensembles[i][1]
        return [(a, b, n) for (a, b), n in vus.most_common()]

    def a_verifier(self) -> list[str]:
        """Titres douteux des champs gardés, les plus fréquents d'abord."""
        gardes = {c["id"] for c in self.champs if c["garder"]}
        return sorted((t for t, v in self.titres.items() if v["confiance"] == "douteux" and v["champ"] in gardes), key=lambda t: (-self.infos[t]["fichiers"], t))

    def valider(self, titres):
        for t in titres:
            self.titres[t]["confiance"] = "choisi"

    def deplacer(self, titre: str, ident: str | None) -> str:
        """Met un titre dans un autre champ, l'écarte (IGNORE), ou lui crée le sien (None)."""
        avant = self.titres[titre]["champ"]
        if ident is None:
            i = self.infos[titre]
            ident = f"c{self.suivant}"
            self.suivant += 1
            nom = nom_unique("sans_titre" if i.get("sans_titre") else i["titre"], {c["nom"].casefold() for c in self.champs})
            suite = next((k for k, c in enumerate(self.champs) if c["id"] == avant), len(self.champs) - 1)
            self.champs.insert(suite + 1, {"id": ident, "nom": nom, "type": type_commun([i]), "garder": True})
        self.titres[titre].update(champ=ident, confiance="choisi", raison="choisi par vous")
        if avant != ident and not self.titres_de(avant):
            self.champs = [c for c in self.champs if c["id"] != avant]
        return ident

    def fusionner(self, source: str, cible: str):
        for t in self.titres_de(source):
            self.deplacer(t, cible)

    def nommer(self, ident: str, nom: str) -> str | None:
        """Renomme un champ. Rend l'erreur, s'il y en a une."""
        nom = nom.strip()
        if not nom:
            return "Donnez un nom à cette colonne"
        if any(c["id"] != ident and c["nom"].casefold() == nom.casefold() for c in self.champs):
            return "Une autre colonne porte déjà ce nom. Pour les réunir, utilisez « Réunir avec »."
        self.champ(ident)["nom"] = nom
        return None

    def monter(self, ident: str, de: int):
        i = next(k for k, c in enumerate(self.champs) if c["id"] == ident)
        j = min(max(i + de, 0), len(self.champs) - 1)
        self.champs.insert(j, self.champs.pop(i))

    def alertes(self, ident: str, titres=None) -> list[str]:
        """Ce qui mérite un coup d'œil dans un champ."""
        sortie = []
        for a, b, n in self.doubles(ident, titres)[:3]:
            sortie.append(f"« {self.infos[a]['titre']} » et « {self.infos[b]['titre']} » sont ensemble dans {n} fichier{'s' if n > 1 else ''} : seule la première valeur remplie est gardée.")
        champ = self.champ(ident)
        if champ["type"] in ("Int64", "Float64"):
            tailles = [(t, self.infos[t]) for t in titres or self.titres_de(ident) if self.infos[t].get("mediane")]
            if len(tailles) > 1:
                _, grand = tailles[0]
                for _, i in tailles[1:]:
                    rapport = i["mediane"] / grand["mediane"]
                    if rapport >= 50 or rapport <= 0.02:
                        sortie.append(f"« {i['titre']} » a des valeurs environ {round(max(rapport, 1 / rapport)):d} fois plus {'grandes' if rapport > 1 else 'petites'} que « {grand['titre']} » : vérifiez l'unité.")
        return sortie

    def donnees(self) -> dict:
        return {
            "champs": self.champs, "titres": {t: v["champ"] for t, v in self.titres.items()}, "exceptions": self.exceptions, "sens": self.sens,
            "ordres": {t: self.infos[t]["ordre"] for t in self.titres if self.infos[t].get("ordre")},
        }

    # -- modèle réutilisable --

    def modele(self) -> dict:
        return {
            "banquise": "assemblage", "version": 1,
            "champs": [{"nom": c["nom"], "type": c["type"], "garder": c["garder"], "titres": self.titres_de(c["id"])} for c in self.champs],
            "exclus": sorted(self.exclus), "options": self.options, "sens": self.sens,
            "ignores": [t for t, v in self.titres.items() if v["champ"] == IGNORE],
            "douteux": {t: self.titres[t]["raison"] for t in self.a_verifier()},
            "exceptions": {p: {t: self.champ(c)["nom"] if c != IGNORE else IGNORE for t, c in e.items() if c == IGNORE or self.champ(c)} for p, e in self.exceptions.items()},
        }

    def reprendre(self, modele: dict):
        """Applique les choix d'un assemblage précédent, et devine le reste."""
        verifier_modele(modele)
        self.proposer(modele)
        for t, raison in dict(modele.get("douteux", {})).items():
            if t in self.titres:
                self.titres[t].update(confiance="douteux", raison=raison)
        self.exclus = set(modele.get("exclus", []))
        self.sens = {k: v for k, v in modele.get("sens", {}).items() if v in ("jma", "mja")}
        self.options |= {k: bool(v) for k, v in modele.get("options", {}).items() if k in self.options}
        noms = {c["nom"]: c["id"] for c in self.champs} | {IGNORE: IGNORE}
        self.exceptions = {p: {t: noms[n] for t, n in e.items() if n in noms} for p, e in modele.get("exceptions", {}).items()}


def verifier_modele(m):
    try:
        if m["banquise"] != "assemblage" or m["version"] != 1:
            raise ValueError
        for c in m["champs"]:
            if not (isinstance(c["nom"], str) and c["type"] in ("String", "Int64", "Float64", "Date", "Datetime") and isinstance(c["garder"], bool) and all(isinstance(t, str) for t in c["titres"])):
                raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError("Ce fichier n'est pas un modèle d'assemblage de Banquise") from None
