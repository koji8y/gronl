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
| `--no-header` | Do not print container lines such as `json = [];` |
| `--per-file` | Restart numbering at 0 for each file (`json["FILE"][n]`) |
| `--strict` | Stop with exit status 1 at the first line that is not valid JSON |

- `*.gz` files are read as is
- Multiple files are numbered continuously; `--per-file` restarts at 0 for each file
- A line that is not valid JSON is reported on stderr as `FILE:LINE`; its index is consumed and processing continues (`--strict` stops instead)
- Keys are sorted (`--no-sort` keeps the original order). Numbers are printed exactly as written in the input

## Development

```bash
uv sync
uv run pytest
```

If the Go version of gron is on your PATH, a test that compares outputs with it also runs (otherwise it is skipped).

## Origin

Split out, with its history, from `tools/gronl` in [llm_api_proxy_with_log](https://github.com/koji8y/llm_api_proxy_with_log) using `git subtree split`.

## License

[MIT](LICENSE)
