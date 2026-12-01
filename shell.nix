{ pkgs ? import <nixpkgs> {} }:
pkgs.mkShell {
  packages = [
    (pkgs.python3.withPackages (ps: [ ps.pyyaml ]))
    pkgs.snouty
    pkgs.docker-compose
    pkgs.jq
    pkgs.git
  ];
}
