"""Vérifier les taux de TVA

Retrouve le taux de chaque ligne et signale celles dont la TVA ne correspond à aucun taux autorisé.
"""

import polars as pl

BANQUISE = {
    "genre": "script",
    "titre": "Vérifier les taux de TVA",
    "aide": "Retrouve le taux de chaque ligne et signale celles dont la TVA ne correspond à aucun taux autorisé",
    "auteur": "Démonstration Banquise",
    "version": "1.0",
    "fonction": "verifier",
    "reglages": {
        "ht": {"titre": "Montant hors taxe", "genre": "champ"},
        "tva": {"titre": "Montant de la TVA", "genre": "champ"},
        "taux_indique": {"titre": "Taux écrit dans la table, s'il y en a un", "genre": "champ"},
        "taux": {"titre": "Taux autorisés, en %", "genre": "nombres"},
        "tolerance": {"titre": "Écart toléré, en euros", "genre": "nombre"},
        "seulement": {"titre": "Ne garder que les lignes à vérifier", "genre": "oui_non"},
    },
}


def verifier(table, ht, tva, taux_indique=None, taux=[0, 2.1, 5.5, 10, 20], tolerance=0.02, seulement=False):
    base, taxe = pl.col(ht).cast(pl.Float64), pl.col(tva).cast(pl.Float64)
    ecarts = [(taxe - base * t / 100).round(2).abs() for t in taux]
    plus_petit = pl.min_horizontal(ecarts)
    proche = pl.coalesce([pl.when(e == plus_petit).then(pl.lit(float(t))) for e, t in zip(ecarts, taux)])
    manque = pl.col(ht).is_null() | pl.col(tva).is_null()

    if taux_indique:
        # Un taux peut être écrit 20 ou 0,2.
        ecrit = pl.col(taux_indique).cast(pl.Float64)
        attendu = pl.when(ecrit.is_in([float(t) for t in taux])).then(ecrit).otherwise((ecrit * 100).round(3))
        attendu = pl.when(attendu.is_in([float(t) for t in taux])).then(attendu)
        ecart = (taxe - base * attendu / 100).round(2) + 0.0
        controle = (
            pl.when(manque | ecrit.is_null()).then(pl.lit("donnée manquante"))
            .when(attendu.is_null()).then(pl.lit("taux non autorisé"))
            .when(ecart.abs() <= tolerance).then(pl.lit("correct"))
            .otherwise(pl.lit("à vérifier"))
        )
    else:
        attendu = pl.when(~manque).then(proche)
        ecart = (taxe - base * attendu / 100).round(2) + 0.0
        controle = (
            pl.when(manque).then(pl.lit("donnée manquante"))
            .when(plus_petit <= tolerance).then(pl.lit("correct"))
            .otherwise(pl.lit("à vérifier"))
        )

    resultat = table.with_columns(attendu.alias("taux_attendu"), ecart.alias("ecart_tva"), controle.alias("controle_tva"))
    if seulement:
        resultat = resultat.filter(pl.col("controle_tva") != "correct")
    return resultat
