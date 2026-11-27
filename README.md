# gronl

English | [日本語](README.ja.md)

[gron](https://github.com/tomnomnom/gron) for JSONL. The JSON on line n (counted from 0, skipping blank lines) is flattened into assignments starting with `json[n]`,
so you can grep for which record has a value at which path. Uses only the Python standard library.

```console
$ printf '{"a":1}\n{"b":[true,null]}\n' | gronl
json = [];
json[0] = {};
json[0].a = 1;
json[1] = {};
json[1].b = [];
json[1].b[0] = true;
json[1].b[1] = null;
```

## Installation

```bash
uv tool install .                       # put gronl on your PATH from this directory
uv add git+<URL of this repository>     # add it as a dependency of another project (uv run gronl ...)
```

Inside this directory, run it with `uv run gronl`.

## Usage

```bash
gronl x.jsonl | grep -i usage
gronl --max-string 80 -r 10:20 logs/*.jsonl*          # truncate long strings; records 10-19 only
gronl --per-file logs/*.jsonl | grep '\.status = 5'   # json["FILE"][n] for each file
tail -n 5 x.jsonl | gronl -r 2:4                      # read from stdin
```

| Option | Meaning |
|--------|---------|
| `--prefix PREFIX` | Root name (default: `json`) |
| `-r`, `--range A:B` | Only lines with `A <= n < B` (or a single index `n`); indexes are kept |
| `--max-string N` | Truncate strings longer than N characters |
| `--no-sort` | Keep the original key order instead of sorting |
| `--no-header` | Do not print the first line `json = [];` (with `--per-file`, also `json["FILE"] = [];`). Lines such as `json[0] = {};` are still printed |
| `--per-file` | Restart numbering at 0 for each file (`json["FILE"][n]`) |
| `--strict` | Stop with exit status 1 at the first line that is not valid JSON |

- `*.gz` files are read as is
- Multiple files are numbered continuously; `--per-file` restarts at 0 for each file
- A line that is not valid JSON is reported on stderr as `FILE:LINE`; its index is consumed and processing continues (`--strict` stops instead)
- Keys are sorted (`--no-sort` keeps the original order). Numbers are printed exactly as written in the input

## Comparing two files

`gronl --diff A B` prints the differences between two JSONL files as assignments prefixed with `-` (A) and `+` (B).

```console
$ gronl --diff old.jsonl new.jsonl
-json[0].book[2].info.title = "X";
+json[0].book[2].info.title = "Y";
-json[0].book[3] = {};
-json[0].book[3].t = "D";
-json[1] = {};
-json[1].id = "b";
-json[1].n = 1;
```

- `-` lines use paths in A and `+` lines use paths in B, so `grep '^+' | cut -c2-` gives plain gron output
- Objects are compared key by key, and records and arrays are aligned with LCS (longest common subsequence), so an element missing in the middle does not shift the rest. Elements that changed are compared inside when they are similar enough
- Numbers are compared by value (`1.0` equals `1`) and printed as written. Key order is ignored
- In a subtree that exists on only one side, the inner `= {};` / `= [];` lines are omitted; the root of the subtree and empty containers are kept. `json = [];` is not printed
- Exit status: 0 no differences, 1 differences, 2 error. A file that cannot be read stops the comparison with nothing printed. Invalid lines are reported on stderr and skipped (`--strict` stops with status 2, not 1)
- Both files are read into memory

| Option | Meaning |
|--------|---------|
| `--diff` | Compare exactly two files (one of them may be `-` for stdin) |
| `--key PATH` | Pair records by the value at `PATH` (e.g. `id`, `meta.request_id`, `items[0].id`, `["a.b"]`) instead of by order. Duplicated values are paired by occurrence, and records without the key are paired with each other, both with a warning. A record only in B is printed right after the record it follows in B |
| `--exact-numbers` | Compare numbers as written (`1.0` differs from `1`) |
| `--lcs-limit N` | A sequence (records, or one array) longer than N is aligned by index instead of LCS, with a warning (default: 50000) |
| `--collapse` | Print an added or removed object or array as one line, `path = {…};` / `path = […];` (this output cannot be turned back into JSON) |
| `--color` | Color `-` lines red and `+` lines green (also when the output is not a terminal; use `less -R` to page it) |

`--prefix`, `-r` (applied to both files), `--max-string` (applied to display only; when two strings differ only after the cut, the part around the first difference is shown), `--no-sort` and `--strict` also work with `--diff`. `--per-file` does not.

## Development

```bash
uv sync
uv run pytest
```

If the Go version of gron is on your PATH, a test that compares outputs with it also runs (otherwise it is skipped).

## License

[MIT](LICENSE)
