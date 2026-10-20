"""JSON の値を gron 形式の代入文 (`path = value;`) に展開する。"""

import json
from collections.abc import Iterator
from typing import Any

# JavaScript の予約語。識別子の形でもドット記法にはできない。
_RESERVED = frozenset(
    """
    break case catch class const continue debugger default delete do else enum
    export extends false finally for function if implements import in
    instanceof interface let new null package private protected public return
    static super switch this throw true try typeof var void while with yield
    """.split()
)


class Number(str):
    """入力に書かれていたままの数値の表記 (`1.0`, `1e400` などを変えずに出すため)。"""


def loads(text: str | bytes) -> Any:
    """数値を元の表記のまま Number として読む json.loads。"""
    return json.loads(text, parse_int=Number, parse_float=Number, parse_constant=Number)


def is_identifier(key: str) -> bool:
    """`.key` と書けるキーか (JavaScript の識別子の形で、予約語でない)。"""
    if not key or key in _RESERVED:
        return False
    first = key[0]
    if not (first.isalpha() or first in "_$"):
        return False
    return all(c.isalnum() or c in "_$" for c in key[1:])


def quote(s: str) -> str:
    """JSON の文字列リテラル。改行や制御文字はエスケープし、日本語などはそのまま。"""
    return json.dumps(s, ensure_ascii=False)


def key_path(path: str, key: str) -> str:
    return f"{path}.{key}" if is_identifier(key) else f"{path}[{quote(key)}]"


def flatten(
    value: Any,
    path: str = "json",
    *,
    sort_keys: bool = True,
    max_string: int | None = None,
) -> Iterator[str]:
    """value を `path = ...;` の代入文の列に展開する (1 要素 = 出力 1 行)。"""
    if isinstance(value, dict):
        yield f"{path} = {{}};"
        items = sorted(value.items()) if sort_keys else value.items()
        for k, v in items:
            yield from flatten(v, key_path(path, k), sort_keys=sort_keys, max_string=max_string)
    elif isinstance(value, list):
        yield f"{path} = [];"
        for i, v in enumerate(value):
            yield from flatten(v, f"{path}[{i}]", sort_keys=sort_keys, max_string=max_string)
    elif isinstance(value, Number):
        yield f"{path} = {value};"
    elif isinstance(value, str):
        if max_string is not None and len(value) > max_string:
            value = f"{value[:max_string]}…(+{len(value) - max_string} chars)"
        yield f"{path} = {quote(value)};"
    elif value is None:
        yield f"{path} = null;"
    elif isinstance(value, bool):
        yield f"{path} = {'true' if value else 'false'};"
    else:
        # loads() 以外で読んだ値 (int / float) も受け付ける
        yield f"{path} = {json.dumps(value)};"
