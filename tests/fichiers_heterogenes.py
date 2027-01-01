"""Écrit les mêmes ventes fictives dans des fichiers présentés de façons différentes, et garde la table exacte à retrouver.

python tests/fichiers_heterogenes.py DOSSIER NOMBRE [GRAINE]
"""

import csv
import datetime
import io
import os
import random
import sys

CHAMPS = ["date", "numero", "client", "code_client", "region", "quantite", "ht", "ttc", "echeance"]
CLIENTS = ["Martin SARL", "Dupont & Fils", "Café du Port", "Lefèvre SA", "Garage Morel", "Boulangerie Petit", "Atelier Noël", "Hôtel Bellevue", "Pharmacie Durand", "Imprimerie Roux"]
REGIONS = ["Bretagne", "Normandie", "Occitanie", "Île-de-France", "Grand Est"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
SOCIETE = "Société Exemple"


def fr(x, milliers=""):
    return f"{x:,.2f}".replace(",", "§").replace(".", ",").replace("§", milliers)


def lignes(alea, n):
    sortie = []
    for _ in range(n):
        d = datetime.date(2023, 1, 1) + datetime.timedelta(days=alea.randrange(730))
        k = alea.randrange(len(CLIENTS))
        ht = round(alea.uniform(5, 9000) * (-1 if alea.random() < 0.05 else 1), 2)
        sortie.append({
            "date": d, "numero": f"F{d.year}-{alea.randrange(10**5):05}", "client": CLIENTS[k], "code_client": f"{k * 37 + 5:05}", "region": alea.choice(REGIONS),
            "quantite": alea.randrange(1, 400), "ht": ht, "ttc": round(ht * 1.2, 2), "echeance": d + datetime.timedelta(days=30),
        })
    return sortie


def texte(tableau, separateur):
    s = io.StringIO()
    csv.writer(s, delimiter=separateur, lineterminator="\n").writerows(tableau)
    return s.getvalue()


def jma(d, s="/"):
    return d.strftime(f"%d{s}%m{s}%Y")


# Chaque présentation : (suffixe, fonction(lignes) -> octets). L'ordre, les titres, les décalages et les écritures changent.
def p_simple(ls):
    t = [["Date facture", "N° facture", "Client", "Code client", "Région", "Quantité", "Montant HT", "Montant TTC", "Date échéance"]]
    t += [[jma(x["date"]), x["numero"], x["client"], x["code_client"], x["region"], x["quantite"], fr(x["ht"]), fr(x["ttc"]), jma(x["echeance"])] for x in ls]
    return texte(t, ";").encode()


def p_anglais(ls):
    t = [["Invoice Number", "Invoice Date", "Due Date", "Customer", "Customer Code", "Region", "Qty", "Net Amount", "Gross Amount"]]
    t += [[x["numero"], x["date"].strftime("%m/%d/%Y"), x["echeance"].strftime("%m/%d/%Y"), x["client"], x["code_client"], x["region"], x["quantite"], f"{x['ht']:,.2f}", f"{x['ttc']:,.2f}"] for x in ls]
    return texte(t, ",").encode()


def p_rapport(ls):
    """Titre de rapport, ligne vide, colonne vide à gauche, total en bas, en Windows-1252."""
    t = [["", f"{SOCIETE} - Journal des ventes"], ["", "Édité le 03/01/2025"], [], ["", "Dt fact.", "Num. facture", "Libellé client", "Cd client", "Région", "Qté", "Mt HT", "Mt TTC", "Échéance"]]
    t += [["", jma(x["date"], "-"), x["numero"], x["client"], x["code_client"], x["region"], x["quantite"], fr(x["ht"], " ") + " €", fr(x["ttc"], " ") + " €", jma(x["echeance"], "-")] for x in ls]
    t += [[], ["", "TOTAL", "", "", "", "", sum(x["quantite"] for x in ls), fr(sum(x["ht"] for x in ls), " ") + " €", fr(sum(x["ttc"] for x in ls), " ") + " €", ""], ["", "Document confidentiel"]]
    return texte(t, ";").encode("cp1252")


def p_lettres(ls):
    """Dates en toutes lettres, négatifs entre parenthèses, titres répétés au milieu."""
    def n(v):
        return f"({fr(-v, '.')})" if v < 0 else fr(v, ".")

    titres = ["Région", "Client", "Code_Client", "Date_Facture", "NumeroFacture", "Quantite", "MontantHT", "MontantTTC", "DateEcheance"]
    corps = [[x["region"], x["client"], x["code_client"], f"{x['date'].day} {MOIS[x['date'].month - 1]} {x['date'].year}", x["numero"], x["quantite"], n(x["ht"]), n(x["ttc"]), f"{x['echeance'].day} {MOIS[x['echeance'].month - 1]} {x['echeance'].year}"] for x in ls]
    return texte([titres, *corps[:8], titres, *corps[8:]], "\t").encode("utf-16")


def p_dos(ls):
    t = [["DATE FACTURE", "NUMERO FACTURE", "CLIENT", "CODE CLIENT", "REGION", "QUANTITE", "MONTANT HT", "MONTANT TTC", "DATE ECHEANCE"]]
    t += [[x["date"].strftime("%d/%m/%y"), x["numero"], x["client"], x["code_client"], x["region"], x["quantite"], fr(x["ht"]), fr(x["ttc"]), x["echeance"].strftime("%d/%m/%y")] for x in ls]
    return texte(t, ";").encode("cp850", "replace").replace(b"\n", b"\r\n")


def p_compact(ls):
    t = [["ref_facture", "dt_facture", "dt_echeance", "cli", "code_cli", "region", "qte", "ht", "ttc"]]
    t += [[x["numero"], x["date"].strftime("%Y%m%d"), x["echeance"].strftime("%Y%m%d"), x["client"], x["code_client"], x["region"], x["quantite"], f"{x['ht']:.2f}", f"{x['ttc']:.2f}"] for x in ls]
    return texte(t, "|").encode()


def p_fixe(ls):
    t = [f"{'DATE FACT':<12}{'NO FACTURE':<14}{'CLIENT':<22}{'CODE CLI':<10}{'REGION':<16}{'QTE':>6}{'MT HT':>14}{'MT TTC':>14}  {'DATE ECH':<10}"]
    t += [f"{x['date'].isoformat():<12}{x['numero']:<14}{x['client']:<22}{x['code_client']:<10}{x['region']:<16}{x['quantite']:>6}{fr(x['ht']):>14}{fr(x['ttc']):>14}  {x['echeance'].isoformat():<10}" for x in ls]
    return ("\n".join(t) + "\n").encode()


def p_couche(ls):
    """Une colonne par facture, les titres dans la première."""
    lus = [
        ("Date facture", lambda x: jma(x["date"])), ("N° facture", lambda x: x["numero"]), ("Client", lambda x: x["client"]), ("Code client", lambda x: x["code_client"]), ("Région", lambda x: x["region"]),
        ("Quantité", lambda x: x["quantite"]), ("Montant HT", lambda x: fr(x["ht"])), ("Montant TTC", lambda x: fr(x["ttc"])), ("Date échéance", lambda x: jma(x["echeance"])),
    ]
    return texte([[t, *(f(x) for x in ls)] for t, f in lus], ";").encode()


def p_web(ls):
    """Une page web qui porte l'extension d'Excel, comme en exportent beaucoup de logiciels."""
    t = "".join(f"<tr><td>{x['numero']}</td><td>{jma(x['date'])}</td><td>{x['client'].replace('&', '&amp;')}</td><td>{x['code_client']}</td><td>{x['region']}</td><td>{x['quantite']}</td><td>{fr(x['ht'], '&nbsp;')}</td><td>{fr(x['ttc'], '&nbsp;')}</td><td>{jma(x['echeance'])}</td></tr>" for x in ls)
    titres = "".join(f"<th>{c}</th>" for c in ("Facture n°", "Date de facture", "Nom du client", "Code du client", "Région", "Quantités", "Montant H.T.", "Montant T.T.C.", "Date d'échéance"))
    return f"<html><head><meta charset='utf-8'></head><body><h1>Ventes</h1><table><tr>{titres}</tr>{t}</table></body></html>".encode()


def p_excel(ls, feuilles=1, sans_titres=False):
    import xlsxwriter

    s = io.BytesIO()
    w = xlsxwriter.Workbook(s, {"in_memory": True})
    date, montant = w.add_format({"num_format": "dd/mm/yyyy"}), w.add_format({"num_format": "# ##0.00"})
    if feuilles > 1:
        w.add_worksheet("Lisez-moi").write(0, 0, "Classeur de suivi")
    taille = -(-len(ls) // feuilles)
    for k in range(feuilles):
        f = w.add_worksheet(f"Partie {k + 1}")
        f.write(1, 1, "Ventes du trimestre")
        if not sans_titres:
            f.write_row(3, 1, ["Client", "Code client", "N° de facture", "Date de facturation", "Échéance", "Région", "Quantité", "Total HT", "Total TTC"])
        for i, x in enumerate(ls[k * taille:(k + 1) * taille], 4):
            f.write_row(i, 1, [x["client"], x["code_client"], x["numero"]])
            f.write_datetime(i, 4, datetime.datetime.combine(x["date"], datetime.time()), date)
            f.write_datetime(i, 5, datetime.datetime.combine(x["echeance"], datetime.time()), date)
            f.write_row(i, 6, [x["region"], x["quantite"]])
            f.write_row(i, 8, [x["ht"], x["ttc"]], montant)
    w.close()
    return s.getvalue()


PRESENTATIONS = [
    (30, "ventes", ".csv", p_simple), (12, "sales", ".csv", p_anglais), (12, "journal", ".csv", p_rapport), (8, "lettres", ".txt", p_lettres), (8, "dos", ".csv", p_dos),
    (8, "export", ".txt", p_compact), (6, "fixe", ".txt", p_fixe), (3, "fiche", ".csv", p_couche), (5, "web", ".xls", p_web), (6, "classeur", ".xlsx", p_excel),
    (2, "feuilles", ".xlsx", lambda ls: p_excel(ls, 2)),
]


def ecrire(dossier, combien, graine=1, par_fichier=(6, 40)):
    """Écrit les fichiers, et rend la table attendue : une liste de (fichier, ligne de CHAMPS)."""
    alea = random.Random(graine)
    attendu = []
    poids = [p[0] for p in PRESENTATIONS]
    for i in range(combien):
        # Chaque présentation au moins une fois, puis au hasard.
        _, nom, ext, f = PRESENTATIONS[i] if i < len(PRESENTATIONS) else alea.choices(PRESENTATIONS, poids)[0]
        ls = lignes(alea, alea.randrange(*par_fichier))
        sous = f"{2023 + i % 2}"
        os.makedirs(os.path.join(dossier, sous), exist_ok=True)
        with open(os.path.join(dossier, sous, f"{nom}_{i + 1}{ext}"), "wb") as s:
            s.write(f(ls))
        attendu += [(f"{sous}/{nom}_{i + 1}{ext}", x) for x in ls]
    return attendu


if __name__ == "__main__":
    print(len(ecrire(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 1)), "lignes")
