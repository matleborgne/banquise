import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
except ValueError:
    pytest.skip("GTK absent", allow_module_level=True)

from banquise.pied import dire_colonnes, dire_lignes  # noqa: E402


def simple(texte):
    return texte.replace("\u202f", " ").replace("\u00a0", " ").replace(" · ", " | ")


def test_lignes():
    assert simple(dire_lignes(6000, None, False)) == "6 000 lignes"
    assert simple(dire_lignes(1, 6000, True)) == "1 ligne filtrée sur 6 000"
    assert simple(dire_lignes(20, 10, True)) == "20 lignes filtrées"


def test_colonnes():
    types = {"a": "Int64", "b": "Float64", "d": "Date", "t": "Datetime(time_unit='us', time_zone=None)", "s": "String", "m": "Decimal(10, 2)"}

    def dire(noms, colonnes, lignes=4, codes=None):
        return simple(dire_colonnes(noms, types, codes or {}, {"lignes": lignes, "colonnes": colonnes}))

    a, b = {"vides": 1, "somme": 3000, "moyenne": 1000.0}, {"vides": 0, "somme": 10.0, "moyenne": 2.5}
    assert dire(["a"], [a]) == "1 vide | somme 3 000 | moyenne 1 000,00"
    assert dire(["b"], [b], codes={"b": "0,0 €"}) == "0 vides | somme 10,0 € | moyenne 2,5 €"
    assert dire(["a", "b"], [a, b]) == "1 vide | somme 3 010,00 | moyenne 430,00"
    assert dire(["m"], [{"vides": 0, "somme": "12.50", "moyenne": 3.125}]) == "0 vides | somme 12,50 | moyenne 3,13"
    d = {"vides": 2, "premiere": "2024-03-04", "derniere": "2025-01-02"}
    assert dire(["d"], [d]) == "2 vides | du 04/03/2024 au 02/01/2025"
    assert dire(["d", "t"], [d, d | {"premiere": "2023-01-01T10:00:00"}]).endswith("du 01/01/2023 au 02/01/2025")
    assert dire(["s"], [{"vides": 0}]) == "0 vides"
    assert dire(["a", "s"], [a, {"vides": 3}]) == "4 vides"
    assert dire(["a"], [{"vides": 4, "somme": 0, "moyenne": None}]) == "4 vides"
