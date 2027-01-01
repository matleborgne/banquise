"""Calculs du contrôle de TVA. Ils tournent à part de l'interface, même sur une très grosse table."""

import polars as pl


def _controler(table, ht, tva, taux, tolerance):
    base, taxe = pl.col(ht).cast(pl.Float64), pl.col(tva).cast(pl.Float64)
    ecarts = [(taxe - base * t / 100).round(2).abs() for t in taux]
    plus_petit = pl.min_horizontal(ecarts)
    proche = pl.coalesce([pl.when(e == plus_petit).then(pl.lit(float(t))) for e, t in zip(ecarts, taux)])
    return table.filter(base.is_not_null() & taxe.is_not_null()).with_columns(
        proche.alias("taux_tva"), ((taxe - base * proche / 100).round(2) + 0.0).alias("ecart_tva"), (plus_petit <= tolerance).alias("_correct")
    )


def par_taux(table, ht, tva, taux=[0, 2.1, 5.5, 10, 20], tolerance=0.02):
    """Contrôle de TVA par taux"""
    return (
        _controler(table, ht, tva, taux, tolerance).group_by("taux_tva")
        .agg(
            pl.len().alias("lignes"), pl.col(ht).cast(pl.Float64).sum().round(2).alias("total_ht"), pl.col(tva).cast(pl.Float64).sum().round(2).alias("total_tva"),
            (~pl.col("_correct")).sum().alias("a_verifier"), pl.col("ecart_tva").filter(~pl.col("_correct")).sum().round(2).alias("ecart"),
        )
        .sort("taux_tva")
    )


def a_verifier(table, ht, tva, taux=[0, 2.1, 5.5, 10, 20], tolerance=0.02):
    """Lignes de TVA à vérifier"""
    return _controler(table, ht, tva, taux, tolerance).filter(~pl.col("_correct")).drop("_correct").sort(pl.col("ecart_tva").abs(), descending=True)
