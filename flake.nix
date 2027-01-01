{
  description = "Banquise : tables de données massives pour GNOME, avec Polars";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { self, nixpkgs }:
    let
      systemes = [ "x86_64-linux" "aarch64-linux" ];
      pour = f: nixpkgs.lib.genAttrs systemes (s: f nixpkgs.legacyPackages.${s});
    in
    {
      packages = pour (pkgs: rec {
        banquise = pkgs.callPackage ./nix/package.nix { };
        default = banquise;
      } // nixpkgs.lib.optionalAttrs (pkgs.stdenv.hostPlatform.system == "x86_64-linux") {
        # Dossier portable pour Windows : nix build .#windows
        windows = pkgs.callPackage ./nix/windows { };
        # La même, avec le Python et le Polars de l'ordinateur
        windows-light = pkgs.callPackage ./nix/windows { sansPython = true; };
      });

      nixosModules.default = import ./nix/module.nix self;

      # Construire le paquet lance aussi les tests.
      checks = pour (pkgs: { inherit (self.packages.${pkgs.stdenv.hostPlatform.system}) banquise; });

      devShells = pour (pkgs: {
        default = pkgs.mkShell {
          inputsFrom = [ self.packages.${pkgs.stdenv.hostPlatform.system}.default ];
          packages = [ pkgs.python3Packages.pytest pkgs.python3Packages.openpyxl pkgs.ruff ];
        };
      });
    };
}
