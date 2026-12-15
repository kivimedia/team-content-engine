"""15-Dec-2026: recordings are kept on R2 and nothing here can lose one (Ziv, after the two
24 Nov talks were deleted by a cleanup while their Library cards still needed them)."""

# ruff: noqa: N803 - the fake bucket takes boto3's own argument names
from __future__ import annotations

import importlib.util
import io
import os
import shutil
import time
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "keep_on_r2", Path(__file__).resolve().parents[2] / "scripts" / "keep_on_r2.py")
keep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(keep)


class Missing(Exception):
    response = {"ResponseMetadata": {"HTTPStatusCode": 404}}


class FakeR2:
    """A folder that behaves like the locked bucket: an object is never replaced."""

    def __init__(self, folder: Path, spoil: bool = False) -> None:
        self.folder, self.spoil = folder, spoil

    def _at(self, key: str) -> Path:
        return self.folder / key

    def head_object(self, Bucket, Key):
        if not self._at(Key).is_file():
            raise Missing()

    def upload_file(self, path, Bucket, key, ExtraArgs=None):
        at = self._at(key)
        assert not at.exists(), "the lock refuses a replace"
        at.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, at)
        if self.spoil:
            at.write_bytes(b"broken")

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self._at(Key).read_bytes())}

    def download_file(self, Bucket, key, path):
        shutil.copyfile(self._at(key), path)


@pytest.fixture
def box(tmp_path, monkeypatch):
    root, far = tmp_path / "rec", tmp_path / "r2"
    root.mkdir()
    monkeypatch.setattr(keep, "ROOT", root)
    monkeypatch.setattr(keep, "STATE", tmp_path / "state" / "keep.db")
    monkeypatch.setattr(keep, "OFFLOAD_MIN_BYTES", 10)
    monkeypatch.setenv("TCE_KEEP_MOUNT", "test")
    return root, far


def film(root: Path, rel: str, body: bytes, days: float = 1) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(body)
    at = time.time() - days * 86400
    os.utime(p, (at, at))
    return p


def test_a_deleted_original_comes_back(box):
    root, far = box
    talk = film(root, "agent-talks/ws/t1/talk.mp4", b"the 24 Nov talk")
    con, r2 = keep.db(), FakeR2(far)
    assert keep.copy_all(con, r2, root) == []
    talk.unlink()  # what the 3 Dec cleanup did
    assert keep.heal(con, r2, root, [str(talk)], first=False) == []
    assert talk.read_bytes() == b"the 24 Nov talk"


def test_a_copy_that_reads_back_wrong_does_not_count_and_is_reported(box):
    root, far = box
    film(root, "a/talk.mp4", b"good bytes")
    con = keep.db()
    errors = keep.copy_all(con, FakeR2(far, spoil=True), root)
    assert len(errors) == 1 and "reads back different" in errors[0]
    assert con.execute("select count(*) from copies").fetchone()[0] == 0


def test_a_card_whose_file_is_nowhere_is_an_error(box):
    root, far = box
    errors = keep.heal(keep.db(), FakeR2(far), root, [str(root / "x/talk.mp4")], first=False)
    assert errors == ["a Library card points at a file that is nowhere: x/talk.mp4"]


def test_a_new_render_is_a_new_copy_and_the_first_one_stays(box):
    root, far = box
    con, r2 = keep.db(), FakeR2(far)
    film(root, "s/canonical-edited.mp4", b"first edit", days=2)
    keep.copy_all(con, r2, root)
    film(root, "s/canonical-edited.mp4", b"second edit", days=1)
    assert keep.copy_all(con, r2, root) == []
    assert sorted(p.read_bytes() for p in far.rglob("*.mp4")) == [b"first edit", b"second edit"]


def test_only_a_copied_week_old_video_leaves_the_server_and_still_plays(box):
    root, far = box
    con, r2 = keep.db(), FakeR2(far)
    old = film(root, "s1/canonical.mp4", b"old original bytes", days=8)
    light = film(root, "s1/canonical-edited-preview.mp4", b"old light copy..", days=8)
    new = film(root, "s2/canonical.mp4", b"new original bytes", days=2)
    keep.copy_all(con, r2, root)
    uncopied = film(root, "s3/canonical.mp4", b"never copied bytes", days=9)
    assert keep.offload(con, root, far / keep.PREFIX)[0] == 1
    assert old.is_symlink() and old.is_file() and old.read_bytes() == b"old original bytes"
    assert not any(p.is_symlink() for p in (light, new, uncopied))


def test_an_original_whose_r2_copy_differs_is_left_in_place(box):
    root, far = box
    con, r2 = keep.db(), FakeR2(far)
    old = film(root, "s1/canonical.mp4", b"old original bytes", days=8)
    keep.copy_all(con, r2, root)
    next(far.rglob("*.mp4")).write_bytes(b"rotten")
    with pytest.raises(RuntimeError, match="left in place"):
        keep.offload(con, root, far / keep.PREFIX)
    assert not old.is_symlink() and old.read_bytes() == b"old original bytes"


def test_half_written_files_are_left_alone(box):
    root, _ = box
    for name in (".canonical-edited.rendering.mp4", "x.lock", "y.tmp"):
        film(root, f"s/{name}", b"half")
    film(root, "s/.talk-captions-f1366fc261e2/0001.png", b"scratch")
    film(root, "p/.canonical-pictures/mine.png", b"a picture he chose")
    film(root, "c/clip.mp4", b"joined")
    film(root, "c/000001.part", b"piece")
    film(root, "d/000001.part", b"the only piece")
    rel = {p.relative_to(root).as_posix() for p in keep.local_files(root)}
    assert rel == {"c/clip.mp4", "d/000001.part", "p/.canonical-pictures/mine.png"}


def test_a_new_render_of_a_video_that_lives_on_r2_lands_beside_it_not_on_r2(tmp_path):
    """The edit is a link into the read-only R2 folder: the render must replace the link."""
    from tce.production import media

    far, here = tmp_path / "r2", tmp_path / "rec"
    far.mkdir()
    here.mkdir()
    (far / "canonical-edited~abc.mp4").write_bytes(b"old edit")
    edit = here / "canonical-edited.mp4"
    edit.symlink_to(far / "canonical-edited~abc.mp4")
    assert media.beside(edit) == here / "canonical-edited.mp4"
