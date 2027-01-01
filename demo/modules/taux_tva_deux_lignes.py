"""Taux de TVA sur deux lignes

Dans un journal comptable, la vente et sa TVA sont sur deux lignes de la même pièce.
Ce script les rapproche et écrit le taux appliqué à côté de chaque vente.
"""

import polars as pl

BANQUISE = {
    "genre": "script",
    "titre": "Taux de TVA sur deux lignes",
    "aide": "Rapproche la ligne de vente et la ligne de TVA d'une même pièce, et écrit le taux appliqué à côté de la vente",
    "auteur": "Démonstration Banquise",
    "version": "1.0",
    "fonction": "retrouver_taux",
    "resultat": "nouvelle table",
    "reglages": {
        "piece": {"titre": "Numéro de pièce", "genre": "champ"},
        "compte": {"titre": "Numéro de compte", "genre": "champ"},
        "credit": {"titre": "Crédit, ou montant signé", "genre": "champ"},
        "debit": {"titre": "Débit", "genre": "champ"},
        "comptes_vente": {"titre": "Début des comptes de vente", "genre": "textes"},
        "comptes_tva": {"titre": "Début des comptes de TVA", "genre": "textes"},
        "taux": {"titre": "Taux possibles, en %", "genre": "nombres"},
        "tolerance": {"titre": "Écart toléré, en euros", "genre": "nombre"},
        "garder": {"titre": "Lignes du résultat", "genre": "choix", "choix": ["Une ligne par vente", "Toutes les lignes"]},
    },
}


def _taux_proche(base, taxe, taux, tolerance):
    """Le taux qui donne cette TVA, ou rien si aucun ne convient."""
    ecarts = [(taxe - base * t / 100).round(2).abs() for t in taux]
    plus_petit = pl.min_horizontal(ecarts)
    proche = pl.coalesce([pl.when(e == plus_petit).then(pl.lit(float(t))) for e, t in zip(ecarts, taux)])
    return pl.when(plus_petit <= tolerance).then(proche)


def retrouver_taux(
    table, piece, compte, credit, debit=None, comptes_vente=["70"], comptes_tva=["4457"],
    taux=[2.1, 5.5, 10, 20], tolerance=0.02, garder="Une ligne par vente",
):
    montant = pl.col(credit).cast(pl.Float64).fill_null(0)
    if debit:
        montant = montant - pl.col(debit).cast(pl.Float64).fill_null(0)
    numero = pl.col(compte).cast(pl.String).str.strip_chars()
    lignes = table.with_row_index("_rang").with_columns(
        montant.round(2).alias("_montant"),
        pl.any_horizontal([numero.str.starts_with(c) for c in comptes_vente]).alias("_vente"),
        pl.any_horizontal([numero.str.starts_with(c) for c in comptes_tva]).alias("_tva"),
    )
    ventes = lignes.filter(pl.col("_vente") & pl.col(piece).is_not_null()).select("_rang", pl.col(piece).alias("_piece"), pl.col("_montant").alias("_ht"))
    taxes = lignes.filter(pl.col("_tva") & pl.col(piece).is_not_null()).select(pl.col(piece).alias("_piece"), pl.col("_montant").alias("_taxe"))

    # 1. Toute la pièce au même taux : total de la TVA rapporté au total des ventes.
    pieces = (
        ventes.group_by("_piece").agg(pl.col("_ht").sum().alias("_ht_piece"), pl.len().alias("_nb_ventes"))
        .join(taxes.group_by("_piece").agg(pl.col("_taxe").sum().alias("_taxe_piece"), pl.len().alias("_nb_taxes")), on="_piece", how="left")
        .with_columns(pl.col("_taxe_piece").fill_null(0), pl.col("_nb_taxes").fill_null(0))
        .with_columns(_taux_proche(pl.col("_ht_piece"), pl.col("_taxe_piece"), taux, tolerance).alias("_taux_piece"))
    )
    # 2. Plusieurs taux dans la pièce : chaque vente avec la ligne de TVA qui lui correspond.
    paires = (
        ventes.join(taxes, on="_piece").with_columns(_taux_proche(pl.col("_ht"), pl.col("_taxe"), taux, tolerance).alias("_taux_ligne"))
        .filter(pl.col("_taux_ligne").is_not_null())
        .group_by("_rang").agg(pl.col("_taux_ligne").first(), pl.col("_taux_ligne").n_unique().alias("_possibles"))
        .filter(pl.col("_possibles") == 1)
    )
    ventes = (
        ventes.join(pieces, on="_piece", how="left").join(paires, on="_rang", how="left")
        .with_columns((pl.col("_ht") * pl.col("_taux_ligne").fill_null(0) / 100).round(2).sum().over("_piece").alias("_retrouvee"))
        .with_columns(((pl.col("_retrouvee") - pl.col("_taxe_piece")).round(2).abs() <= tolerance * pl.col("_nb_ventes")).alias("_lignes_sures"))
    )
    par_ligne = pl.col("_taux_ligne").fill_null(0)
    sans_tva = pl.col("_taxe_piece") == 0
    trouve = (
        pl.when(sans_tva).then(pl.lit(0.0))
        .when(pl.col("_lignes_sures") & (pl.col("_nb_taxes") > 1)).then(par_ligne)
        .when(pl.col("_taux_piece").is_not_null()).then(pl.col("_taux_piece"))
        .when(pl.col("_lignes_sures")).then(par_ligne)
    )
    ventes = ventes.with_columns(trouve.alias("taux_tva")).select(
        "_rang", pl.col("_ht").alias("montant_ht"), "taux_tva", (pl.col("_ht") * pl.col("taux_tva") / 100).round(2).alias("montant_tva"),
        pl.when(pl.col("taux_tva").is_null()).then(pl.lit("à vérifier")).when(pl.col("taux_tva") == 0).then(pl.lit("sans TVA")).otherwise(pl.lit("correct")).alias("controle_tva"),
    )
    resultat = lignes.join(ventes, on="_rang", how="left", maintain_order="left")
    if garder == "Une ligne par vente":
        resultat = resultat.filter(pl.col("_vente"))
    return resultat.drop("_rang", "_montant", "_vente", "_tva")
