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

def test_external_invalid_patch_keeps_document(tmp_path):
    import json
    cfg = {"scale":1,"widgets":["clock"],"appearance":{"clock":"24h"}}
    path = tmp_path/"shell.json"
    path.write_text(json.dumps(cfg))
    with Panel(tmp_path) as panel:
        with pytest.raises(ValueError):
            panel.request("patch", fields={"widgets":"clock"})
    assert json.loads(path.read_bytes()) == cfg
