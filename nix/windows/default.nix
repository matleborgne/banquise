# Le dossier portable pour Windows : `nix build .#windows` donne le zip.
# Avec `sansPython` (archive « light »), il ne contient ni Python ni Polars : ceux de l'ordinateur servent.
# Les composants (Python, GTK 4, libadwaita, Polars) sont ceux de conda-forge,
# listés avec leur empreinte dans composants.json.
{ sansPython ? false
, lib, stdenvNoCC, fetchurl, pkgsCross, python314, glib, librsvg, imagemagick, unzip, zstd, zip }:

let
  version = "1.0.0b15";
  composants = map fetchurl (lib.importJSON (if sansPython then ./composants-light.json else ./composants.json));
  genre = if sansPython then "light" else "portable";
  cc = pkgsCross.mingw-msvcrt-x86_64.stdenv.cc;
in
stdenvNoCC.mkDerivation {
  pname = "banquise-windows-${genre}";
  inherit version composants;

  src = lib.fileset.toSource {
    root = ../..;
    fileset = lib.fileset.unions [ ../../LICENSE ../../banquise ../../data ../../demo ./. ];
  };

  nativeBuildInputs = [ python314 glib librsvg imagemagick unzip zstd zip cc ];
  dontFixup = true;

  buildPhase = ''
    runHook preBuild
    export HOME=$TMPDIR
    python3 -I nix/windows/assembler.py ${genre} Banquise $composants

    app=Banquise/application
    cp -r banquise $app/${if sansPython then "modules" else "Lib/site-packages"}/
    install -Dm644 data/io.github.banquise.Banquise.svg -t $app/Library/share/icons/hicolor/scalable/apps
    install -Dm644 data/*-symbolic.svg -t $app/Library/share/icons/hicolor/scalable/actions
    cp nix/windows/fonts.conf $app/
    glib-compile-schemas $app/Library/share/glib-2.0/schemas
    # Compilés d'avance : le premier démarrage est plus rapide, même sur un support protégé.
    ${if sansPython then "cp nix/windows/demarrer.py $app/" else "python3 -m compileall -q -j 0 --invalidation-mode unchecked-hash -s $app -p application $app/Lib || true"}

    for t in 16 32 48 64 128 256; do rsvg-convert -w $t -h $t data/io.github.banquise.Banquise.svg -o $t.png; done
    magick 16.png 32.png 48.png 64.png 128.png 256.png banquise.ico
    substitute nix/windows/lanceur.rc lanceur.rc --subst-var version
    ${cc.targetPrefix}windres -c 65001 -I . lanceur.rc -o lanceur.o
    ${cc.targetPrefix}gcc -O2 -Wall -municode -mwindows ${lib.optionalString sansPython "-DLIGHT"} -static -s nix/windows/lanceur.c lanceur.o -o Banquise/Banquise.exe
    ${lib.optionalString (!sansPython) "${cc.targetPrefix}gcc -O2 -Wall -municode -mwindows -static -s nix/windows/python.c lanceur.o -o $app/banquise.exe"}

    substitute nix/windows/LISEZMOI${lib.optionalString sansPython "-light"}.txt LISEZMOI.txt --subst-var version
    # Marque UTF-8 et fins de ligne de Windows, pour le Bloc-notes.
    (printf '\xef\xbb\xbf'; sed 's/$/\r/' LISEZMOI.txt) > Banquise/LISEZMOI.txt
    cp nix/windows/secours.bat "Banquise/Affichage de secours.bat"
    cp LICENSE Banquise/licences/Banquise.txt
    cp nix/windows/composants${lib.optionalString sansPython "-light"}.json Banquise/licences/provenance-des-composants.json
    cp -r demo Banquise/demo
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    mkdir -p $out
    find Banquise -exec touch -d @1767225600 {} +
    zip -qr -9 $out/banquise-${version}-windows-${genre}.zip Banquise
    runHook postInstall
  '';

  meta = {
    description = "Banquise pour Windows, sans installation";
    license = lib.licenses.gpl3Plus;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
    platforms = [ "x86_64-linux" ];
  };
}
