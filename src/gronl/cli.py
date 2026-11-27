"""gronl のコマンドライン。

    gronl data/calls/2026-10-20/openai@default.jsonl | grep usage
    tail -n 5 x.jsonl | gronl -r 2:4
    gronl --diff old.jsonl new.jsonl

n 行目 (空行を除いて 0 から数える) の JSON は `json[n]` から始まる代入文になる。
"""

import argparse
import gzip
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, BinaryIO, TextIO

from gronl.diff import INVALID, LCS_LIMIT, diff_records, parse_key_path
from gronl.flatten import flatten, loads, quote


class Range:
    """`-r` の範囲。`a:b` は a 以上 b 未満、`n` は n だけ (どちらも省略可)。"""

    def __init__(self, spec: str):
        try:
            if ":" in spec:
                start, stop = spec.split(":", 1)
                self.start = int(start) if start else 0
                self.stop = int(stop) if stop else None
            else:
                self.start = int(spec)
                self.stop = self.start + 1
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid range: {spec!r}") from None
        if self.start < 0 or (self.stop is not None and self.stop < 0):
            raise argparse.ArgumentTypeError(f"negative index is not supported: {spec!r}")

    def __contains__(self, n: int) -> bool:
        return self.start <= n and (self.stop is None or n < self.stop)

    def passed(self, n: int) -> bool:
        return self.stop is not None and n >= self.stop


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gronl",
        description="Flatten JSONL into gron-style assignments; line n becomes json[n].",
    )
    p.add_argument("files", nargs="*", metavar="FILE",
                   help="JSONL files (*.gz is decompressed). Reads stdin if omitted or '-'.")
    p.add_argument("--prefix", default="json", help="root name instead of 'json'")
    p.add_argument("-r", "--range", type=Range, metavar="A:B",
                   help="only lines with index A <= n < B (or a single index n); indexes are kept")
    p.add_argument("--max-string", type=int, metavar="N",
                   help="truncate strings longer than N characters")
    p.add_argument("--no-sort", dest="sort_keys", action="store_false",
                   help="keep the original key order")
    p.add_argument("--no-header", dest="header", action="store_false",
                   help="do not print the first line 'json = [];' (or 'json[\"FILE\"] = [];' with --per-file); "
                        "nested lines such as 'json[0] = {};' are kept")
    p.add_argument("--per-file", action="store_true",
                   help="restart numbering for each file: json[\"FILE\"][n]")
    p.add_argument("--strict", action="store_true",
                   help="stop with exit status 1 at the first invalid line (2 with --diff)")
    d = p.add_argument_group("diff", "compare two JSONL files (exit status: 0 same, 1 different, 2 error)")
    d.add_argument("--diff", action="store_true",
                   help="print the differences between exactly two files as assignments "
                        "prefixed with '-' (first file) and '+' (second file)")
    d.add_argument("--key", metavar="PATH",
                   help="pair records by the value at PATH (e.g. id, meta.request_id) "
                        "instead of by their order")
    d.add_argument("--exact-numbers", action="store_true",
                   help="compare numbers as written (1.0 != 1)")
    d.add_argument("--lcs-limit", type=int, metavar="N",
                   help=f"align sequences longer than N by index instead of LCS (default: {LCS_LIMIT})")
    d.add_argument("--collapse", action="store_true",
                   help="print an added or removed object/array as one line: 'path = {…};' / 'path = […];'")
    d.add_argument("--color", action="store_true",
                   help="color '-' lines red and '+' lines green")
    return p


@contextmanager
def open_input(name: str) -> Iterator[BinaryIO]:
    if name == "-":
        yield sys.stdin.buffer
    elif name.endswith(".gz"):
        with gzip.open(name, "rb") as f:
            yield f
    else:
        with open(name, "rb") as f:
            yield f


class InvalidLine(Exception):
    pass


def label_of(name: str) -> str:
    return "<stdin>" if name == "-" else name


class RecordReader:
    """ファイルから (番号, 値) を読む。番号は空行を除いて数え、ファイルをまたいで続く (self.n)。

    範囲外の行は返さない。不正な JSON 行は stderr に報告し、値を INVALID として返す
    (strict なら InvalidLine を投げる)。開けないなどのエラー (OSError, EOFError) はそのまま投げる。
    """

    def __init__(self, rng: Range | None = None, strict: bool = False):
        self.rng = rng
        self.strict = strict
        self.n = 0

    def read(self, name: str) -> Iterator[tuple[int, Any]]:
        rng = self.rng
        if rng and rng.passed(self.n):
            return
        label = label_of(name)
        with open_input(name) as f:
            for lineno, raw in enumerate(f, 1):
                if not raw.strip():
                    continue
                index = self.n
                self.n += 1
                if rng and index not in rng:
                    if rng.passed(self.n):
                        break
                    continue
                try:
                    text = raw.decode("utf-8")
                    if lineno == 1:
                        text = text.removeprefix("\ufeff")
                    value = loads(text)
                except (ValueError, RecursionError) as e:  # UnicodeDecodeError, JSONDecodeError, 深すぎるネスト
                    msg = f"gronl: {label}:{lineno}: invalid JSON: {e}"
                    if self.strict:
                        raise InvalidLine(msg) from None
                    print(msg, file=sys.stderr)
                    yield index, INVALID
                    continue
                yield index, value


def report_io_error(name: str, e: OSError | EOFError) -> None:
    print(f"gronl: {label_of(name)}: {getattr(e, 'strerror', None) or e}", file=sys.stderr)


def run(args: argparse.Namespace, out: TextIO) -> int:
    files = args.files or ["-"]
    if args.header:
        out.write(f"{args.prefix} = {'{}' if args.per_file else '[]'};\n")

    status = 0
    reader = RecordReader(args.range, args.strict)
    for name in files:
        if args.per_file:
            reader.n = 0
            base = f"{args.prefix}[{quote(name)}]"
            if args.header:
                out.write(f"{base} = [];\n")
        else:
            base = args.prefix
        try:
            for index, value in reader.read(name):
                if value is INVALID:
                    continue
                for stmt in flatten(value, f"{base}[{index}]",
                                    sort_keys=args.sort_keys, max_string=args.max_string):
                    out.write(stmt)
                    out.write("\n")
        except (OSError, EOFError) as e:  # 開けない、gzip が壊れている・途中で切れている
            if isinstance(e, BrokenPipeError):
                raise
            report_io_error(name, e)
            status = 2
    return status


def run_diff(args: argparse.Namespace, out: TextIO) -> int:
    """2 つのファイルの差分を出す。終了コードは 0 = 差分なし、1 = 差分あり、2 = エラー。"""
    sides = []
    for name in args.files:
        try:
            sides.append(list(RecordReader(args.range, args.strict).read(name)))
        except (OSError, EOFError) as e:
            # 片方を読めないまま比べると「全部消えた」ように見えるので、何も出さずに終わる
            report_io_error(name, e)
            return 2
        except InvalidLine as e:
            print(e, file=sys.stderr)
            return 2
    status = 0
    lines = diff_records(
        sides[0], sides[1], args.prefix,
        key=args.key,
        label_a=label_of(args.files[0]), label_b=label_of(args.files[1]),
        sort_keys=args.sort_keys, max_string=args.max_string,
        exact_numbers=args.exact_numbers,
        lcs_limit=LCS_LIMIT if args.lcs_limit is None else args.lcs_limit,
        collapse=args.collapse,
        warn=lambda msg: print(f"gronl: {msg}", file=sys.stderr),
    )
    for line in lines:
        if args.color:
            line = f"{RED if line[0] == '-' else GREEN}{line}{RESET}"
        out.write(line)
        out.write("\n")
        status = 1
    return status


RED, GREEN, RESET = "\x1b[31m", "\x1b[32m", "\x1b[0m"


def check_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.max_string is not None and args.max_string < 0:
        parser.error("--max-string must be >= 0")
    if not args.diff:
        for opt, given in [("--key", args.key is not None), ("--exact-numbers", args.exact_numbers),
                           ("--lcs-limit", args.lcs_limit is not None), ("--collapse", args.collapse),
                           ("--color", args.color)]:
            if given:
                parser.error(f"{opt} requires --diff")
        return
    if len(args.files) != 2:
        parser.error("--diff requires exactly two files")
    if args.files.count("-") > 1:
        parser.error("--diff can read stdin ('-') for only one of the files")
    if args.per_file:
        parser.error("--per-file cannot be used with --diff")
    if args.lcs_limit is not None and args.lcs_limit < 0:
        parser.error("--lcs-limit must be >= 0")
    if args.key is not None:
        try:
            parse_key_path(args.key)
        except ValueError as e:
            parser.error(str(e))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    check_args(parser, args)
    out = sys.stdout
    if hasattr(out, "reconfigure"):
        out.reconfigure(encoding="utf-8", newline="\n")
    try:
        status = run_diff(args, out) if args.diff else run(args, out)
        out.flush()
        return status
    except InvalidLine as e:
        out.flush()
        print(e, file=sys.stderr)
        return 1
    except BrokenPipeError:
        # `gronl x.jsonl | head` で head が先に終わった場合。残りの出力は捨てる
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
