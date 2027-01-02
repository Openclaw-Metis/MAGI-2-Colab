import pytest

import graph

JOB = {"id": "j", "prompt": "@圖片1拿著@圖片3。", "shape": "wide", "quality": "draft", "still": False, "seconds": 5.0, "fps": 12.5, "steps": 8, "seed": 1, "variants": 1, "refs": []}


def links(node: dict) -> list[str]:
    return [v[0] for v in node["inputs"].values() if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int)]


@pytest.mark.parametrize("variants", [1, 4])
@pytest.mark.parametrize("refs", [0, 1, 10, 11, 14])
def test_every_reference_and_version_gets_its_own_node(refs, variants):
    job = {**JOB, "variants": variants, "first_frame": "a.png", "last_frame": "b.png", "own_sound": "c.wav",
           "refs": [{"tag": f"@圖片{i + 1}"} for i in range(refs)], "references": [("image", f"/r{i}.png", False) for i in range(refs)]}
    g = graph.build(job, "m", "c", True)
    used = {path for n in g.values() if n["class_type"] == "MAGI2W4A8ReferenceMedia" for path in [n["inputs"]["image_path"]]}
    assert used == {f"/r{i}.png" for i in range(refs)}
    assert [n for n in g if n.startswith("save_")] == [f"save_{i}" for i in range(variants)]
    assert all(link in g for node in g.values() for link in links(node))


def test_two_nodes_with_the_same_name_are_refused():
    g = graph.Workflow()
    g.add("x", "A")
    with pytest.raises(ValueError):
        g.add("x", "B")


def test_preload_and_render_use_the_model_they_are_given():
    for model in ("一版", "另一版"):  # 以前在匯入時就定下來，換了版本還是讀舊的
        assert graph.preload(model, "c", {})["model"]["inputs"]["model"] == model
        assert graph.build(JOB, model, "c", True)["model"]["inputs"]["model"] == model


def test_tags_follow_the_material_when_one_is_taken_away():
    prompt = "@圖片1走向@圖片3，背景是@圖片 2，配@聲音1"
    assert graph.to_model_prompt(prompt, ["@圖片1", "@圖片2", "@圖片3", "@聲音1"]) == "figure_1 走向 figure_3 ，背景是 figure_2 ，配 audio_1"
    assert graph.to_model_prompt(prompt, ["@圖片1", "@圖片3", "@聲音1"]) == "figure_1 走向 figure_2 ，背景是 圖片 ，配 audio_1"


def test_missing_wrong_and_repeated_tags_get_a_free_number():
    refs = [{"tag": "@圖片2"}, {"tag": None}, {"tag": "@圖片2"}, {"tag": "@圖片1"}]
    graph.fill_tags(refs, ["image", "image", "image", "audio"])
    assert [r["tag"] for r in refs] == ["@圖片2", "@圖片1", "@圖片3", "@聲音1"]
