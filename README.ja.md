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
| `--no-header` | 先頭の `json = [];` の行を出さない (`--per-file` では `json["FILE"] = [];` の行も)。`json[0] = {};` のような行は出す |
| `--per-file` | ファイルごとに番号を 0 から振り直す (`json["FILE"][n]`) |
| `--strict` | JSON として読めない行があれば、そこで終了ステータス 1 で止まる |

- `*.gz` はそのまま読める
- 複数ファイルは通し番号。`--per-file` でファイルごとに 0 から振り直す
- JSON として読めない行は標準エラーに `FILE:行番号` を出し、番号は消費して続ける (`--strict` で止める)
- キーはソートする (`--no-sort` で元の順)。数値は元の表記のまま出す

## 2 つのファイルを比べる

`gronl --diff A B` で、2 つの JSONL の差分を、先頭に `-` (A) / `+` (B) を付けた代入文で出す。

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

- `-` の行には A でのパス、`+` の行には B でのパスを書く。`grep '^+' | cut -c2-` とすれば普通の gron の出力になる
- オブジェクトは同じキー同士で比べ、record と配列は LCS (最長共通部分列) で対応付ける。途中の要素が無くなっても、後ろがずれて差分になることはない。変わった要素は、似ていれば中まで比べる
- 数値は値で比べる (`1.0` と `1` は同じ)。表示は元の表記のまま。キーの順番は無視する
- 片方にしか無い部分木では、中の `= {};` / `= [];` の行を省く。部分木の根の行と、中身が空の入れ物の行は残す。`json = [];` は出さない
- 終了ステータス: 0 = 差分なし、1 = 差分あり、2 = エラー。読めないファイルがあれば、何も出さずに終了する。JSON として読めない行は標準エラーに出して飛ばす (`--strict` では 1 ではなく 2 で止まる)
- 両方のファイルをメモリに読み込む

| オプション | 意味 |
|------------|------|
| `--diff` | ちょうど 2 つのファイルを比べる (片方は標準入力 `-` でもよい) |
| `--key PATH` | record を順番ではなく `PATH` の値で対応付ける (例: `id`、`meta.request_id`、`items[0].id`、`["a.b"]`)。値が重複していれば出現順に組にし、キーが無い record 同士も組にする (どちらも警告を出す)。B にしか無い record は、B でその直前にある record の後に出す |
| `--exact-numbers` | 数値を書かれた表記のまま比べる (`1.0` と `1` は違う) |
| `--lcs-limit N` | 要素数が N を超える列 (record の列、または 1 つの配列) は、LCS ではなく番号で対応付けて警告を出す (既定は 50000) |
| `--collapse` | 追加・削除されたオブジェクトや配列を、`path = {…};` / `path = […];` の 1 行で出す (この出力は JSON に戻せない) |
| `--color` | `-` の行を赤、`+` の行を緑にする (出力先が端末でなくても色を付ける。ページャーで見るなら `less -R`) |

`--prefix`、`-r` (両方のファイルに適用)、`--max-string` (表示だけに適用。切った後ろにしか違いが無いときは、最初に違う位置の前後を見せる)、`--no-sort`、`--strict` は `--diff` でも使える。`--per-file` は使えない。

## 開発

```bash
uv sync
uv run pytest
```

Go 版 gron が PATH にあれば、出力を比べるテストも動く (無ければスキップ)。

## ライセンス

[MIT](LICENSE)
