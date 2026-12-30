# Polars 2 déborde sur le disque quand la mémoire manque ; nixpkgs n'a encore
# que la version 1. Les fichiers officiels de PyPI évitent une longue
# compilation. À supprimer quand nixpkgs aura Polars 2.
{ lib, stdenv, python3Packages, fetchurl, autoPatchelfHook }:

let
  version = "2.2.0";

  roues = {
    x86_64-linux = {
      url = "https://files.pythonhosted.org/packages/ef/f8/45a4df9586584f0ed5e5f06b684e7b1e83fa1e38eb1b67efd73647c07f66/polars_runtime_32-${version}-cp311-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.whl";
      sha256 = "4e5aea725db862ebbaf7f54511d0b2a89b40c8e8fcf6b4ba8cd61331579c9ba9";
    };
    aarch64-linux = {
      url = "https://files.pythonhosted.org/packages/53/f9/539a01f4088bb874ac2288e9252d05b841c7c41ba2e40c160cbf56f54b66/polars_runtime_32-${version}-cp311-abi3-manylinux_2_17_aarch64.manylinux2014_aarch64.whl";
      sha256 = "ea23b6151a3b87e575f5ede4cddbc2068d5a08ad371fbe3025ea9445389c8d74";
    };
  };

  runtime = python3Packages.buildPythonPackage {
    pname = "polars-runtime-32";
    inherit version;
    format = "wheel";
    src = fetchurl roues.${stdenv.hostPlatform.system};
    nativeBuildInputs = [ autoPatchelfHook ];
    buildInputs = [ (lib.getLib stdenv.cc.cc) ];
  };
in
python3Packages.buildPythonPackage {
  pname = "polars";
  inherit version;
  format = "wheel";
  src = fetchurl {
    url = "https://files.pythonhosted.org/packages/03/bd/f7e92f928be51649fb5ab5b230a5a1ff86c43402836b8989d16c6491fe75/polars-${version}-py3-none-any.whl";
    sha256 = "892770de126ceb0233e7dee9084c69bd49dd3c8939f90c4a53eb7b5dc735d60f";
  };
  dependencies = [ runtime ];
  pythonImportsCheck = [ "polars" ];
  meta = {
    description = "Moteur de tables de données";
    homepage = "https://polars.io";
    license = lib.licenses.mit;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
    platforms = builtins.attrNames roues;
  };
}
