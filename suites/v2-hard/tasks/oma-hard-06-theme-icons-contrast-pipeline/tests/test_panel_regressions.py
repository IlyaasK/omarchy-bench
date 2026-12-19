from pathlib import Path
import runpy, pytest
Panel = runpy.run_path(str(Path(__file__).with_name("panel_fixture.py")))["Panel"]

def test_protocol_version(tmp_path):
    with Panel(tmp_path) as panel:
        assert panel.request("ping") == {"protocol": 1}

def test_error_does_not_close_panel(tmp_path):
    with Panel(tmp_path) as panel:
        with pytest.raises(ValueError):
            panel.request("operation-that-does-not-exist")
        assert panel.request("ping")["protocol"] == 1

def test_bad_row_flag_does_not_open_theme_store(tmp_path):
    with Panel(tmp_path) as panel:
        with pytest.raises(ValueError):
            panel.request("render", theme="base", icon="home", selected="false")
    assert not (tmp_path/"icons.json").exists()
