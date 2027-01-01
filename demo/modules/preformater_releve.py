import polars as pl

BANQUISE = {
    "genre": "modele",
    "titre": "Préformater un relevé",
    "aide": "Noms simples, vides remplacés par 0, un seul montant signé, tri par date et affichage en euros",
    "auteur": "Démonstration Banquise",
    "version": "1.0",
    "champs": {"Date": "Date", "Libellé": "String", "Débit": "Float64", "Crédit": "Float64"},
}

#: lf[debit] = # ##0,00 €
#: lf[credit] = # ##0,00 €
#: lf[montant] = # ##0,00 €

lf = lf.rename({"Date": "date", "Libellé": "libelle"})
lf = lf.drop_nulls(["date"])
lf = lf.with_columns((pl.coalesce(pl.col("Débit"), pl.lit(0))).alias("debit"))  # debit = SI.VIDE([Débit]; 0)
lf = lf.with_columns((pl.coalesce(pl.col("Crédit"), pl.lit(0))).alias("credit"))  # credit = SI.VIDE([Crédit]; 0)
lf = lf.with_columns((pl.col("credit") - pl.col("debit")).alias("montant"))  # montant = [credit] - [debit]
lf = lf.drop(["Débit", "Crédit"])
lf = lf.sort(["date"], descending=[False], nulls_last=True, maintain_order=True)
