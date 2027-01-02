{ pkgs, ... }:

{
  languages.python = {
    enable = true;
    package = pkgs.python312;
    uv = {
      enable = true;
      sync.enable = true;
    };
  };

  packages = [ pkgs.elan pkgs.bubblewrap ];

  env.UV_PYTHON_DOWNLOADS = "never";

  scripts.kota-test.exec = ''
    uv run --no-sync pytest -q "$@"
  '';

  scripts.kota-mutate.exec = ''
    set -e
    free -g | head -2
    uv run --no-sync mutmut run --max-children "''${KOTA_MUTATE_CHILDREN:-2}" "$@"
    uv run --no-sync mutmut export-cicd-stats
    uv run --no-sync python scripts/mutation_score.py
  '';

  scripts.kota-lean-build.exec = ''
    set -e
    cd "$DEVENV_ROOT/formal"
    lake exe cache get
    lake build "$@"
  '';

  scripts.kota-lean-check.exec = ''
    set -e
    cd "$DEVENV_ROOT/formal"
    if grep -rnwE "sorry|admit" --include='*.lean' Kota Oracle.lean OracleDoa.lean Kota.lean Check.lean; then
      echo "found sorry or admit" >&2
      exit 1
    fi
    lake build
    lake env lean Check.lean
    lake check --paranoid "$@"
  '';

  scripts.kota-lean-test.exec = ''
    set -e
    kota-lean-build
    KOTA_ORACLE="$DEVENV_ROOT/formal/.lake/build/bin/kota-oracle" uv run --no-sync pytest -q formal/tests "$@"
  '';

  enterTest = ''
    kota-test
  '';
}
