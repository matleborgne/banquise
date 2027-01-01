from banquise.affichage import correspond


def test_recherche_de_colonnes():
    noms = ["DateCompta", "date_piece", "NomClient", "CodeClient", "Libellé", "Montant"]

    def garde(r):
        return [n for n in noms if correspond(n, r)]

    assert garde("Date") == ["DateCompta", "date_piece"]
    assert garde("client") == ["NomClient", "CodeClient"]
    assert garde("LIBELLE") == ["Libellé"] and garde("code cli") == ["CodeClient"]
    assert garde("date, montant") == ["DateCompta", "date_piece", "Montant"]
    assert garde("") == garde(" ; ") == noms and garde("zzz") == []


def test_zero_negatif_s_ecrit_zero():
    from banquise.affichage import cellule

    assert cellule(-0.0, "Float64") == cellule(0.0, "Float64") == "0"
