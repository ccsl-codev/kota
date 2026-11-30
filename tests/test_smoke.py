from kota.cli import main


def test_version(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == "0.1.0"


def test_pseudonym_key_init_refuses_overwrite(tmp_path, capsys):
    path = tmp_path / "pseudonym.key"
    assert main(["pseudonym-key", "init", "--path", str(path)]) == 0
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    before = path.read_text()
    assert main(["pseudonym-key", "init", "--path", str(path)]) == 1
    assert path.read_text() == before
    assert "refusing to overwrite" in capsys.readouterr().err
