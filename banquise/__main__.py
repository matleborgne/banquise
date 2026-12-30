import sys


def main() -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("GtkSource", "5")
    from .application import Application

    return Application().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
