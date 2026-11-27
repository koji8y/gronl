"""gron for JSONL: n 行目の JSON を `json[n]` から始まる代入文に展開する。"""

from gronl.diff import diff, diff_records
from gronl.flatten import Number, flatten, loads

__all__ = ["Number", "diff", "diff_records", "flatten", "loads"]
