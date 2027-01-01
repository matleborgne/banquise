"""Meilleurs clients

Un script Python ordinaire, à transformer en module avec « Modules », puis « Transformer un script Python… ».
"""

import polars as pl

FICHIER = "ventes.csv"
MINIMUM = 40000

ventes = pl.read_csv(FICHIER, separator=";", decimal_comma=True)

# Total de chaque client, du plus grand au plus petit
par_client = ventes.group_by("client").agg(
    pl.len().alias("nombre"),
    pl.col("ht").sum().round(2).alias("total"),
)
meilleurs = par_client.filter(pl.col("total") >= MINIMUM).sort("total", descending=True)

print(meilleurs)
meilleurs.write_csv("meilleurs_clients.csv")
