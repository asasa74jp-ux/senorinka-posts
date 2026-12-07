import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 診断のテストは、運用者の文面（質問数・文言）に左右されないよう、固定の3問で行う
TEST_QUESTIONS = [
    {"順番": 1, "質問文": "今、彼とはどのような関係ですか？", "選択肢": "お付き合い中/片思い", "記録名": "関係"},
    {"順番": 2, "質問文": "最後に連絡を取ったのは、いつごろですか？", "選択肢": "1週間以内/1か月以内", "記録名": ""},
    {"順番": 3, "質問文": "いちばん知りたいことを、1つだけ教えてください", "選択肢": "", "記録名": "知りたいこと"},
]


def test_tables():
    from bot.content import load_default_tables

    tables = load_default_tables()
    tables["診断質問"] = [dict(q) for q in TEST_QUESTIONS]
    return tables
