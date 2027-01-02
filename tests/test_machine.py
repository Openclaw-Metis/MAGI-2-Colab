import itertools

import pytest
from conftest import BIG, STANDARD

import machine

JOB = {"shape": "wide", "quality": "draft", "still": False, "seconds": 5.0, "fps": 12.5, "variants": 1, "refs": []}
IMAGE = {"id": "i", "kind": "image", "tag": "@圖片1"}
VIDEO = {"id": "v", "kind": "video", "tag": "@影片1", "duration": 30.0, "width": 896, "height": 512, "sound": True}


def after(job: dict, change: dict) -> dict:
    if "ref" not in change:
        return {**job, **change}
    return {**job, "refs": [{**r, "use": change["use"]} if r["id"] == change["ref"] else r for r in job["refs"]]}


@pytest.mark.parametrize("m", [BIG, STANDARD], ids=["大記憶體", "標準"])
def test_every_suggested_change_is_accepted(m):
    refused = 0
    for quality, seconds, fps, variants, refs in itertools.product(("draft", "standard", "fine"), (5.0, 15.0, 30.0), (12.5, 25), (1, 2, 4), ([], [IMAGE, IMAGE], [VIDEO], [IMAGE, VIDEO])):
        job = {**JOB, "quality": quality, "seconds": seconds, "fps": fps, "variants": variants, "refs": refs}
        if no := machine.refusal(m, job):
            refused += 1
            for option in no["options"]:
                assert machine.refusal(m, after(job, option["set"])) is None, (job, option)
    assert refused


def test_enlarging_needs_room_that_grows_with_the_clip():
    short, long = {**JOB, "quality": "standard"}, {**JOB, "quality": "standard", "seconds": 15.0}
    assert machine.enlarge_need(short) == pytest.approx(20, abs=1)  # 標準 A100 上量到的
    assert machine.enlarge_need(long) > 30  # 以前固定留 30 GB，長片不夠
    assert machine.no_room_to_enlarge(STANDARD, short) is None
    assert "GB" in machine.no_room_to_enlarge({**STANDARD, "ram_gb": 40.0}, long)
