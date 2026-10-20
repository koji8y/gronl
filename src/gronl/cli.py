"""gronl のコマンドライン。

    gronl data/calls/2026-10-20/openai@default.jsonl | grep usage
    tail -n 5 x.jsonl | gronl -r 2:4

n 行目 (空行を除いて 0 から数える) の JSON は `json[n]` から始まる代入文になる。
"""

import argparse
import gzip
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import BinaryIO, TextIO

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
                   help="do not print container lines such as 'json = [];'")
    p.add_argument("--per-file", action="store_true",
                   help="restart numbering for each file: json[\"FILE\"][n]")
    p.add_argument("--strict", action="store_true",
                   help="stop with exit status 1 at the first invalid line")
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


def run(args: argparse.Namespace, out: TextIO) -> int:
    files = args.files or ["-"]
    rng: Range | None = args.range
    if args.header:
        out.write(f"{args.prefix} = {'{}' if args.per_file else '[]'};\n")

    status = 0
    n = 0
    for name in files:
        label = "<stdin>" if name == "-" else name
        if args.per_file:
            n = 0
            base = f"{args.prefix}[{quote(name)}]"
            if args.header:
                out.write(f"{base} = [];\n")
        else:
            base = args.prefix
        if rng and rng.passed(n):
            continue
        try:
            with open_input(name) as f:
                for lineno, raw in enumerate(f, 1):
                    if not raw.strip():
                        continue
                    index = n
                    n += 1
                    if rng and index not in rng:
                        if rng.passed(n):
                            break
                        continue
                    try:
                        text = raw.decode("utf-8")
                        if lineno == 1:
                            text = text.removeprefix("﻿")
                        value = loads(text)
                    except (ValueError, RecursionError) as e:  # UnicodeDecodeError, JSONDecodeError, 深すぎるネスト
                        msg = f"gronl: {label}:{lineno}: invalid JSON: {e}"
                        if args.strict:
                            raise InvalidLine(msg) from None
                        print(msg, file=sys.stderr)
                        continue
                    for stmt in flatten(value, f"{base}[{index}]",
                                        sort_keys=args.sort_keys, max_string=args.max_string):
                        out.write(stmt)
                        out.write("\n")
        except (OSError, EOFError) as e:  # 開けない、gzip が壊れている・途中で切れている
            if isinstance(e, BrokenPipeError):
                raise
            print(f"gronl: {label}: {getattr(e, 'strerror', None) or e}", file=sys.stderr)
            status = 2
    return status


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_string is not None and args.max_string < 0:
        build_parser().error("--max-string must be >= 0")
    out = sys.stdout
    if hasattr(out, "reconfigure"):
        out.reconfigure(encoding="utf-8", newline="\n")
    try:
        status = run(args, out)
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
