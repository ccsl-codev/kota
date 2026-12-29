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

  enterTest = ''
    kota-test
  '';
}
