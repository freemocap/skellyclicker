import numpy as np
import pytest

from skellyclicker_frames.index import FrameIndex, build_frame_index
from skellyclicker_frames.reader import FrameIdentityError, FrameReader, ReaderPool
from skellyclicker_frames.testing.barcode import (
    bright_pixel_location,
    find_bright_pixel,
    read_barcode,
)


def _check(reader, video, i):
    rgb = reader.get(i)
    spec = video.spec
    assert rgb.shape == (spec.height, spec.width, 3)
    assert rgb.dtype == np.uint8
    barcode = read_barcode(rgb)
    assert barcode == video.expected_barcodes[i], f"frame_index {i}"
    assert find_bright_pixel(rgb) == bright_pixel_location(barcode, spec.width, spec.height)


@pytest.fixture
def reader(barcode_video):
    with FrameReader(barcode_video.path, build_frame_index(barcode_video.path)) as r:
        yield r


def test_sequential(reader, barcode_video):
    for i in range(barcode_video.frame_count):
        _check(reader, barcode_video, i)
    # Stepping forward never needs more than the initial seek.
    assert reader.seeks == 1


def test_reverse(reader, barcode_video):
    for i in reversed(range(barcode_video.frame_count)):
        _check(reader, barcode_video, i)


def test_random_access(reader, barcode_video):
    rng = np.random.default_rng(0)
    for i in rng.integers(0, barcode_video.frame_count, size=60):
        _check(reader, barcode_video, int(i))


def test_first_last_and_repeats(reader, barcode_video):
    n = barcode_video.frame_count
    for i in [0, n - 1, n - 1, 0, 0, n // 2, n // 2, n // 2 + 1, n // 2 - 1]:
        _check(reader, barcode_video, i)


def test_out_of_range(reader, barcode_video):
    with pytest.raises(IndexError):
        reader.get(barcode_video.frame_count)
    with pytest.raises(IndexError):
        reader.get(-1)


def test_wrong_index_is_refused_not_silently_served(barcode_video):
    index = build_frame_index(barcode_video.path)
    # An index claiming a timestamp no frame has: the reader must refuse, not return a neighbor.
    pts = index.pts.copy()
    if pts[5] - pts[4] > 1:
        pts[5] = (pts[4] + pts[5]) // 2  # between two real frames
    else:
        pts[5] = pts[-1] + 10_000  # past the end of the stream
    bad = FrameIndex(
        pts=pts,
        is_keyframe=index.is_keyframe,
        seek_pts=index.seek_pts,
        time_base=index.time_base,
        method="packets",
    )
    with FrameReader(barcode_video.path, bad) as reader:
        with pytest.raises(FrameIdentityError):
            reader.get(5)
        # The reader still works for valid frames afterwards.
        _check(reader, barcode_video, 6)


def test_reader_pool_evicts_least_recently_used(barcode_video):
    index = build_frame_index(barcode_video.path)
    opened = []

    def open_reader(key):
        opened.append(key)
        return FrameReader(barcode_video.path, index)

    pool = ReaderPool(open_reader, max_open=2)
    a = pool.reader("a")
    pool.reader("b")
    pool.reader("a")  # a is now most recent
    pool.reader("c")  # evicts b
    assert pool.reader("a") is a
    pool.reader("b")
    assert opened == ["a", "b", "c", "b"]
    assert read_barcode(pool.get("a", 1)) == barcode_video.expected_barcodes[1]
    pool.close()


def test_naive_seek_would_be_caught(barcode_video):
    """Canary: the suite must be able to fail. Seeking to a frame's own timestamp and taking
    the first decoded frame (what a naive reader does) lands on the wrong frame in long-GOP
    or B-frame video, and the barcode check sees it."""
    import av

    spec = barcode_video.spec
    if spec.gop < 100:
        pytest.skip("naive seeking only goes wrong reliably in long-GOP video")
    index = build_frame_index(barcode_video.path)
    wrong = 0
    with av.open(str(barcode_video.path)) as container:
        stream = container.streams.video[0]
        for i in [37, 120, 201, 260]:
            container.seek(int(index.pts[i]), stream=stream, backward=True)
            frame = next(container.decode(stream))
            wrong += (
                read_barcode(frame.to_ndarray(format="rgb24")) != barcode_video.expected_barcodes[i]
            )
    assert wrong >= 3
