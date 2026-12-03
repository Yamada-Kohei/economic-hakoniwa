"""地図の SVG の絵をまとめて返す口（api/sprites/<テーマ>。docs/map-art.md「描画の重さ」）。

絵は 1 枚ずつのファイルのまま直し、まとめた 1 本はサーバーがファイルから作る
（12-04 本人「ファイルまとめたら管理しにくいんじゃない」）。
"""

from __future__ import annotations

import json

import pytest
import yaml
from django.conf import settings
from django.urls import reverse

THEME = settings.BASE_DIR / "server" / "static" / "themes" / "default"


def test_bundle_holds_every_svg_sprite_as_in_the_files(client):
    response = client.get(reverse("api_sprite_bundle", args=["default"]))
    assert response.status_code == 200
    bundle = json.loads(response.content)["sprites"]
    with (THEME / "theme.yaml").open(encoding="utf-8") as fh:
        sprites = yaml.safe_load(fh)["sprites"]
    svgs = {
        key: spec["file"] if isinstance(spec, dict) else spec
        for key, spec in sprites.items()
        if (spec["file"] if isinstance(spec, dict) else spec).endswith(".svg")
    }
    assert set(bundle) == set(svgs)
    key, file = next(iter(svgs.items()))
    assert bundle[key] == (THEME / file).read_text(encoding="utf-8")


def test_bundle_is_cached_only_for_the_current_version(client, settings):
    settings.HAKONIWA_VERSION = "abc123"
    settings.DEBUG = False
    url = reverse("api_sprite_bundle", args=["default"])
    assert "immutable" in client.get(f"{url}?v=abc123")["Cache-Control"]
    assert client.get(f"{url}?v=old")["Cache-Control"] == "no-cache"
    # 開発中は絵を直したらすぐ出るよう、ブラウザに置かせない
    settings.DEBUG = True
    assert client.get(f"{url}?v=abc123")["Cache-Control"] == "no-cache"


def test_unknown_theme_is_not_found(client):
    assert client.get(reverse("api_sprite_bundle", args=["nothing"])).status_code == 404
    assert client.get("/api/sprites/..%2Fsecret").status_code == 404


@pytest.mark.django_db
def test_defs_points_to_the_bundle(client):
    theme = client.get(reverse("api_defs")).json()["theme"]
    assert theme["bundle"].startswith(reverse("api_sprite_bundle", args=["default"]))
