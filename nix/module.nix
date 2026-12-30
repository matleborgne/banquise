self:
{ config, lib, pkgs, ... }:

let
  cfg = config.programs.banquise;
in
{
  options.programs.banquise = {
    enable = lib.mkEnableOption "Banquise, l'éditeur de tables de données massives";
    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalExpression "banquise.packages.\${system}.default";
      description = "Paquet Banquise à installer.";
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];
  };
}
