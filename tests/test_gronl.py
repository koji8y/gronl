import gzip
import json
import re
import shutil
import subprocess

import pytest

from gronl.cli import main
from gronl.flatten import flatten, is_identifier, loads


def lines(value, path="json", **kw):
    return list(flatten(loads(json.dumps(value, ensure_ascii=False)), path, **kw))


# --- 往復テスト用の簡単な ungron ---------------------------------------------

_TOKEN = re.compile(r'\.([^.\[\s]+)|\[(\d+)\]|\[("(?:[^"\\]|\\.)*")\]')


def ungron(stmts, root="json"):
    holder = {}
    for stmt in stmts:
        assert stmt.startswith(root) and stmt.endswith(";")
        pos, keys = len(root), []
        while m := _TOKEN.match(stmt, pos):
            keys.append(m[1] or (int(m[2]) if m[2] else json.loads(m[3])))
            pos = m.end()
        assert stmt[pos:pos + 3] == " = "
        value = json.loads(stmt[pos + 3:-1])
        node, key = holder, "root"
        for k in keys:
            node = node[key]
            key = k
        if isinstance(node, list):
            assert key == len(node)
            node.append(value)
        else:
            node[key] = value
    return holder["root"]


SAMPLES = [
    {},
    [],
    {"a": {"b": 1}, "a.b": 2, "a-b": [], "x/y": None, "0k": True, "日本": "語"},
    {"text": 'say "hi"\nline2\ttab\u0000 ', "nested": [[1, [2, {}]], {"": ""}]},
    {"class": 1, "$ok": 2, "_x9": 3, "my var": [1.5, -0.0, 10]},
    "scalar",
    42,
]


@pytest.mark.parametrize("value", SAMPLES)
def test_roundtrip(value):
    stmts = lines(value)
    assert all("\n" not in s for s in stmts)
    assert ungron(stmts) == value


# --- 展開の規則 ---------------------------------------------------------------

def test_basic_and_sorted():
    assert lines({"b": 1, "a": {"c": [True, None]}}) == [
        "json = {};",
        "json.a = {};",
        "json.a.c = [];",
        "json.a.c[0] = true;",
        "json.a.c[1] = null;",
        "json.b = 1;",
    ]


def test_no_sort_keeps_order():
    assert lines({"b": 1, "a": 2}, sort_keys=False) == ["json = {};", "json.b = 1;", "json.a = 2;"]


@pytest.mark.parametrize("key,ok", [
    ("abc", True), ("_a", True), ("$a", True), ("a1", True), ("日本", True),
    ("", False), ("1a", False), ("a.b", False), ("a-b", False), ("a b", False),
    ("x/y", False), ("class", False), ("null", False),
])
def test_identifier(key, ok):
    assert is_identifier(key) is ok


def test_bracket_keys_are_escaped():
    assert lines({'a"b': 1, "a.b": 2}) == ['json = {};', 'json["a\\"b"] = 1;', 'json["a.b"] = 2;']


def test_strings_escaped_but_unicode_kept():
    assert lines({"s": "改行\n\"q\""}) == ["json = {};", 'json.s = "改行\\n\\"q\\"";']


def test_numbers_keep_original_text():
    stmts = list(flatten(loads('[1.0, 1e400, -0, 12345678901234567890, 1E-5]')))
    assert stmts[1:] == [
        "json[0] = 1.0;", "json[1] = 1e400;", "json[2] = -0;",
        "json[3] = 12345678901234567890;", "json[4] = 1E-5;",
    ]


def test_max_string():
    assert lines({"s": "abcdef", "t": "ab"}, max_string=2) == [
        "json = {};", 'json.s = "ab…(+4 chars)";', 'json.t = "ab";',
    ]


# --- CLI ----------------------------------------------------------------------

def run_cli(capsys, *argv):
    status = main(list(argv))
    out, err = capsys.readouterr()
    return status, out.splitlines(), err


@pytest.fixture
def jsonl(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"a":1}\n\n{"b":[2]}\n{broken\n"s"\n', encoding="utf-8")
    return p


def test_cli_numbering_skips_blank_and_consumes_invalid(capsys, jsonl):
    status, out, err = run_cli(capsys, str(jsonl))
    assert status == 0
    assert out == [
        "json = [];",
        "json[0] = {};", "json[0].a = 1;",
        "json[1] = {};", "json[1].b = [];", "json[1].b[0] = 2;",
        'json[3] = "s";',
    ]
    assert f"{jsonl}:4: invalid JSON" in err


def test_cli_strict(capsys, jsonl):
    status, out, err = run_cli(capsys, "--strict", str(jsonl))
    assert status == 1
    assert out[-1] == "json[1].b[0] = 2;"
    assert "invalid JSON" in err


def test_cli_range_and_prefix(capsys, jsonl):
    _, out, _ = run_cli(capsys, "-r", "1:3", "--prefix", "r", "--no-header", str(jsonl))
    assert out == ["r[1] = {};", "r[1].b = [];", "r[1].b[0] = 2;"]
    _, out, _ = run_cli(capsys, "-r", "3", "--no-header", str(jsonl))
    assert out == ['json[3] = "s";']


def test_cli_multiple_files_continue_numbering(capsys, tmp_path):
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl.gz"
    a.write_text("1\n2\n")
    with gzip.open(b, "wt") as f:
        f.write("3\n")
    _, out, _ = run_cli(capsys, str(a), str(b))
    assert out == ["json = [];", "json[0] = 1;", "json[1] = 2;", "json[2] = 3;"]
    _, out, _ = run_cli(capsys, "--per-file", str(a), str(b))
    qa, qb = json.dumps(str(a)), json.dumps(str(b))
    assert out == [
        "json = {};",
        f"json[{qa}] = [];", f"json[{qa}][0] = 1;", f"json[{qa}][1] = 2;",
        f"json[{qb}] = [];", f"json[{qb}][0] = 3;",
    ]


def test_cli_missing_file(capsys, tmp_path, jsonl):
    status, out, err = run_cli(capsys, str(tmp_path / "nope.jsonl"), str(jsonl))
    assert status == 2
    assert "nope.jsonl" in err
    assert "json[0].a = 1;" in out


def test_cli_bom(capsys, tmp_path):
    p = tmp_path / "bom.jsonl"
    p.write_bytes("﻿{\"a\":1}\n".encode())
    status, out, _ = run_cli(capsys, str(p))
    assert (status, out) == (0, ["json = [];", "json[0] = {};", "json[0].a = 1;"])


# --- 本家 (Go 版) gron との互換 -----------------------------------------------

def _go_gron():
    exe = shutil.which("gron")
    if not exe:
        return None
    r = subprocess.run([exe, "--version"], capture_output=True, text=True)
    return exe if "gron version" in r.stdout + r.stderr else None  # Python 版 gron は除外


@pytest.mark.skipif(_go_gron() is None, reason="Go 版 gron が見つからない")
def test_compat_with_go_gron(tmp_path, capsys):
    p = tmp_path / "c.jsonl"
    p.write_text("\n".join(json.dumps(v, ensure_ascii=False) for v in SAMPLES[:5]) + "\n")
    expected = subprocess.run([_go_gron(), "-s", "-m", str(p)],
                              capture_output=True, text=True, check=True).stdout.splitlines()
    _, out, _ = run_cli(capsys, str(p))
    assert out == expected
