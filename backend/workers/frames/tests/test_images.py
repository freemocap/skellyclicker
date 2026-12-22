import numpy as np
import pytest

from skellyclicker_frames.hashing import content_hash
from skellyclicker_frames.images import (
    build_image_set_index,
    frame_number_hint,
    list_images,
    natural_key,
)
from skellyclicker_frames.index import FrameIndexError, build_frame_index, load_npz, save_npz
from skellyclicker_frames.reader import FrameIdentityError, FrameReader
from skellyclicker_frames.testing.barcode import read_barcode, render_frame
from skellyclicker_frames.testing.images import write_image
from skellyclicker_frames.verify import verify_index

W, H = 528, 120  # the smallest barcode frame


@pytest.fixture
def image_set(tmp_path):
    folder = tmp_path / "labeled-data" / "cam0"
    folder.mkdir(parents=True)
    for n in (10, 2, 1):  # natural order: 1, 2, 10
        write_image(folder / f"img{n}.png", render_frame(n, W, H))
    write_image(folder / "small.png", render_frame(5, 600, 120))  # another size: left out
    (folder / "CollectedData_human.csv").write_text("not an image")
    (folder / ".hidden.png").write_bytes(b"")
    return folder


def test_natural_order_and_hints():
    assert sorted(["img10.png", "img2.png", "Img1.png"], key=natural_key) == [
        "Img1.png", "img2.png", "img10.png",
    ]  # fmt: skip
    assert frame_number_hint("img0146.png") == 146
    assert frame_number_hint("cam2_frame12.jpg") == 12
    assert frame_number_hint("picture.png") is None


def test_index_lists_images_of_one_size(image_set):
    assert list_images(image_set) == ["img1.png", "img2.png", "img10.png", "small.png"]
    index = build_frame_index(image_set)
    assert index.is_image_set and index.method == "images"
    assert index.files == ("img1.png", "img2.png", "img10.png")
    assert index.frame_count == 3
    assert "left out" in index.warnings[0]


def test_reader_returns_each_image_exactly(image_set):
    index = build_image_set_index(image_set)
    with FrameReader(image_set, index) as reader:
        for i, n in enumerate((1, 2, 10)):
            rgb = reader.get(i)
            assert rgb.shape == (H, W, 3)
            assert read_barcode(rgb) == n
            np.testing.assert_array_equal(rgb, render_frame(n, W, H))  # PNG is lossless
        with pytest.raises(IndexError):
            reader.get(3)


def test_npz_round_trip_and_verify(image_set, tmp_path):
    index = build_image_set_index(image_set, files=["img10.png", "img1.png"])
    save_npz(index, tmp_path / "i.npz")
    copy = load_npz(tmp_path / "i.npz")
    assert copy.files == ("img10.png", "img1.png")
    result = verify_index(image_set, copy)
    assert result.ok
    assert result.content_hash[0] == content_hash(render_frame(10, W, H))


def test_missing_or_changed_images(image_set):
    index = build_image_set_index(image_set)
    (image_set / "img2.png").unlink()
    with FrameReader(image_set, index) as reader, pytest.raises(FrameIdentityError):
        reader.get(1)
    assert not verify_index(image_set, index).ok


def test_jpeg_images(tmp_path):
    write_image(tmp_path / "a.jpg", render_frame(3, W, H))
    index = build_frame_index(tmp_path)
    with FrameReader(tmp_path, index) as reader:
        assert read_barcode(reader.get(0)) == 3


def test_empty_folder(tmp_path):
    with pytest.raises(FrameIndexError):
        build_frame_index(tmp_path)
