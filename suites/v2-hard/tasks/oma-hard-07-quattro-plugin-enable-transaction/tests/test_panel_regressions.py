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

def test_absent_profile_compiles_as_empty_bar(tmp_path):
    sections = ["left","centerBegin","center","centerEnd","tray","right"]
    with Panel(tmp_path) as panel:
        compiled = panel.request("compile")
        assert list(compiled) == sections
        assert all(compiled[name] == [] for name in sections)
        with pytest.raises(ValueError):
            panel.request("enable", id="missing")
    assert not (tmp_path/"shell.json").exists()

def test_catalog_id_must_match_manifest(tmp_path):
    import json
    folder = tmp_path/"catalog-item"
    folder.mkdir()
    (folder/"manifest.json").write_text(json.dumps({"id":"other","kinds":["service"]}))
    (tmp_path/"plugins.json").write_text(json.dumps({"wanted":"catalog-item"}))
    with Panel(tmp_path) as panel:
        with pytest.raises(ValueError):
            panel.request("enable", id="wanted")
