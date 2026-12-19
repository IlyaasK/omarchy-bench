from raster import encode, decode, paeth
from storage import publish
import pytest


@pytest.mark.parametrize("fmt", ["ppm", "png"])
def test_solid_roundtrip(fmt):
    rgb = b"\x00\x12\xff" * 4
    assert decode(encode(2, 2, rgb, fmt)) == (2, 2, rgb)


def test_first_name(tmp_path):
    assert publish(tmp_path, "png", b"fake").name == "capture-000001.png"


def test_invalid_image():
    with pytest.raises(ValueError):
        decode(b"wrong")


from preset import selection, request, desktop


def test_drag_direction():
    assert selection((3, 4), (-2, 1)) == (-2, 1, 5, 3)
    with pytest.raises(ValueError):
        selection((0, 0), (0, 1))


def test_desktop_bounding_box(tmp_path):
    p = tmp_path / "rgb"
    p.write_bytes(encode(6, 3, b"x" * 54, "ppm"))
    monitors = [
        dict(image=str(p), x=-4, y=0, scale=1.5),
        dict(image=str(p), x=0, y=-2, scale=1),
    ]
    assert desktop(monitors) == (-4, -2, 10, 4)


def test_preset_requires_routes():
    with pytest.raises(ValueError):
        request({}, [0, 0, 1, 1])
