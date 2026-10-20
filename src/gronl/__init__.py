"""gron for JSONL: n 行目の JSON を `json[n]` から始まる代入文に展開する。"""

from gronl.flatten import Number, flatten, loads

__all__ = ["Number", "flatten", "loads"]
