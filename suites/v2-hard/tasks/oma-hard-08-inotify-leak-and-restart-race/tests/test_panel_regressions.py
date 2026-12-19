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

def test_empty_generation_ready_after_debounce(tmp_path):
    with Panel(tmp_path) as panel:
        assert panel.request("tick", now=0)["phase"] == "idle"
        assert panel.request("reload", now=10)["phase"] == "queued"
        assert panel.request("tick", now=59)["generation"] == 0
        assert panel.request("tick", now=60) == {
            "generation":1, "phase":"ready", "ready":[]
        }
