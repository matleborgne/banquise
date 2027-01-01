{ lib, callPackage, python3Packages, wrapGAppsHook4, gobject-introspection, desktop-file-utils
, gtk4, libadwaita, gtksourceview5, adwaita-icon-theme
, polars ? callPackage ./polars.nix { }
}:

python3Packages.buildPythonApplication {
  pname = "banquise";
  version = "1.0.0b11";
  pyproject = true;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [ ../pyproject.toml ../README.md ../LICENSE ../banquise ../data ../demo ../tests ];
  };

  build-system = [ python3Packages.setuptools ];
  dependencies = [
    polars
    python3Packages.fastexcel
    python3Packages.xlsxwriter
    python3Packages.pygobject3
  ];

  nativeBuildInputs = [ wrapGAppsHook4 gobject-introspection desktop-file-utils ];
  buildInputs = [ gtk4 libadwaita gtksourceview5 adwaita-icon-theme ];

  # Un seul enveloppement, celui de Python, avec les variables de GTK.
  dontWrapGApps = true;
  preFixup = ''makeWrapperArgs+=("''${gappsWrapperArgs[@]}")'';

  postInstall = ''
    install -Dm644 data/io.github.banquise.Banquise.desktop -t $out/share/applications
    install -Dm644 data/io.github.banquise.Banquise.metainfo.xml -t $out/share/metainfo
    install -Dm644 data/io.github.banquise.Banquise.svg -t $out/share/icons/hicolor/scalable/apps
    install -Dm644 data/funnel-symbolic.svg data/view-column-symbolic.svg -t $out/share/icons/hicolor/scalable/actions
    desktop-file-validate $out/share/applications/*.desktop
  '';

  nativeCheckInputs = [ python3Packages.pytestCheckHook python3Packages.openpyxl ];

  meta = {
    description = "Tables de données massives pour GNOME, avec Polars et sans écrire de code";
    license = lib.licenses.gpl3Plus;
    mainProgram = "banquise";
    platforms = [ "x86_64-linux" "aarch64-linux" ];
  };
}
