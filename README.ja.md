# gronl

[English](README.md) | 日本語

JSONL 用の [gron](https://github.com/tomnomnom/gron)。n 行目 (空行を除いて 0 から数える) の JSON を `json[n]` から始まる代入文に展開するので、
どの記録のどのパスに値があるかを grep で探せる。標準ライブラリだけで動く。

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

## インストール

```bash
uv tool install .            # このディレクトリから PATH に gronl を入れる
uv add git+<このリポジトリの URL>   # ほかのプロジェクトの依存に入れる (uv run gronl ...)
```

このディレクトリでは `uv run gronl` で使える。

## 使い方

```bash
gronl x.jsonl | grep -i usage
gronl --max-string 80 -r 10:20 logs/*.jsonl*     # 長い文字列を省略、10〜19 件目だけ
gronl --per-file logs/*.jsonl | grep '\.status = 5'   # ファイルごとに json["FILE"][n]
tail -n 5 x.jsonl | gronl -r 2:4                 # 標準入力から読む
```

| オプション | 意味 |
|------------|------|
| `--prefix PREFIX` | ルートの名前 (既定は `json`) |
| `-r`, `--range A:B` | `A <= n < B` の行だけ出す (単独の `n` も可)。番号は元のまま |
| `--max-string N` | N 文字より長い文字列を省略する |
| `--no-sort` | キーをソートせず元の順で出す |
| `--no-header` | `json = [];` のようなコンテナの行を出さない |
| `--per-file` | ファイルごとに番号を 0 から振り直す (`json["FILE"][n]`) |
| `--strict` | JSON として読めない行があれば、そこで終了ステータス 1 で止まる |

- `*.gz` はそのまま読める
- 複数ファイルは通し番号。`--per-file` でファイルごとに 0 から振り直す
- JSON として読めない行は標準エラーに `FILE:行番号` を出し、番号は消費して続ける (`--strict` で止める)
- キーはソートする (`--no-sort` で元の順)。数値は元の表記のまま出す

## 開発

```bash
uv sync
uv run pytest
```

Go 版 gron が PATH にあれば、出力を比べるテストも動く (無ければスキップ)。

## 由来

[llm_api_proxy_with_log](https://github.com/koji8y/llm_api_proxy_with_log) の `tools/gronl` から、`git subtree split` で履歴ごと切り出した。

## ライセンス

[MIT](LICENSE)
