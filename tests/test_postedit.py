import pytest

from deepl_translator.postedit import Rule, apply_rules, load_rules


def test_longer_rule_first_and_allow_list():
    rules = [
        Rule("アドバンテージ", "有利"),
        Rule("ディスアドバンテージ", "不利"),
        Rule("スキル", "技能", ["スキルソフト"]),
    ]
    out, stats = apply_rules("ディスアドバンテージとアドバンテージ。スキルとスキルソフト", rules)
    assert out == "不利と有利。技能とスキルソフト"
    assert {r.wrong: n for r, n in stats} == {"アドバンテージ": 1, "ディスアドバンテージ": 1, "スキル": 1}


def test_regex_rule_with_backreference():
    out, _ = apply_rules("専門分野（射撃）と専門分野", [Rule(r"re:専門分野(（[^）]+）)?", r"専門化\1")])
    assert out == "専門化（射撃）と専門化"


def test_load_rules(tmp_path):
    f = tmp_path / "r.tsv"
    f.write_text("# comment\n\nスキル\t技能\tスキルソフト, スキルワイヤー\t備考\n属性\t能力値\n", encoding="utf-8")
    rules = load_rules(f)
    assert [(r.wrong, r.right, r.allow) for r in rules] == [
        ("スキル", "技能", ["スキルソフト", "スキルワイヤー"]),
        ("属性", "能力値", []),
    ]
    assert rules[0].source == "r.tsv:3"


def test_load_rules_rejects_bad_line(tmp_path):
    f = tmp_path / "r.tsv"
    f.write_text("スキル 技能\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_rules(f)
