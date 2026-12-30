"""行番号を覚えておける YAML の読み込み。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

import yaml


@dataclass
class YamlFile:
    path: Path
    data: Any
    root: yaml.Node | None

    def line_of(self, keys: Sequence[str | int]) -> int | None:
        """keys でたどった場所の行番号（1から）。たどれない所はその手前の行。"""
        node = self.root
        if node is None:
            return None
        line = node.start_mark.line + 1
        for key in keys:
            child = None
            if isinstance(node, yaml.MappingNode):
                for k, v in node.value:
                    if str(k.value) == str(key):
                        child = v
                        line = k.start_mark.line + 1
                        break
            elif isinstance(node, yaml.SequenceNode) and isinstance(key, int):
                if 0 <= key < len(node.value):
                    child = node.value[key]
                    line = child.start_mark.line + 1
            if child is None:
                break
            node = child
        return line


_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def load_yaml(source: str | IO[str]) -> Any:
    """安全な読み手を使い、構文エラーの行・抜粋・文言は従来の読み手に任せる。"""
    try:
        return yaml.load(source, Loader=_LOADER)
    except yaml.YAMLError:
        if _LOADER is yaml.SafeLoader:
            raise
        if not isinstance(source, str):
            source.seek(0)
        return yaml.safe_load(source)


def read_yaml(path: Path) -> YamlFile:
    text = path.read_text(encoding="utf-8")
    data = load_yaml(text)
    # 値の構築でマージキーが展開されるため、行番号用の木は別に残す。
    try:
        root = yaml.compose(text, Loader=_LOADER)
    except yaml.YAMLError:
        if _LOADER is yaml.SafeLoader:
            raise
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    return YamlFile(path=path, data=data, root=root)
