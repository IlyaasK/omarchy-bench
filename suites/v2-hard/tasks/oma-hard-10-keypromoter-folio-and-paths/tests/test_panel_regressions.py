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

def test_plain_application_and_similar_name(tmp_path):
    import json
    (tmp_path/"session.json").write_text(json.dumps({"home":"/home/omarchy"}))
    data = [{"id":"notes","chord":["Super+N"],"argv":["notes","--new"]}]
    (tmp_path/"bindings.json").write_text(json.dumps(data))
    with Panel(tmp_path) as panel:
        assert panel.request("hint", argv=["notes","--new"])["matches"] == ["notes"]
        assert panel.request("hint", argv=["notes-new"])["matches"] == []
        assert panel.request("stats") == {}
