from grudgekeep.cli import main


def test_main_reports_no_commands(capsys):
    assert main() == 2
    assert "no commands" in capsys.readouterr().err
