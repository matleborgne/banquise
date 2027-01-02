import pytest

pytest.importorskip("gi")
zoom = pytest.importorskip("banquise.zoom", exc_type=ImportError)


def test_agrandir():
    css = ".a { padding: 4px 10px; border: 1px solid; margin: -3px; width: calc(18px + 2em); } .b2px { color: #12px; }"
    assert zoom.agrandir(css, 1) == css
    assert zoom.agrandir(css, 2) == ".a { padding: 8px 20px; border: 2px solid; margin: -6px; width: calc(36px + 2em); } .b2px { color: #12px; }"
    assert zoom.agrandir("x { border: 1px; margin: 2px; padding: 0px; }", 0.7) == "x { border: 1px; margin: 1px; padding: 0px; }"


def test_ne_garder_que_les_tailles():
    css = """/* rien { padding: 1px } */ @define-color a #fff; :root { --r: 9px; --c: @a; color: red; } .s { --r: 0; }
    @keyframes k { to { padding: 3px; } } button { color: red; padding: 5px; } p { color: blue; }
    @media (x: dark) { button.b { padding: 0; color: red; } p { color: red; } }"""
    assert zoom.extraire_tailles(css).split() == ":root { --r: 9px; } .s { --r: 0; } button { padding: 5px; } @media (x: dark) { button.b { padding: 0; } }".split()


def test_niveaux():
    assert [zoom.voisin(100, 1), zoom.voisin(100, -1), zoom.voisin(200, 1), zoom.voisin(70, -1)] == [110, 90, 200, 70]
