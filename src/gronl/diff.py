"""2 つの JSON の値 (または JSONL の record の列) の差分を、gron 形式の代入文で出す。

出力の各行は先頭に `-` (A にだけある・A での値) か `+` (B にだけある・B での値) が付いた
代入文。`-` の行のパスは A 側、`+` の行のパスは B 側の番号で書く。

- オブジェクトは同じキー同士、配列は LCS (最長共通部分列) で対応付けて比べる
- 数値は値で比べる (`1.0 == 1`)。`exact_numbers=True` なら書かれたままの表記で比べる
- 追加・削除された部分木の中の `= {};` / `= [];` の行は省く。部分木の根の行と、
  中身が空の `{}` / `[]` の行は残す
- collapse=True なら、追加・削除された部分木を根の 1 行 (`path = {…};` / `path = […];`) だけにする
"""

import bisect
import difflib
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
from typing import Any

from gronl.flatten import Number, flatten, key_path, quote

LCS_LIMIT = 50_000
"""LCS で対応付ける列の要素数の上限 (既定値)。超えたら番号で対応付ける。"""

_PAIR_LIMIT = 10_000
"""replace ブロックで「似ている度合い」を計算する組の数 (m * n) の上限。超えたら前から順に組にする。"""

_SIMILARITY = 0.5
"""replace ブロックで要素同士を組にする、似ている度合い (_similarity) のしきい値。"""

_DUP_DELIM = "\x1f"  # 重複したキーの値に付ける suffix の区切り (正規化した JSON には現れない)
_KEY_MISSING = "\x1e"  # --key の値が無い record のキー (正規化した JSON とも null とも区別できる)

Warn = Callable[[str], None]


class _Invalid:
    def __repr__(self) -> str:
        return "INVALID"


INVALID: Any = _Invalid()
"""不正な JSON 行を表す値。diff_records に渡す record の列で使う。"""

_ABSENT = object()


def _stderr_warn(msg: str) -> None:
    print(f"gronl: {msg}", file=sys.stderr)


# --- 値の種類と正規化 -----------------------------------------------------------

def _kind(v: Any) -> str:
    if isinstance(v, dict):
        return "object"
    if isinstance(v, list):
        return "array"
    if isinstance(v, Number):
        return "number"
    if isinstance(v, str):
        return "string"
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):  # loads() 以外で読んだ値
        return "number"
    raise TypeError(f"not a JSON value: {v!r}")


def _number_key(v: Any, exact: bool) -> str:
    """数値の比較用の文字列。値が等しい数値は同じ文字列になる (exact なら表記そのまま)。"""
    text = v if isinstance(v, str) else json.dumps(v)
    if exact:
        return text
    try:
        d = Decimal(text)  # コンストラクターは丸めない
    except InvalidOperation:
        return text
    if d.is_nan():
        return "NaN"
    if d.is_infinite():
        return str(d)
    if d.is_zero():
        return "0"  # -0 == 0
    sign, digits, exp = d.as_tuple()
    s = "".join(map(str, digits))
    t = s.rstrip("0")
    return f"{'-' if sign else ''}{t}e{exp + len(s) - len(t)}"


def canonical(v: Any, *, exact_numbers: bool = False) -> str:
    """等しい値なら同じになる文字列 (キーはソート、数値は値で正規化、文字列は JSON の表記)。"""
    k = _kind(v)
    if k == "object":
        inner = ",".join(f"{quote(key)}:{canonical(x, exact_numbers=exact_numbers)}"
                         for key, x in sorted(v.items()))
        return "{" + inner + "}"
    if k == "array":
        return "[" + ",".join(canonical(x, exact_numbers=exact_numbers) for x in v) + "]"
    if k == "number":
        return _number_key(v, exact_numbers)
    if k == "string":
        return quote(v)
    if k == "null":
        return "null"
    return "true" if v else "false"


# --- --key のパス ---------------------------------------------------------------

_KEY_TOKEN = re.compile(r'\.?([^.\[\]"]+)|\[(\d+)\]|\[("(?:[^"\\]|\\.)*")\]')


def parse_key_path(spec: str) -> list[str | int]:
    """`id`、`meta.request_id`、`items[0].id`、`["a.b"]` などを、キーと番号の列にする。"""
    tokens: list[str | int] = []
    pos = 0
    while pos < len(spec):
        m = _KEY_TOKEN.match(spec, pos)
        if not m:
            raise ValueError(f"invalid key path: {spec!r}")
        if m[1] is not None:
            tokens.append(m[1])
        elif m[2] is not None:
            tokens.append(int(m[2]))
        else:
            tokens.append(json.loads(m[3]))
        pos = m.end()
    if not tokens:
        raise ValueError(f"invalid key path: {spec!r}")
    return tokens


def _lookup(v: Any, tokens: Sequence[str | int]) -> Any:
    for t in tokens:
        if isinstance(t, int):
            if not isinstance(v, list) or t >= len(v):
                return _ABSENT
        elif not isinstance(v, dict) or t not in v:
            return _ABSENT
        v = v[t]
    return v


# --- 差分 -----------------------------------------------------------------------

def _jaccard(x: set[str], y: set[str]) -> float:
    union = len(x | y)
    return len(x & y) / union if union else 1.0


def _similarity(x: tuple[set[str], set[str]], y: tuple[set[str], set[str]]) -> float:
    """似ている度合い: 葉の「パスと型」の一致と「パスと値」の一致の平均 (0〜1)。

    「パスと値」だけだと、葉が 1 つしかない要素 (例: title だけが違う) が 0 になって組にならない。
    """
    return (_jaccard(x[0], y[0]) + _jaccard(x[1], y[1])) / 2


def _matches(ka: Sequence[bytes], kb: Sequence[bytes]) -> list[tuple[int, int]]:
    """ka と kb の LCS (同じ要素の組 (i, j) の列、i も j も増える順)。

    difflib.SequenceMatcher だけだと、1 件おきに一致するような列で件数の 2 乗の時間がかかる
    (50,000 件で約 1 分)。そこで git の patience diff と同じように、範囲の中で両方に 1 回ずつ
    しか出てこない要素を先に目印として対応付け (順番を保つ最長の組: LIS)、目印の間を同じ方法で
    繰り返し分ける。目印が無い範囲だけを difflib で対応付ける。厳密な LCS より短くなることがある。
    """
    out: list[tuple[int, int]] = []
    # 範囲 (alo, ahi, blo, bhi) か、確定した組 (i, j) を、出力の順に処理するスタック
    stack: list[tuple[int, int, int, int] | tuple[int, int]] = [(0, len(ka), 0, len(kb))]
    while stack:
        task = stack.pop()
        if len(task) == 2:
            out.append(task)  # type: ignore[arg-type]
            continue
        alo, ahi, blo, bhi = task  # type: ignore[misc]
        while alo < ahi and blo < bhi and ka[alo] == kb[blo]:  # 先頭の一致
            out.append((alo, blo))
            alo, blo = alo + 1, blo + 1
        suffix = []
        while alo < ahi and blo < bhi and ka[ahi - 1] == kb[bhi - 1]:  # 末尾の一致
            ahi, bhi = ahi - 1, bhi - 1
            suffix.append((ahi, bhi))
        later: list[tuple[int, int, int, int] | tuple[int, int]] = list(suffix)  # 後で出す順の逆
        if alo < ahi and blo < bhi:
            anchors = _unique_anchors(ka, kb, alo, ahi, blo, bhi)
            if anchors:
                parts: list[tuple[int, int, int, int] | tuple[int, int]] = []
                pi, pj = alo, blo
                for i, j in anchors:
                    parts += [(pi, i, pj, j), (i, j)]
                    pi, pj = i + 1, j + 1
                parts.append((pi, ahi, pj, bhi))
                later += parts[::-1]
            else:
                sm = difflib.SequenceMatcher(None, ka[alo:ahi], kb[blo:bhi], autojunk=False)
                blocks = [(alo + a0 + k, blo + b0 + k)
                          for a0, b0, size in sm.get_matching_blocks() for k in range(size)]
                later += blocks[::-1]
        stack.extend(later)
    return out


def _unique_anchors(ka, kb, alo, ahi, blo, bhi) -> list[tuple[int, int]]:
    """範囲の中で両方に 1 回ずつ出てくる要素の組のうち、順番を保つ最長のもの。"""
    ca = Counter(ka[alo:ahi])
    cb = Counter(kb[blo:bhi])
    pos_b = {kb[j]: j for j in range(blo, bhi) if cb[kb[j]] == 1}
    cand = [(i, pos_b[ka[i]]) for i in range(alo, ahi) if ca[ka[i]] == 1 and ka[i] in pos_b]
    # j の最長増加部分列 (patience sorting)
    tails: list[int] = []  # 長さ k+1 の増加列の末尾の j が最小になる cand の番号
    tail_js: list[int] = []  # その j
    prev = [-1] * len(cand)
    for c, (_, j) in enumerate(cand):
        k = bisect.bisect_left(tail_js, j)
        if k:
            prev[c] = tails[k - 1]
        if k == len(tails):
            tails.append(c)
            tail_js.append(j)
        else:
            tails[k] = c
            tail_js[k] = j
    seq = []
    c = tails[-1] if tails else -1
    while c != -1:
        seq.append(cand[c])
        c = prev[c]
    return seq[::-1]


def _window(s: str, i: int, n: int) -> str:
    """s のうち、i 文字目を含む長さ n (0 なら 1) の範囲を、前後の省略を書き添えて返す。"""
    w = max(n, 1)
    start = max(0, i - w // 2)
    head = f"(+{start} chars)…" if start else ""
    rest = len(s) - start - w
    tail = f"…(+{rest} chars)" if rest > 0 else ""
    return f"{head}{s[start:start + w]}{tail}"


class _Differ:
    def __init__(
        self,
        *,
        sort_keys: bool = True,
        max_string: int | None = None,
        exact_numbers: bool = False,
        lcs_limit: int = LCS_LIMIT,
        collapse: bool = False,
        warn: Warn | None = None,
    ):
        self.collapse = collapse
        self.sort_keys = sort_keys
        self.max_string = max_string
        self.exact_numbers = exact_numbers
        self.lcs_limit = lcs_limit
        self.warn = warn or _stderr_warn

    # 部分木を丸ごと出す
    def subtree(self, sign: str, v: Any, path: str, root: bool = True) -> Iterator[str]:
        if self.collapse and root and isinstance(v, (dict, list)) and v:
            # 中身のある入れ物は根の 1 行だけにする
            yield f"{sign}{path} = {'{…}' if isinstance(v, dict) else '[…]'};"
            return
        if isinstance(v, dict):
            if root or not v:
                yield f"{sign}{path} = {{}};"
            items = sorted(v.items()) if self.sort_keys else v.items()
            for k, x in items:
                yield from self.subtree(sign, x, key_path(path, k), False)
        elif isinstance(v, list):
            if root or not v:
                yield f"{sign}{path} = [];"
            for i, x in enumerate(v):
                yield from self.subtree(sign, x, f"{path}[{i}]", False)
        else:
            yield sign + self._scalar(v, path)

    def _scalar(self, v: Any, path: str) -> str:
        return next(flatten(v, path, max_string=self.max_string))

    def value(self, a: Any, b: Any, pa: str, pb: str) -> Iterator[str]:
        ka, kb = _kind(a), _kind(b)
        if ka == kb == "object":
            yield from self._object(a, b, pa, pb)
        elif ka == kb == "array":
            yield from self._array(a, b, pa, pb)
        elif ka in ("object", "array") or kb in ("object", "array"):
            yield from self.subtree("-", a, pa)
            yield from self.subtree("+", b, pb)
        else:
            yield from self._scalar_change(a, b, ka, kb, pa, pb)

    def _scalar_change(self, a: Any, b: Any, ka: str, kb: str, pa: str, pb: str) -> Iterator[str]:
        if ka == kb:
            if ka == "number":
                same = _number_key(a, self.exact_numbers) == _number_key(b, self.exact_numbers)
            else:
                same = a == b
            if same:
                return
        la, lb = self._scalar(a, pa), self._scalar(b, pb)
        if ka == kb == "string" and la[len(pa):] == lb[len(pb):]:
            # 違いが --max-string で切り詰めた後ろにしかない: 違いが始まる位置を見せる
            i = len(os.path.commonprefix([a, b]))
            la = f"{pa} = {quote(_window(a, i, self.max_string or 0))};"
            lb = f"{pb} = {quote(_window(b, i, self.max_string or 0))};"
        yield "-" + la
        yield "+" + lb

    def _object(self, a: dict, b: dict, pa: str, pb: str) -> Iterator[str]:
        if self.sort_keys:
            keys: Iterable[str] = sorted(a.keys() | b.keys())
        else:
            keys = [*a, *(k for k in b if k not in a)]
        for k in keys:
            if k not in b:
                yield from self.subtree("-", a[k], key_path(pa, k))
            elif k not in a:
                yield from self.subtree("+", b[k], key_path(pb, k))
            else:
                yield from self.value(a[k], b[k], key_path(pa, k), key_path(pb, k))

    def _array(self, a: list, b: list, pa: str, pb: str) -> Iterator[str]:
        for i, j in self.align(a, b, pa, "elements"):
            if j is None:
                yield from self.subtree("-", a[i], f"{pa}[{i}]")
            elif i is None:
                yield from self.subtree("+", b[j], f"{pb}[{j}]")
            else:
                yield from self.value(a[i], b[j], f"{pa}[{i}]", f"{pb}[{j}]")

    # 列の対応付け
    def align(
        self, xs: Sequence[Any], ys: Sequence[Any], where: str, unit: str,
    ) -> Iterator[tuple[int | None, int | None]]:
        """xs と ys の対応を (i, j) で返す。片方にしかない要素は相手が None。同じ要素は返さない。"""
        if len(xs) > self.lcs_limit or len(ys) > self.lcs_limit:
            self.warn(f"warning: {where}: {max(len(xs), len(ys))} {unit} exceed "
                      f"--lcs-limit {self.lcs_limit}; aligned by index")
            for i, (x, y) in enumerate(zip_longest(xs, ys, fillvalue=_ABSENT)):
                yield (None if x is _ABSENT else i), (None if y is _ABSENT else i)
            return
        ka = [self._digest(x) for x in xs]
        kb = [self._digest(y) for y in ys]
        i = j = 0
        for mi, mj in [*_matches(ka, kb), (len(xs), len(ys))]:
            # 一致した要素の間: 片方だけにあれば削除・追加、両方にあれば中で組にする
            if i < mi and j < mj:
                for pi, pj in self._pair_block(xs[i:mi], ys[j:mj]):
                    yield (None if pi is None else i + pi), (None if pj is None else j + pj)
            else:
                yield from ((k, None) for k in range(i, mi))
                yield from ((None, k) for k in range(j, mj))
            i, j = mi + 1, mj + 1

    def _digest(self, v: Any) -> bytes:
        return hashlib.blake2b(canonical(v, exact_numbers=self.exact_numbers).encode(),
                               digest_size=16).digest()

    def _pair_block(self, xs: Sequence[Any], ys: Sequence[Any]) -> list[tuple[int | None, int | None]]:
        """LCS の replace ブロックの中で、要素同士を組にする。"""
        m, n = len(xs), len(ys)
        if m == n or m * n > _PAIR_LIMIT:
            pairs = [(i, i) for i in range(min(m, n))]
        else:
            pairs = self._similar_pairs(xs, ys)
        out: list[tuple[int | None, int | None]] = []
        i = j = 0
        for pi, pj in [*pairs, (m, n)]:
            out.extend((k, None) for k in range(i, pi))
            out.extend((None, k) for k in range(j, pj))
            if pi < m:
                out.append((pi, pj))
            i, j = pi + 1, pj + 1
        return out

    def _similar_pairs(self, xs: Sequence[Any], ys: Sequence[Any]) -> list[tuple[int, int]]:
        """順番を保ったまま、似ている度合いの合計が最大になる組を選ぶ (しきい値未満は組にしない)。"""
        la = [self._profile(x) for x in xs]
        lb = [self._profile(y) for y in ys]
        m, n = len(xs), len(ys)
        score = [[0.0] * (n + 1) for _ in range(m + 1)]
        for i in range(1, m + 1):
            for j in range(1, n + 1):
                best = max(score[i - 1][j], score[i][j - 1])
                s = _similarity(la[i - 1], lb[j - 1])
                if s >= _SIMILARITY:
                    best = max(best, score[i - 1][j - 1] + s)
                score[i][j] = best
        pairs = []
        i, j = m, n
        while i and j:
            if score[i][j] == score[i - 1][j]:
                i -= 1
            elif score[i][j] == score[i][j - 1]:
                j -= 1
            else:
                pairs.append((i - 1, j - 1))
                i, j = i - 1, j - 1
        return pairs[::-1]

    def _profile(self, v: Any) -> tuple[set[str], set[str]]:
        """葉の (パスと値の種類の集合, パスと値の集合)。中身が空の入れ物も葉として数える。"""
        shapes: set[str] = set()
        items: set[str] = set()

        def walk(v: Any, path: str) -> None:
            if isinstance(v, dict) and v:
                for k, x in v.items():
                    walk(x, f"{path}[{quote(k)}]")
            elif isinstance(v, list) and v:
                for i, x in enumerate(v):
                    walk(x, f"{path}[{i}]")
            else:
                shapes.add(f"{path}:{_kind(v)}")
                items.add(f"{path}={canonical(v, exact_numbers=self.exact_numbers)}")

        walk(v, "")
        return shapes, items

    # JSONL の record の列
    def records(self, ra: Sequence[tuple[int, Any]], rb: Sequence[tuple[int, Any]],
                prefix: str, label_a: str, label_b: str) -> Iterator[str]:
        va = [(n, v) for n, v in ra if v is not INVALID]
        vb = [(n, v) for n, v in rb if v is not INVALID]
        if len(va) > self.lcs_limit or len(vb) > self.lcs_limit:
            self.warn(f"warning: {prefix}: {max(len(va), len(vb))} records exceed "
                      f"--lcs-limit {self.lcs_limit}; aligned by index")
            yield from self._records_by_index(ra, rb, prefix, label_a, label_b)
            return
        for i, j in self.align([v for _, v in va], [v for _, v in vb], prefix, "records"):
            if j is None:
                n, v = va[i]
                yield from self.subtree("-", v, f"{prefix}[{n}]")
            elif i is None:
                n, v = vb[j]
                yield from self.subtree("+", v, f"{prefix}[{n}]")
            else:
                (n, v), (m, w) = va[i], vb[j]
                yield from self.value(v, w, f"{prefix}[{n}]", f"{prefix}[{m}]")

    def _records_by_index(self, ra, rb, prefix, label_a, label_b) -> Iterator[str]:
        ma, mb = dict(ra), dict(rb)
        for n in sorted(ma.keys() | mb.keys()):
            x, y = ma.get(n, _ABSENT), mb.get(n, _ABSENT)
            path = f"{prefix}[{n}]"
            if x is INVALID or y is INVALID:
                label = label_a if x is INVALID else label_b
                self.warn(f"{path}: skipped (invalid JSON in {label})")
            elif x is _ABSENT:
                yield from self.subtree("+", y, path)
            elif y is _ABSENT:
                yield from self.subtree("-", x, path)
            else:
                yield from self.value(x, y, path, path)

    def records_by_key(self, ra, rb, prefix, key: str, label_a: str, label_b: str) -> Iterator[str]:
        tokens = parse_key_path(key)
        ka = self._keyed(ra, tokens, key, label_a)
        kb = self._keyed(rb, tokens, key, label_b)
        in_a = {k for _, _, k in ka}
        b_by_key = {k: (n, v) for n, v, k in kb}
        # B にしかない record は、B でその直前にある「A と組になった record」の直後に出す
        head: list[tuple[int, Any]] = []
        after: defaultdict[str, list[tuple[int, Any]]] = defaultdict(list)
        last = None
        for n, v, k in kb:
            if k in in_a:
                last = k
            elif last is None:
                head.append((n, v))
            else:
                after[last].append((n, v))
        for n, v in head:
            yield from self.subtree("+", v, f"{prefix}[{n}]")
        for n, v, k in ka:
            if k not in b_by_key:
                yield from self.subtree("-", v, f"{prefix}[{n}]")
                continue
            m, w = b_by_key[k]
            yield from self.value(v, w, f"{prefix}[{n}]", f"{prefix}[{m}]")
            for m2, w2 in after.get(k, ()):
                yield from self.subtree("+", w2, f"{prefix}[{m2}]")

    def _keyed(self, records, tokens, key: str, label: str) -> list[tuple[int, Any, str]]:
        """(番号, 値, 対応付けのキー) の列。重複したキーには区切り文字と出現番号を付ける。"""
        out = []
        seen: Counter[str] = Counter()
        for n, v in records:
            if v is INVALID:
                continue
            found = _lookup(v, tokens)
            base = _KEY_MISSING if found is _ABSENT else canonical(found, exact_numbers=self.exact_numbers)
            c = seen[base]
            seen[base] += 1
            out.append((n, v, base if c == 0 else f"{base}{_DUP_DELIM}{c}"))
        for base, c in seen.items():
            if base == _KEY_MISSING:
                self.warn(f"{label}: key {key} is missing in {c} record{'s' if c > 1 else ''}")
            elif c > 1:
                self.warn(f"{label}: key {key}={base} appears {c} times")
        return out


def diff(
    a: Any,
    b: Any,
    path_a: str = "json",
    path_b: str | None = None,
    *,
    sort_keys: bool = True,
    max_string: int | None = None,
    exact_numbers: bool = False,
    lcs_limit: int = LCS_LIMIT,
    collapse: bool = False,
    warn: Warn | None = None,
) -> Iterator[str]:
    """a と b の差分を、先頭に `-` / `+` が付いた代入文の列で返す (同じなら何も返さない)。

    collapse=True なら、追加・削除された中身のある入れ物を `path = {…};` / `path = […];` の 1 行で出す。
    """
    d = _Differ(sort_keys=sort_keys, max_string=max_string, exact_numbers=exact_numbers,
                lcs_limit=lcs_limit, collapse=collapse, warn=warn)
    return d.value(a, b, path_a, path_a if path_b is None else path_b)


def diff_records(
    records_a: Sequence[tuple[int, Any]],
    records_b: Sequence[tuple[int, Any]],
    prefix: str = "json",
    *,
    key: str | None = None,
    label_a: str = "A",
    label_b: str = "B",
    sort_keys: bool = True,
    max_string: int | None = None,
    exact_numbers: bool = False,
    lcs_limit: int = LCS_LIMIT,
    collapse: bool = False,
    warn: Warn | None = None,
) -> Iterator[str]:
    """JSONL の record の列 ((番号, 値) の列。不正な行の値は INVALID) 同士の差分。

    key を指定すると、record の中のそのパスの値で record を対応付ける。
    指定しなければ LCS で対応付ける (record の数が lcs_limit を超えたら番号で対応付ける)。
    """
    d = _Differ(sort_keys=sort_keys, max_string=max_string, exact_numbers=exact_numbers,
                lcs_limit=lcs_limit, collapse=collapse, warn=warn)
    if key is not None:
        return d.records_by_key(records_a, records_b, prefix, key, label_a, label_b)
    return d.records(records_a, records_b, prefix, label_a, label_b)
