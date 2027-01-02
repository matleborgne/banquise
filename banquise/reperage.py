"""Chercher toutes les valeurs d'une liste dans des libellés : la fonction que l'application écrit dans la trace.

Tous les textes sont cherchés en un seul passage sur chaque libellé (Aho-Corasick) : le temps dépend peu de la longueur de la liste.
"""

from __future__ import annotations

REPERER = '''def reperer(table, liste, dans, cherche, rend, nom, plusieurs="reunir", mots=False, exact=False):
    """Cherche dans les champs `dans` tous les textes du champ `cherche` de `liste`, et ramène le champ `rend` de chacun."""
    def propre(texte):
        if not exact:  # ni majuscules, ni accents
            texte = texte.str.to_lowercase().str.normalize("NFKD").str.replace_all(r"\\p{M}", "").str.replace_all("œ", "oe", literal=True)
        if mots:  # un espace de chaque côté : « vin » n'est plus dans « vinaigre »
            texte = pl.concat_str(pl.lit(" "), texte.str.replace_all(r"[^\\p{L}\\p{N}]+", " ").str.strip_chars(" "), pl.lit(" "))
        return texte

    textes = liste.lazy().select(propre(pl.col(cherche).cast(pl.String).str.strip_chars()).alias("texte"), pl.col(rend).alias("valeur"))
    textes = textes.filter(pl.col("texte").str.strip_chars() != "", pl.col("valeur").is_not_null()).collect()
    if plusieurs == "premiere" or rend == cherche:
        textes = textes.unique("texte", keep="first", maintain_order=True)
    # Chaque valeur a un rang, dans l'ordre de la liste. Un texte écrit deux fois dans la liste peut en avoir plusieurs.
    valeurs = textes.select(pl.col("valeur").unique(maintain_order=True)).with_row_index("rang").with_columns(pl.col("rang").cast(pl.Int64))
    textes = textes.join(valeurs, on="valeur", maintain_order="left").group_by("texte", maintain_order=True).agg("rang")
    libelle = pl.concat_str([propre(pl.col(c).cast(pl.String)) for c in dans], separator="\\n", ignore_nulls=True)
    if textes.is_empty():
        return table.with_columns(pl.lit(None, pl.String if plusieurs == "reunir" else valeurs.schema["valeur"]).alias(nom))
    rangs = libelle.str.extract_many(pl.lit(textes["texte"]).implode(), overlapping=True)
    if textes["rang"].list.len().max() == 1:
        rangs = rangs.list.eval(pl.element().replace_strict(textes["texte"], textes["rang"].list.first(), return_dtype=pl.Int64))
    else:
        suite = textes["rang"].cast(pl.List(pl.String)).list.join(",")
        rangs = rangs.list.eval(pl.element().replace_strict(textes["texte"], suite, return_dtype=pl.String)).list.join(",").replace("", None)
        rangs = rangs.str.split(",").cast(pl.List(pl.Int64))
    if plusieurs == "premiere":
        return table.with_columns(rangs.list.min().replace_strict(valeurs["rang"], valeurs["valeur"], return_dtype=valeurs.schema["valeur"]).alias(nom))
    rangs = rangs.list.unique().list.sort()
    if plusieurs == "lignes":
        table = table.with_columns(rangs.alias(nom)).explode(nom)
        return table.with_columns(pl.col(nom).replace_strict(valeurs["rang"], valeurs["valeur"], return_dtype=valeurs.schema["valeur"]))
    ecrit = valeurs["valeur"].cast(pl.String)
    if valeurs.schema["valeur"].is_float():
        ecrit = ecrit.str.replace(r"\\.0$", "").str.replace(".", ",", literal=True)
    elif valeurs.schema["valeur"] == pl.Date:
        ecrit = valeurs["valeur"].dt.strftime("%d/%m/%Y")
    return table.with_columns(rangs.list.eval(pl.element().replace_strict(valeurs["rang"], ecrit, return_dtype=pl.String)).list.join(" ; ").replace("", None).alias(nom))
'''
