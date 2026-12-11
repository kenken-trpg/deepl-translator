"""訳文の後処理: 置換ルール（TSV）で訳語を統一する。

ルールファイルの形式（タブ区切り、`#` で始まる行と空行は無視）::

    誤<TAB>正<TAB>許容（カンマ区切り・省略可）<TAB>備考（省略可）

- `誤` は部分一致で探す。`re:` で始めると正規表現として扱う（`正` では `\\1` などの後方参照が使える）。
- `許容` に挙げた語の中に現れる `誤` は置換しない（例: 誤=スキル, 許容=スキルソフト）。
- ルールは誤の長い順に適用する（`ディスアドバンテージ` を `アドバンテージ` より先に）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Rule:
    wrong: str
    right: str
    allow: list[str] = field(default_factory=list)
    note: str = ""
    source: str = ""  # ファイル名:行番号

    @property
    def is_regex(self) -> bool:
        return self.wrong.startswith("re:")

    def pattern(self) -> re.Pattern[str]:
        return re.compile(self.wrong[3:] if self.is_regex else re.escape(self.wrong))

    @property
    def sort_key(self) -> int:
        return len(self.wrong[3:] if self.is_regex else self.wrong)


def load_rules(path: str | Path) -> list[Rule]:
    path = Path(path)
    rules: list[Rule] = []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        cols = raw.split("\t")
        if len(cols) < 2 or not cols[0]:
            raise ValueError(f"{path}:{n}: 「誤<TAB>正」の形式ではありません: {raw!r}")
        allow = [a.strip() for a in cols[2].split(",") if a.strip()] if len(cols) > 2 else []
        note = cols[3].strip() if len(cols) > 3 else ""
        rule = Rule(cols[0], cols[1], allow, note, f"{path.name}:{n}")
        try:
            rule.pattern()
        except re.error as e:
            raise ValueError(f"{path}:{n}: 正規表現が不正です: {e}") from e
        rules.append(rule)
    return rules


def _protected_spans(text: str, allow: list[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for word in allow:
        start = 0
        while (i := text.find(word, start)) != -1:
            spans.append((i, i + len(word)))
            start = i + 1
    return spans


def apply_rule(text: str, rule: Rule) -> tuple[str, int]:
    """1 ルールを適用し、(置換後テキスト, 置換件数) を返す。"""
    spans = _protected_spans(text, rule.allow)
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        if any(s <= m.start() and m.end() <= e for s, e in spans):
            return m.group(0)
        count += 1
        return m.expand(rule.right) if rule.is_regex else rule.right

    return rule.pattern().sub(repl, text), count


def apply_rules(text: str, rules: list[Rule]) -> tuple[str, list[tuple[Rule, int]]]:
    """全ルールを誤の長い順に適用し、(置換後テキスト, [(ルール, 件数)]) を返す。"""
    stats: list[tuple[Rule, int]] = []
    for rule in sorted(rules, key=lambda r: -r.sort_key):
        text, n = apply_rule(text, rule)
        stats.append((rule, n))
    return text, stats
