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

def test_named_desktop_still_uses_normal_id(tmp_path):
    event = {"seq":1, "kind":"workspaces", "items":[{"id":7,"name":"research"}]}
    with Panel(tmp_path) as panel:
        view = panel.request("apply", events=[event])
        assert view["workspaces"] == ["7"]
    with Panel(tmp_path) as reconnect:
        assert reconnect.request("view") == view
