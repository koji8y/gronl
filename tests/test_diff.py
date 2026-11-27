import gzip
import io
import itertools
import json

import pytest

from gronl.cli import main
from gronl.diff import INVALID, _matches, canonical, diff, diff_records, parse_key_path
from gronl.flatten import loads


def d(a, b, **kw):
    return list(diff(loads(json.dumps(a, ensure_ascii=False)),
                     loads(json.dumps(b, ensure_ascii=False)), **kw))


def recs(*values):
    return [(n, loads(json.dumps(v)) if v is not INVALID else INVALID) for n, v in enumerate(values)]


def dr(ra, rb, **kw):
    warnings = []
    out = list(diff_records(ra, rb, warn=warnings.append, **kw))
    return out, warnings


# --- 値の比較 -------------------------------------------------------------------

def test_same_is_empty():
    v = {"a": [1, {"b": None}], "c": "x"}
    assert d(v, v) == []


def test_scalar_change():
    assert d({"a": 1, "b": "x"}, {"a": 2, "b": "x"}) == ["-json.a = 1;", "+json.a = 2;"]


def test_scalar_type_change():
    assert d([True, None, "1"], [1, "", 1]) == [
        "-json[0] = true;", "+json[0] = 1;",
        "-json[1] = null;", '+json[1] = "";',
        '-json[2] = "1";', "+json[2] = 1;",
    ]


def test_container_type_change_prints_both_subtrees():
    assert d({"x": {"a": 1}}, {"x": [1]}) == [
        "-json.x = {};", "-json.x.a = 1;",
        "+json.x = [];", "+json.x[0] = 1;",
    ]
    assert d({"x": 1}, {"x": {}}) == ["-json.x = 1;", "+json.x = {};"]


def test_keys_only_on_one_side():
    assert d({"a": 1, "b": {"c": {"d": 2}, "e": []}}, {"a": 1, "z": 3}) == [
        "-json.b = {};",        # 部分木の根は残す
        "-json.b.c.d = 2;",     # 中の `json.b.c = {};` は省く
        "-json.b.e = [];",      # 中身が空の入れ物は残す
        "+json.z = 3;",
    ]


def test_array_tail():
    assert d({"book": [1, 2, {"t": "D"}]}, {"book": [1, 2]}) == [
        "-json.book[2] = {};", '-json.book[2].t = "D";',
    ]
    assert d([1], [1, [], [2]]) == ["+json[1] = [];", "+json[2] = [];", "+json[2][0] = 2;"]


def test_array_middle_deletion_does_not_shift():
    a = {"book": [{"t": "a"}, {"t": "b"}, {"t": "c"}, {"t": "d"}]}
    b = {"book": [{"t": "a"}, {"t": "c"}, {"t": "d"}]}
    assert d(a, b) == ["-json.book[1] = {};", '-json.book[1].t = "b";']


def test_replace_block_pairs_similar_elements():
    # 例 (1) と (2): book[2] の title だけが変わり、book[3] が無くなった
    a = {"book": [{"t": "A"}, {"t": "B"}, {"info": {"title": "X"}}, {"t": "D"}]}
    b = {"book": [{"t": "A"}, {"t": "B"}, {"info": {"title": "Y"}}]}
    assert d(a, b) == [
        '-json.book[2].info.title = "X";', '+json.book[2].info.title = "Y";',
        "-json.book[3] = {};", '-json.book[3].t = "D";',
    ]
    # 途中の削除と、その隣の変更: c と c' が組になり、b は削除になる
    a = {"book": [{"t": "a"}, {"t": "b"}, {"t": "c", "n": 1}, {"t": "d"}]}
    b = {"book": [{"t": "a"}, {"t": "c", "n": 2}, {"t": "d"}]}
    assert d(a, b) == [
        "-json.book[1] = {};", '-json.book[1].t = "b";',
        "-json.book[2].n = 1;", "+json.book[1].n = 2;",
    ]


def test_replace_block_same_length_pairs_in_order():
    assert d([{"a": 1}, {"b": 1}], [{"a": 2}, {"b": 2}]) == [
        "-json[0].a = 1;", "+json[0].a = 2;", "-json[1].b = 1;", "+json[1].b = 2;",
    ]


def test_numbers_compared_by_value():
    a = loads('[1.0, 1e2, -0, 12345678901234567890123456789012345, 0.10]')
    b = loads('[1, 100, 0, 12345678901234567890123456789012345.0, 0.1]')
    assert list(diff(a, b)) == []
    # 28 桁を超えても丸めずに比べる
    assert list(diff(loads("12345678901234567890123456789012345"),
                     loads("12345678901234567890123456789012346"))) != []


def test_exact_numbers():
    assert list(diff(loads("[1.0, 2]"), loads("[1, 2]"), exact_numbers=True)) == [
        "-json[0] = 1.0;", "+json[0] = 1;",
    ]


def test_numbers_printed_as_written():
    assert list(diff(loads('{"x": 1.50}'), loads('{"x": 2E0}'))) == ["-json.x = 1.50;", "+json.x = 2E0;"]


def test_key_order_is_ignored_and_no_sort_keeps_order():
    a, b = loads('{"b": 1, "a": 1}'), loads('{"a": 1, "b": 1}')
    assert list(diff(a, b, sort_keys=False)) == []
    a, b = loads('{"z": 1, "a": 1}'), loads('{"a": 2, "z": 2, "m": 0}')
    assert list(diff(a, b, sort_keys=False)) == [
        "-json.z = 1;", "+json.z = 2;", "-json.a = 1;", "+json.a = 2;", "+json.m = 0;",
    ]
    assert list(diff(a, b))[0] == "-json.a = 1;"


def test_max_string_truncates_display_only():
    assert d({"s": "abcdef"}, {"s": "abcxyz"}, max_string=2) == [
        '-json.s = "(+2 chars)…cd…(+2 chars)";', '+json.s = "(+2 chars)…cx…(+2 chars)";',
    ]
    # 切り詰めた表示で違いが見えるときは、普通に切り詰める
    assert d({"s": "abcdef"}, {"s": "xbcdef"}, max_string=2) == [
        '-json.s = "ab…(+4 chars)";', '+json.s = "xb…(+4 chars)";',
    ]
    assert d({"s": "ab"}, {"s": "abc"}, max_string=2) == ['-json.s = "ab";', '+json.s = "ab…(+1 chars)";']
    assert d({"s": "ab"}, {"s": "ac"}, max_string=0) == ['-json.s = "(+1 chars)…b";', '+json.s = "(+1 chars)…c";']


def test_paths_differ_per_side():
    assert list(diff({"a": 1}, {"a": 2}, "json[5]", "json[4]")) == ["-json[5].a = 1;", "+json[4].a = 2;"]


def test_lcs_limit_falls_back_to_index():
    warnings = []
    out = list(diff([1, 2, 3], [2, 3], lcs_limit=2, warn=warnings.append))
    assert out == ["-json[0] = 1;", "+json[0] = 2;", "-json[1] = 2;", "+json[1] = 3;", "-json[2] = 3;"]
    assert warnings == ["warning: json: 3 elements exceed --lcs-limit 2; aligned by index"]
    assert list(diff([1, 2, 3], [2, 3], lcs_limit=3)) == ["-json[0] = 1;"]


@pytest.mark.parametrize("a,b", [
    ("abcd", "acd"), ("abcabc", "abc"), ("aaaa", "aa"), ("abab", "baba"), ("", "abc"), ("xyz", "zyx"),
    ("abcdefgh", "abXdeYgh"), ("aabbaabb", "abab"),
])
def test_matches_is_common_subsequence(a, b):
    import difflib
    m = _matches(list(a), list(b))
    assert all(a[i] == b[j] for i, j in m)
    assert all(i1 < i2 and j1 < j2 for (i1, j1), (i2, j2) in zip(m, m[1:]))
    best = sum(blk.size for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    assert len(m) == best  # この程度の入力では difflib と同じ長さになる


def test_alternating_changes_are_fast_and_exact():
    a = [{"id": i, "n": 0} for i in range(3000)]
    b = [{"id": i, "n": i % 2} for i in range(3000) if i != 10]
    out = list(diff(a, b))
    assert out[:3] == ["-json[1].n = 0;", "+json[1].n = 1;", "-json[3].n = 0;"]
    assert "-json[10] = {};" in out
    assert len([x for x in out if x.startswith("+")]) == 1500


SAMPLES = [
    {}, [], None, 0, "", {"a": 1}, {"a": 1.0}, {"a": [1, 2]}, {"a": [2, 1]}, [{"a": 1}, {"b": 2}],
    [{"b": 2}], {"x": {"y": {"z": "w"}}}, {"x": {"y": {}}}, [[1], [1, 2], []], "日本語",
]


@pytest.mark.parametrize("a,b", list(itertools.product(SAMPLES, repeat=2)))
def test_diff_is_empty_iff_equal(a, b):
    out = d(a, b)
    assert (out == []) == (canonical(loads(json.dumps(a))) == canonical(loads(json.dumps(b))))
    assert all(line[0] in "-+" and line.endswith(";") for line in out)


# --- record の列 ----------------------------------------------------------------

def test_records_lcs_middle_deletion():
    out, _ = dr(recs({"id": "a"}, {"id": "b"}, {"id": "c", "n": 1}),
                recs({"id": "a"}, {"id": "c", "n": 2}))
    assert out == ['-json[1] = {};', '-json[1].id = "b";', "-json[2].n = 1;", "+json[1].n = 2;"]


def test_records_by_index_skips_invalid():
    out, warnings = dr(recs(1, INVALID, 3, 4), recs(1, 2, INVALID), lcs_limit=1, label_a="a.jsonl")
    assert out == ["-json[3] = 4;"]
    assert warnings == [
        "warning: json: 3 records exceed --lcs-limit 1; aligned by index",
        "json[1]: skipped (invalid JSON in a.jsonl)",
        "json[2]: skipped (invalid JSON in B)",
    ]


def test_records_lcs_ignores_invalid():
    out, warnings = dr(recs(1, INVALID, 2), recs(1, 2))
    assert (out, warnings) == ([], [])


def test_key_pairs_records_and_inserts_b_only_at_position():
    a = recs({"id": "a", "n": 1}, {"id": "b"}, {"id": "c", "n": 3})
    b = recs({"id": "new0"}, {"id": "c", "n": 30}, {"id": "new1"}, {"id": "a", "n": 1}, {"id": "new2"})
    out, warnings = dr(a, b, key="id")
    assert out == [
        '+json[0] = {};', '+json[0].id = "new0";',  # 前に組になった record が無い → 先頭
        '+json[4] = {};', '+json[4].id = "new2";',  # a の直後 (B で a の後ろにある)
        '-json[1] = {};', '-json[1].id = "b";',
        "-json[2].n = 3;", "+json[1].n = 30;",
        '+json[2] = {};', '+json[2].id = "new1";',  # c の直後
    ]
    assert warnings == []


def test_key_duplicates_get_suffix_and_pair_by_occurrence():
    a = recs({"id": "x", "v": 1}, {"id": "x", "v": 2}, {"id": "x", "v": 3})
    b = recs({"id": "x", "v": 1}, {"id": "x", "v": 20})
    out, warnings = dr(a, b, key="id", label_a="A.jsonl")
    assert out == ["-json[1].v = 2;", "+json[1].v = 20;", "-json[2] = {};", '-json[2].id = "x";', "-json[2].v = 3;"]
    assert warnings == ['A.jsonl: key id="x" appears 3 times', 'B: key id="x" appears 2 times']


def test_key_missing_is_its_own_key():
    a = recs({"v": 1}, {"id": None, "v": 2}, {"v": 3})
    b = recs({"id": None, "v": 2}, {"v": 1}, {"v": 30})
    out, warnings = dr(a, b, key="id")
    assert out == ["-json[2].v = 3;", "+json[2].v = 30;"]
    assert warnings == ["A: key id is missing in 2 records", "B: key id is missing in 2 records"]


def test_key_values_are_normalized():
    out, _ = dr(recs({"id": 1.0, "v": 1}, {"id": "1", "v": 2}), recs({"id": "1", "v": 2}, {"id": 1, "v": 1}),
                key="id")
    assert out == []


def test_key_nested_path():
    a = recs({"m": {"ids": [7, 1]}, "v": 1}, {"m": {"ids": [8, 2]}, "v": 2})
    b = recs({"m": {"ids": [8, 2]}, "v": 2}, {"m": {"ids": [7, 1]}, "v": 10})
    out, _ = dr(a, b, key="m.ids[0]")
    assert out == ["-json[0].v = 1;", "+json[1].v = 10;"]


@pytest.mark.parametrize("spec,tokens", [
    ("id", ["id"]), (".id", ["id"]), ("meta.request_id", ["meta", "request_id"]),
    ("items[0].id", ["items", 0, "id"]), ('["a.b"]', ["a.b"]), ('x["a\\"b"][2]', ["x", 'a"b', 2]),
])
def test_parse_key_path(spec, tokens):
    assert parse_key_path(spec) == tokens


@pytest.mark.parametrize("spec", ["", "a..b", "a[", "a[x]", 'a"b'])
def test_parse_key_path_invalid(spec):
    with pytest.raises(ValueError):
        parse_key_path(spec)


# --- CLI ----------------------------------------------------------------------

def run_cli(capsys, *argv):
    status = main(list(argv))
    out, err = capsys.readouterr()
    return status, out.splitlines(), err


@pytest.fixture
def pair(tmp_path):
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    a.write_text('{"id":"a","book":[{"t":"A"},{"t":"B"},{"info":{"title":"X"}},{"t":"D"}]}\n'
                 '{"id":"b","n":1}\n\n{"id":"c","n":2}\n', encoding="utf-8")
    b.write_text('{"id":"a","book":[{"t":"A"},{"t":"B"},{"info":{"title":"Y"}}]}\n'
                 '{"id":"c","n":2}\n', encoding="utf-8")
    return a, b


EXPECTED = [
    '-json[0].book[2].info.title = "X";', '+json[0].book[2].info.title = "Y";',
    "-json[0].book[3] = {};", '-json[0].book[3].t = "D";',
    "-json[1] = {};", '-json[1].id = "b";', "-json[1].n = 1;",
]


def test_cli_diff(capsys, pair):
    status, out, err = run_cli(capsys, "--diff", *map(str, pair))
    assert (status, out, err) == (1, EXPECTED, "")
    status, out, _ = run_cli(capsys, "--diff", "--key", "id", *map(str, pair))
    assert (status, out) == (1, EXPECTED)


def test_cli_diff_same(capsys, pair):
    assert run_cli(capsys, "--diff", str(pair[0]), str(pair[0])) == (0, [], "")


def test_cli_diff_no_header_by_default(capsys, pair):
    _, out, _ = run_cli(capsys, "--diff", "--no-header", *map(str, pair))
    assert out == EXPECTED


def test_cli_diff_prefix_range_max_string(capsys, pair):
    _, out, _ = run_cli(capsys, "--diff", "--prefix", "r", "-r", "1:", *map(str, pair))
    assert out == ["-r[1] = {};", '-r[1].id = "b";', "-r[1].n = 1;"]
    _, out, _ = run_cli(capsys, "--diff", "-r", "0", "--max-string", "0", *map(str, pair))
    assert out[:2] == ['-json[0].book[2].info.title = "X";', '+json[0].book[2].info.title = "Y";']


def test_cli_diff_lcs_limit(capsys, pair):
    status, out, err = run_cli(capsys, "--diff", "--lcs-limit", "0", *map(str, pair))
    assert status == 1
    assert "-json[2] = {};" in out
    assert "json: 3 records exceed --lcs-limit 0; aligned by index" in err
    assert "json[0].book: 4 elements exceed --lcs-limit 0" in err


def test_cli_diff_gz_and_stdin(capsys, monkeypatch, pair):
    a, b = pair
    gz = a.with_suffix(".jsonl.gz")
    with gzip.open(gz, "wb") as f:
        f.write(a.read_bytes())

    class Stdin:
        buffer = io.BytesIO(b.read_bytes())

    monkeypatch.setattr("sys.stdin", Stdin)
    status, out, _ = run_cli(capsys, "--diff", str(gz), "-")
    assert (status, out) == (1, EXPECTED)


def test_cli_diff_invalid_line(capsys, tmp_path, pair):
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"id":"a"}\n{broken\n')
    status, out, err = run_cli(capsys, "--diff", str(bad), str(bad))
    assert (status, out) == (0, [])
    assert f"{bad}:2: invalid JSON" in err
    status, out, err = run_cli(capsys, "--diff", "--strict", str(bad), str(pair[1]))
    assert (status, out) == (2, [])
    assert "invalid JSON" in err


def test_cli_diff_missing_file_prints_nothing(capsys, tmp_path, pair):
    status, out, err = run_cli(capsys, "--diff", str(pair[0]), str(tmp_path / "nope.jsonl"))
    assert (status, out) == (2, [])
    assert "nope.jsonl" in err


@pytest.mark.parametrize("argv,message", [
    (["--diff", "a"], "exactly two files"),
    (["--diff", "a", "b", "c"], "exactly two files"),
    (["--diff", "-", "-"], "only one of the files"),
    (["--diff", "--per-file", "a", "b"], "--per-file"),
    (["--diff", "--lcs-limit", "-1", "a", "b"], "--lcs-limit must be >= 0"),
    (["--diff", "--key", "a[", "a", "b"], "invalid key path"),
    (["--key", "id", "a"], "--key requires --diff"),
    (["--exact-numbers", "a"], "--exact-numbers requires --diff"),
    (["--lcs-limit", "3", "a"], "--lcs-limit requires --diff"),
])
def test_cli_diff_usage_errors(capsys, argv, message):
    with pytest.raises(SystemExit) as e:
        main(argv)
    assert e.value.code == 2
    assert message in capsys.readouterr().err


# --- --collapse / --color -------------------------------------------------------

def test_collapse():
    a = {"keep": 1, "obj": {"a": {"b": 1}}, "arr": [1, [2]], "empty": {}, "s": "x", "t": {"y": 1}}
    b = {"keep": 1, "t": [1]}
    assert d(a, b, collapse=True) == [
        "-json.arr = […];",
        "-json.empty = {};",   # 中身が空なら、そのまま
        "-json.obj = {…};",
        '-json.s = "x";',      # スカラーは、そのまま
        "-json.t = {…};", "+json.t = […];",
    ]
    # 比べられた部分の中の変更は、これまでどおり
    assert d({"x": {"y": 1}}, {"x": {"y": 2}}, collapse=True) == ["-json.x.y = 1;", "+json.x.y = 2;"]


def test_collapse_records():
    out, _ = dr(recs({"id": 1}, {"id": 2}), recs({"id": 2}, {"id": 3, "z": [1]}), collapse=True)
    assert out == ["-json[0] = {…};", "+json[1] = {…};"]


def test_cli_diff_collapse(capsys, pair):
    status, out, _ = run_cli(capsys, "--diff", "--collapse", *map(str, pair))
    assert (status, out) == (1, ['-json[0].book[2].info.title = "X";', '+json[0].book[2].info.title = "Y";',
                                 "-json[0].book[3] = {…};", "-json[1] = {…};"])


def test_cli_diff_color(capsys, pair):
    status, out, _ = run_cli(capsys, "--diff", "--color", *map(str, pair))
    assert status == 1
    assert out[:2] == ['\x1b[31m-json[0].book[2].info.title = "X";\x1b[0m',
                       '\x1b[32m+json[0].book[2].info.title = "Y";\x1b[0m']
    assert len(out) == len(EXPECTED)
    _, out, _ = run_cli(capsys, "--diff", *map(str, pair))
    assert not any("\x1b" in line for line in out)


@pytest.mark.parametrize("opt", ["--collapse", "--color"])
def test_cli_collapse_color_require_diff(capsys, opt):
    with pytest.raises(SystemExit) as e:
        main([opt, "a"])
    assert e.value.code == 2
    assert f"{opt} requires --diff" in capsys.readouterr().err
