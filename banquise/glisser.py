"""Glisser un élément de la fenêtre sur un autre."""

from __future__ import annotations

from gi.repository import Gdk, GLib, GObject, Gtk

from .plateforme import WINDOWS

SEUIL = 8  # pixels avant de commencer


def source(widget, contenu, phase=Gtk.PropagationPhase.BUBBLE):
    """`contenu()` donne le texte ou le nombre remis à l'arrivée."""
    if WINDOWS:
        _source_simple(widget, contenu, phase)
        return
    s = Gtk.DragSource(actions=Gdk.DragAction.MOVE, propagation_phase=phase)
    s.connect("prepare", lambda *_: Gdk.ContentProvider.new_for_value(contenu()))
    s.connect("drag-begin", lambda d, _x: d.set_icon(Gtk.WidgetPaintable(widget=widget), 0, 0))
    widget.add_controller(s)


def depot(widget, genre, bouger, quitter, deposer):
    """bouger(x, y) à chaque mouvement, quitter() en sortant, deposer(contenu, x, y) à l'arrivée."""
    if WINDOWS:
        widget.depot_simple = (genre, bouger, quitter, deposer)
        return
    d = Gtk.DropTarget.new(GObject.TYPE_STRING if genre is str else genre, Gdk.DragAction.MOVE)

    def bouge(_d, x, y):
        bouger(x, y)
        return Gdk.DragAction.MOVE

    d.connect("motion", bouge)
    d.connect("leave", lambda _d: quitter())
    d.connect("drop", lambda _d, v, x, y: deposer(v, x, y))
    widget.add_controller(d)


def _source_simple(widget, contenu, phase):
    """Sans le glisser du système : sous Windows, GTK 4.24 plante quand on l'abandonne en route."""
    geste = Gtk.GestureDrag(propagation_phase=phase)
    etat = {"valeur": None, "cible": None, "debut": None}

    def viser(dx, dy):
        racine = widget.get_root()
        x, y = etat["debut"][0] + dx, etat["debut"][1] + dy
        w = racine.pick(x, y, Gtk.PickFlags.DEFAULT) if racine else None
        while w and not (getattr(w, "depot_simple", None) and isinstance(etat["valeur"], w.depot_simple[0])):
            w = w.get_parent()
        if etat["cible"] and etat["cible"] is not w:
            etat["cible"].depot_simple[2]()
        etat["cible"] = w
        return (w, *racine.translate_coordinates(w, x, y)) if w else None

    def finir():
        if etat["cible"]:
            etat["cible"].depot_simple[2]()
        if etat["valeur"] is not None and (racine := widget.get_root()):
            racine.set_cursor(None)
        etat["valeur"] = etat["cible"] = None

    def debut(_g, x, y):
        etat["debut"] = widget.translate_coordinates(widget.get_root(), x, y)

    def suivre(g, dx, dy):
        if etat["valeur"] is None:
            if max(abs(dx), abs(dy)) < SEUIL:
                return
            etat["valeur"] = contenu()
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            widget.get_root().set_cursor(Gdk.Cursor.new_from_name("grabbing"))
        if v := viser(dx, dy):
            v[0].depot_simple[1](v[1], v[2])

    def fin(_g, dx, dy):
        if etat["valeur"] is None:
            return
        v, valeur = viser(dx, dy), etat["valeur"]
        finir()
        if v:
            # Après le geste : l'arrivée reconstruit souvent l'élément de départ.
            GLib.idle_add(lambda: v[0].depot_simple[3](valeur, v[1], v[2]) and False)

    geste.connect("drag-begin", debut)
    geste.connect("drag-update", suivre)
    geste.connect("drag-end", fin)
    geste.connect("cancel", lambda *_: finir())
    widget.add_controller(geste)
