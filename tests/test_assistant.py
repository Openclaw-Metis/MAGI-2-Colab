import assistant


def test_dropped_lines_are_found():
    idea = "阿伯說「趁熱吃」，女孩回『多少錢？』，招牌寫“老王麵”。再說一次「趁熱吃」"
    assert assistant.dropped_quotes(idea, "對白｜阿伯：「趁熱吃。」\n對白｜女孩：「多少錢」\n招牌「老王麵」") == []
    assert assistant.dropped_quotes(idea, "對白｜女孩：「多少錢？」") == ["趁熱吃", "老王麵"]


def test_writer_is_told_how_much_of_the_material_is_used():
    ref = {"tag": "@影片1", "role": "動作", "seen": "站起來"}
    assert "前 5 秒" in assistant._context({"references": [{**ref, "use": 5.0}]})
    assert "只用這段素材" not in assistant._context({"references": [{**ref, "use": None}]})


def test_rules_contain_no_sample_person():
    assert "眼鏡" not in assistant.FORMAT and "瀏海" not in assistant.FORMAT  # 範例會被照抄進每一支片
