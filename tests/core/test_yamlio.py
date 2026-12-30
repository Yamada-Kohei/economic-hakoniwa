"""定義の読み込みを速い読み手と従来の読み手の両方で確かめる。"""

from __future__ import annotations

import pytest
import yaml

from hakoniwa_core.defs import yamlio


@pytest.mark.parametrize("loader", [yamlio._LOADER, yaml.SafeLoader], ids=["default", "python"])
def test_yaml_data_and_lines(tmp_path, monkeypatch, loader):
    monkeypatch.setattr(yamlio, "_LOADER", loader)
    path = tmp_path / "pack.yaml"
    text = "defaults: &base\n  count: 2\nitems:\n  - <<: *base\n    name: 島\n  - {}\n"
    path.write_text(text, encoding="utf-8")
    doc = yamlio.read_yaml(path)
    assert doc.data == yaml.safe_load(text)
    assert doc.line_of([]) == 1
    assert doc.line_of(["items", 0, "name"]) == 5
    assert doc.line_of(["items", 0, "count"]) == 4
    assert doc.line_of(["items", 1]) == 6
    assert doc.line_of(["items", 2]) == 3
    path.write_text("", encoding="utf-8")
    empty = yamlio.read_yaml(path)
    assert empty.data is None and empty.line_of([]) is None


@pytest.mark.parametrize("text", ["a: [1,\n", "a: *unknown", "a: !unknown 1", "a: 1\n---\nb: 2"])
def test_yaml_error_matches_safe_loader(tmp_path, text):
    path = tmp_path / "invalid.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(yaml.YAMLError) as expected:
        yaml.safe_load(text)
    with pytest.raises(type(expected.value)) as actual:
        yamlio.read_yaml(path)
    assert str(actual.value) == str(expected.value)
    with path.open(encoding="utf-8") as stream, pytest.raises(yaml.YAMLError) as expected:
        yaml.safe_load(stream)
    with path.open(encoding="utf-8") as stream, pytest.raises(type(expected.value)) as actual:
        yamlio.load_yaml(stream)
    assert str(actual.value) == str(expected.value)
