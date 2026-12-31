"""Des ventes inventées, pour essayer l'application sans fichier à soi."""

import os
import random
import sys

PRODUITS = [("Théière en grès", "N", 34.5), ("Miel de fleurs", "R", 8.4), ("Café moulu 250 g", "R", 3.9), ("Billet d'expo", "I", 12.0), ("Carnet ligné", "N", 6.2), ("Savon doux", "N", 4.8)]


def principal(dossier):
    r = random.Random(7)
    os.makedirs(dossier, exist_ok=True)
    lignes = ["date;client;region;produit;code_tva;quantite;ht"]
    for _ in range(6000):
        produit, tva, prix = r.choice(PRODUITS)
        n = r.randint(1, 60) * (1 if r.random() > 0.05 else -1)
        jour = f"{r.randint(1, 28):02}/{r.randint(1, 12):02}/2026"
        ligne = [jour, r.choice(["Durand", "Leroy", "Martin", "Moreau", "Petit"]), r.choice(["Bretagne", "Normandie", "Occitanie"]), produit, tva, str(n), f"{n * prix:.2f}".replace(".", ",")]
        lignes.append(";".join(ligne))
    for nom, contenu in (("ventes.csv", lignes), ("codes_tva.csv", ["code;taux_tva", "N;0,2", "R;0,055", "I;0,1"])):
        with open(os.path.join(dossier, nom), "w", encoding="utf-8-sig", newline="") as f:
            f.write("\r\n".join(contenu) + "\r\n")


principal(sys.argv[1])
