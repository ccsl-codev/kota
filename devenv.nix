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

  enterTest = ''
    kota-test
  '';
}
