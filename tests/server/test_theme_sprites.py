"""マップの絵（テーマの sprites）の検査。決まりは docs/map-art.md にあります。

絵を足す PR（Codex などに任せたものを含む）で、ファイルの置き忘れ・名前の誤り・危ない SVG・
出典の書き忘れを CI で見つけるためのものです。絵の出来の良し悪しはここでは見ません。
"""

from __future__ import annotations

import functools
import itertools
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from django.conf import settings

from hakoniwa_core import stops
from hakoniwa_core.config import load_config
from hakoniwa_core.defs import load_defs
from hakoniwa_core.facilities import max_size

THEMES = settings.BASE_DIR / "server" / "static" / "themes"
THIRD_PARTY = settings.BASE_DIR / "THIRD_PARTY.md"
MAX_BYTES = 100_000
FORMATS = {".svg", ".png", ".webp"}
SVG_FORBIDDEN = {"script", "foreignObject", "iframe", "audio", "video"}


def _themes() -> list[Path]:
    return sorted(p for p in THEMES.iterdir() if (p / "theme.yaml").exists())


def _load(theme_dir: Path) -> dict:
    with (theme_dir / "theme.yaml").open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _entries(theme: dict, field: str = "sprites") -> dict[str, dict]:
    return {
        key: spec if isinstance(spec, dict) else {"file": spec}
        for key, spec in (theme.get(field) or {}).items()
    }


def _capital_combos() -> set[str]:
    """首都の建物の組み合わせ（軸ごとに体制の建物を 1 つずつ、軸の順に "-" でつなぐ）。"""
    d = _defs()
    per_axis = [
        sorted(
            {
                r["capital_building"]
                for r in d.regimes.values()
                if r["axis"] == axis and r.get("capital_building")
            }
        )
        for axis in d.regime_axes()
    ]
    return {"-".join(combo) for combo in itertools.product(*[b for b in per_axis if b])}


# 定義に施設や財を足す切り替え（定義の requires_setting）。既定が切の施設も、入にする前に絵を
# 置くので、絵の名前は入の定義で見る（企業向けサービスのサービス事業所。設計書 17。鉄くずの
# 回収業者・電炉と銅くず。設計書 5 の FM-88）
GATED_SWITCHES = ("producer_services.enabled", "recycling.enabled", "population.health.enabled")


@functools.cache
def _defs():
    """定義データ（GATED_SWITCHES を入にしたもの）。

    server.game.get_game は DB の世界から倍を読むので使わない（DB のない試験で、ほかの試験が
    先に読み込んでいたかどうかで結果が変わっていた）。絵の名前は倍によらない。
    """
    config = load_config(settings.HAKONIWA_GAME_CONFIG)
    for name in GATED_SWITCHES:
        *path, key = name.split(".")
        section = config.raw
        for part in path:
            section = section[part]
        section[key] = True
    return load_defs(config)


def _allowed_keys(theme: dict | None = None) -> set[str]:
    d = _defs()
    # 工事中の絵を施設の種類で分ける（theme.yaml の construction_looks）。名前は施設であること
    construction_looks = (theme or {}).get("construction_looks") or {}
    for fid in construction_looks:
        assert fid in d.facilities, f"construction_looks の {fid}: 施設ではありません"
    sprites = {f.get("sprite", fid) for fid, f in d.facilities.items() if not f.get("tileless")}
    coastal = {f.get("sprite", fid) for fid, f in d.facilities.items() if f.get("coastal")}
    # 段階のある施設（農場。FM-50）は段階 1 からの絵 facility/<名>@g<段階>
    grades = {
        fid: ["", *(f"@g{n}" for n in range(1, len(f.get("grade_steps", ())) + 1))]
        for fid, f in d.facilities.items()
    }
    graded = {
        f"facility/{d.facilities[fid].get('sprite', fid)}{g}"
        for fid, gs in grades.items()
        for g in gs[1:]
    }
    # 建て増しできる施設は規模の段の絵 facility/<名>@s2〜（size_tiers の数 + 1 段まで）
    tiers = range(2, len((theme or {}).get("size_tiers") or []) + 2)
    sizes = {
        fid: ["", *(f"@s{t}" for t in tiers)]
        for fid, f in d.facilities.items()
        if max_size(d, fid) > 1
    }
    sized = {
        f"facility/{d.facilities[fid].get('sprite', fid)}{s}"
        for fid, ss in sizes.items()
        for s in ss[1:]
    }
    # 作り方で分ける絵（theme.yaml の sprite_looks）は facility/<名>+<財>
    # （段階・規模の段のある施設は @g<段階>・@s<段> も）。
    # 財はその施設のどれかの作り方の産出か投入にあること
    looks = set()
    for fid, goods in ((theme or {}).get("sprite_looks") or {}).items():
        used = {
            g for r in d.facilities[fid]["recipes"].values() for g in (*r["outputs"], *r["inputs"])
        }
        for good in goods:
            assert good in used, f"sprite_looks の {fid} の {good}: どの作り方にも出てきません"
            looks |= {
                f"facility/{d.facilities[fid].get('sprite', fid)}+{good}{g}{s}"
                for g in grades[fid]
                for s in sizes.get(fid, [""])
            }
    base = (
        {f"terrain/{t}" for t in d.terrain}
        # 地形の差分絵（docs/map-art.md）: terrain/<地形>@v<番号>、番号は 2 から @v3 まで
        | {f"terrain/{t}@v{v}" for t in d.terrain for v in (2, 3)}
        | {f"facility/{s}" for s in sprites}
        | {f"facility/{s}@{side}" for s in coastal for side in ("sw", "ne", "nw")}
        # 海沿いの施設の規模段は向きと組み合わせる（facility/<名>@sw@s3。
        # 海が右下の向きは sized の facility/<名>@s<段> がそのまま段絵になる）
        | {
            f"facility/{s}@{side}@s{t}"
            for s in coastal
            for side in ("sw", "ne", "nw")
            for t in tiers
        }
        | graded
        | looks
        | sized
        | {f"capital/{s}" for s in sprites}
        | {f"capital/{c}" for c in _capital_combos()}
        | {f"housing/{s}" for s in d.settlements}
        | {"construction"}
        | {f"construction@{look}" for look in construction_looks.values()}
        | {
            "overlay/trench_back",
            "overlay/trench_front",
            "overlay/occupied",
            "overlay/contaminated",
            "overlay/zone_industrial",  # 区域の指定（何も建っていないマス）
            "overlay/zone_office",
            "overlay/zone_commercial",
            "overlay/pylon",  # 送電の鉄塔（腕木が x の向き）。建物のないマスの送電線
            "overlay/pylon@y",  # 同じく腕木が y の向き
            "unit/rebels",  # 反乱軍（部隊の一覧に入らない。4-4）
        }
        # 止まった施設の印（12-05 案 1「朱の丸札」）: 理由の組ごと。準備中は印を出さない
        | {f"overlay/stop_{g}" for g in stops.GROUPS if g != stops.G_STARTING}
        | {f"unit/{a}" for a, spec in d.army.items() if spec["arm"] == "land"}
        | {f"fleet/{a}" for a, spec in d.army.items() if spec["arm"] == "sea"}
        | {"ship/merchant"}  # 島の俯瞰図に停泊させる商船（案6）
        | {f"ship/{a}" for a, spec in d.army.items() if spec["arm"] == "sea"}  # 同じく艦隊（W-100）
    )
    # 体制で替える絵（theme.yaml の regime_looks。計画経済の商社 facility/trading=planned）。
    # 印の後ろには元の名前と同じ印（@g・@向き・@s）を付けられる
    regimed = set()
    for name, regimes in ((theme or {}).get("regime_looks") or {}).items():
        assert f"facility/{name}" in base, f"regime_looks の {name}: 施設の絵の名前ではありません"
        for rid in regimes:
            assert rid in d.regimes, f"regime_looks の {name} の {rid}: 体制ではありません"
            regimed |= {
                f"facility/{name}={rid}{key[len(f'facility/{name}') :]}"
                for key in base
                if key == f"facility/{name}" or key.startswith(f"facility/{name}@")
            }
    base |= regimed
    # 複数パターンの絵（theme.yaml の sprite_variants。印の付かない名前 → パターンの数）は ~2 から
    # ~<数> まで。パターンの印の後ろにも元の名前と同じ印（@g・@向き・@s）を付けられる
    variants = set()
    for key, count in ((theme or {}).get("sprite_variants") or {}).items():
        assert key in base, f"sprite_variants の {key}: 使える名前ではありません"
        assert isinstance(count, int) and count >= 2, f"sprite_variants の {key}: 数は 2 以上の整数"
        variants |= {
            f"{key}~{k}{other[len(key) :]}"
            for k in range(2, count + 1)
            for other in base
            if other == key or other.startswith(f"{key}@")
        }
    return base | variants


def _length(value: str | None) -> float | None:
    """SVG の width / height。単位なしか px だけを認める。"""
    if value is None:
        return None
    m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(px)?\s*", value)
    return float(m.group(1)) if m else None


def _image_size(path: Path) -> tuple[float, float]:
    if path.suffix == ".svg":
        root = ET.parse(path).getroot()
        w, h = _length(root.get("width")), _length(root.get("height"))
        assert w and h, f"{path.name}: SVG に数値の width と height を書いてください"
        return w, h
    data = path.read_bytes()
    if path.suffix == ".png":
        assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name}: PNG ではありません"
        return struct.unpack(">II", data[16:24])
    assert data[:4] == b"RIFF" and data[8:12] == b"WEBP", f"{path.name}: WebP ではありません"
    pytest.skip("WebP の大きさは調べていません")


def _check_svg(path: Path) -> None:
    root = ET.parse(path).getroot()
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        assert tag not in SVG_FORBIDDEN, f"{path.name}: <{tag}> は使えません"
        for name, value in el.attrib.items():
            attr = name.rsplit("}", 1)[-1]
            assert not attr.lower().startswith("on"), f"{path.name}: {attr} 属性は使えません"
            if attr == "href":
                assert value.startswith(("#", "data:image/")), (
                    f"{path.name}: 外のファイルを参照しないでください（{value[:40]}）"
                )
    text = path.read_text(encoding="utf-8")
    assert "@import" not in text and "url(http" not in text, f"{path.name}: 外の参照があります"


@pytest.mark.parametrize("theme_dir", _themes(), ids=lambda p: p.name)
def test_sprite_entries(theme_dir: Path) -> None:
    theme = _load(theme_dir)
    entries = _entries(theme)
    # 使う施設や描く仕組みがまだ入っていない絵（先に置いたもの）。名前の一覧との照合だけ省く
    pending = _entries(theme, "pending_sprites")
    assert not entries.keys() & pending.keys(), "sprites と pending_sprites に同じ名前があります"
    allowed = _allowed_keys(theme)
    third_party = THIRD_PARTY.read_text(encoding="utf-8")
    for key, spec in {**entries, **pending}.items():
        scale = spec.get("scale", theme.get("sprite_scale", 1))
        if key not in pending:
            assert key in allowed, f"{key}: 使える名前ではありません（docs/map-art.md の一覧）"
        path = (theme_dir / spec["file"]).resolve()
        assert path.is_relative_to(theme_dir.resolve()), f"{key}: テーマのフォルダの外です"
        assert path.exists(), f"{key}: {spec['file']} がありません"
        assert path.suffix in FORMATS, f"{key}: 形式は {sorted(FORMATS)} のどれかにしてください"
        assert path.stat().st_size <= MAX_BYTES, f"{key}: {MAX_BYTES} バイト以下にしてください"
        if path.suffix == ".svg":
            _check_svg(path)
        w, h = (v * scale for v in _image_size(path))
        if key.startswith("terrain/") and "anchor" not in spec:
            assert w == theme["tile_width"], f"{key}: 地形の絵の幅はマスの幅にしてください"
        assert w <= theme["tile_width"] * 2, f"{key}: 幅が広すぎます"
        if "anchor" in spec:
            ax, ay = (v * scale for v in spec["anchor"])
            assert 0 <= ax <= w and 0 <= ay <= h, f"{key}: 基準点が絵の外にあります"
        # ファイルそのものか、それを含むテーマの中のフォルダが THIRD_PARTY.md に載っていること
        names = [path, *(p for p in path.parents if p.is_relative_to(theme_dir.resolve()))]
        rels = [p.relative_to(settings.BASE_DIR.resolve()).as_posix() for p in names]
        assert any(r in third_party for r in rels), (
            f"{key}: THIRD_PARTY.md に {rels[0]}（かそのフォルダ）の出典とライセンスがありません"
        )


@pytest.mark.parametrize("theme_dir", _themes(), ids=lambda p: p.name)
def test_no_unlisted_sprite_files(theme_dir: Path) -> None:
    """テーマのフォルダに置いた絵は、どれも theme.yaml の sprites から使われていること。"""
    theme = _load(theme_dir)
    specs = [*_entries(theme).values(), *_entries(theme, "pending_sprites").values()]
    listed = {(theme_dir / s["file"]).resolve() for s in specs}
    for path in theme_dir.rglob("*"):
        if path.suffix in FORMATS:
            assert path.resolve() in listed, f"{path.name}: theme.yaml の sprites に載っていません"


@pytest.mark.parametrize("theme_dir", _themes(), ids=lambda p: p.name)
def test_sprite_variants_are_complete(theme_dir: Path) -> None:
    """複数パターンの絵（sprite_variants）がそろっていること（docs/map-art.md「複数パターン」）。

    パターン 2〜数の絵が全部あり、名前のままの絵に規模・段階・向きの絵（@s3 など）があれば、
    どのパターンにも同じ印の絵があること。足りないと、規模が上がった時に別の建物に見える
    （12-04 本人「建設時にパターンが決まる。あとから勝手に変わったりしない」）。
    """
    theme = _load(theme_dir)
    listed = set(_entries(theme)) | set(_entries(theme, "pending_sprites"))
    active = set(_entries(theme))
    for key, count in (theme.get("sprite_variants") or {}).items():
        marks = [k[len(key) :] for k in active if k.startswith(f"{key}@")]
        for n in range(2, count + 1):
            assert f"{key}~{n}" in active, f"{key}~{n}: パターン {n} の絵が sprites にありません"
            for mark in marks:
                assert f"{key}~{n}{mark}" in listed, (
                    f"{key}~{n}{mark}: {key}{mark} があるので、パターン {n} にも同じ絵が要ります"
                )


@pytest.mark.parametrize("theme_dir", _themes(), ids=lambda p: p.name)
def test_flag_anchor_on_every_look(theme_dir: Path) -> None:
    """国旗を立てる施設（絵に flag_anchor がある。docs/map-art.md「施設の国旗」）は、
    規模・パターン・段階・向きで替わる絵のどれにも flag_anchor があり、その位置が絵の中にあること。

    書き忘れると、兵舎の規模が上がった時やパターン違いの絵で旗が消えてしまう
    （12-04 本人「兵舎：その国の旗を立てる」）。
    """
    theme = _load(theme_dir)
    entries = _entries(theme)
    scale_of = theme.get("sprite_scale", 1)
    for key, spec in entries.items():
        if "flag_anchor" not in spec:
            continue
        w, h = (v * spec.get("scale", scale_of) for v in _image_size(theme_dir / spec["file"]))
        x, y = (v * spec.get("scale", scale_of) for v in spec["flag_anchor"])
        assert 0 <= x <= w and 0 <= y <= h, f"{key}: flag_anchor が絵の外にあります"
        if not key.startswith("facility/") or re.search(r"[+=~@]", key):
            continue
        for other, other_spec in entries.items():
            rest = other[len(key) :] if other.startswith(key) else None
            if rest and rest[0] in "+=~@":
                assert "flag_anchor" in other_spec, (
                    f"{other}: {key} に国旗の位置があるので、この絵にも flag_anchor が要ります"
                )


@pytest.mark.parametrize("theme_dir", _themes(), ids=lambda p: p.name)
def test_no_tilde_in_sprite_file_names(theme_dir: Path) -> None:
    """絵のファイル名に ~ を使わない（パターンの印 ~2 はファイル名では -v2。docs/map-art.md）。

    Windows はファイルに短い名前（8.3 形式。school@s3.svg → SCHOOL~2.SVG）を付けるので、
    school~2.svg のような名前は先に置いたファイルの短い名前とぶつかり、Steam 版の包みを広げると
    絵が欠ける（12-04 に起きた）。
    """
    tilde = [p.relative_to(theme_dir).as_posix() for p in theme_dir.rglob("*") if "~" in p.name]
    assert not tilde, f"ファイル名に ~ があります（-v にしてください）: {tilde}"
