"""Shop page: every item shows by name with an icon (sprite file when present, else a coloured tile)."""
import pytest  # noqa: F401
from mcbot import web as mcweb
from .test_cities_feed import store, webview, web_post, web_get, NOW  # noqa: F401


def test_item_cells_show_an_icon_and_the_name(store):
    assert web_post(body=webview()) == 200
    html = web_get()[1]
    assert '<span class="item-cell"><span class="ico"' in html and ">Diamond</span>" in html


def test_a_sprite_file_is_used_when_it_exists(store, monkeypatch, tmp_path):
    (tmp_path / "diamond.png").write_bytes(b"PNG")
    monkeypatch.setattr(mcweb, "_ITEM_ICON_DIR", tmp_path)
    assert web_post(body=webview()) == 200
    html = web_get()[1]
    assert 'src="/static/items/diamond.png"' in html
