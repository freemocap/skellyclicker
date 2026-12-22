import numpy as np
import pytest
from skellyclicker.video.indexer import index_video, read_index, verify_video_index, write_index
from skellyclicker.video.probe import fingerprint, probe_video
from skellyclicker_frames.index import FrameIndex, build_frame_index
from skellyclicker_frames.reader import FrameReader
from skellyclicker_frames.testing.barcode import read_barcode


def test_probe_basic(barcode_videos):
    v = barcode_videos["h264_cfr"]
    probe = probe_video(v.path)
    assert (probe.width, probe.height) == (640, 480)
    assert probe.codec == "h264"
    assert probe.fps_nominal == pytest.approx(30)
    assert probe.rotation == 0
    assert probe.warnings == []


def test_probe_rotation_and_pixel_format_warnings(barcode_videos):
    rotated = probe_video(barcode_videos["rotation_90"].path)
    assert rotated.rotation in (90, 270)  # sign convention of the display matrix
    assert any("rotation" in w for w in rotated.warnings)
    # Pixels stay in stored orientation.
    assert (rotated.width, rotated.height) == (640, 480)
    ten_bit = probe_video(barcode_videos["h264_10bit"].path)
    assert any("pixel format" in w for w in ten_bit.warnings)


def test_fingerprint_stable_and_content_sensitive(barcode_videos, tmp_path):
    a = barcode_videos["h264_cfr"].path
    assert fingerprint(a, 3.0) == fingerprint(a, 3.0)
    copy = tmp_path / "copy.mp4"
    copy.write_bytes(a.read_bytes())
    assert fingerprint(copy, 3.0) == fingerprint(a, 3.0)  # same content, other path
    assert fingerprint(barcode_videos["odd_resolution"].path, 3.0) != fingerprint(a, 3.0)


def test_container_frame_count_mismatch_is_reported(barcode_videos, tmp_path):
    v = barcode_videos["h264_edit_list"]
    probe = probe_video(v.path)
    report = index_video(v.path, tmp_path / "idx.parquet", probe)
    assert report.frame_count == v.frame_count
    assert probe.container_frame_count != v.frame_count  # the container overcounts
    assert any("container reports" in w for w in report.warnings)


@pytest.mark.parametrize("name", ["h264_cfr", "h264_vfr", "h264_edit_list", "mjpeg_avi"])
def test_index_round_trip_and_verify(barcode_videos, tmp_path, name):
    v = barcode_videos[name]
    path = tmp_path / "idx.parquet"
    report = index_video(v.path, path)
    assert not report.verified
    stored = read_index(path)
    assert stored.dhash is None
    original = build_frame_index(v.path)
    np.testing.assert_array_equal(stored.index.pts, original.pts)
    np.testing.assert_array_equal(stored.index.seek_pts, original.seek_pts)
    assert stored.index.time_base == original.time_base
    assert stored.index.hidden_packets == original.hidden_packets

    report = verify_video_index(v.path, path)
    assert report.verified and report.method == "packets"
    stored = read_index(path)
    assert stored.verified and len(stored.content_hash) == v.frame_count
    # The stored index drives a reader correctly.
    with FrameReader(v.path, stored.index) as reader:
        assert read_barcode(reader.get(v.frame_count - 1)) == v.expected_barcodes[-1]


def test_verify_rebuilds_a_wrong_packet_index(barcode_videos, tmp_path):
    v = barcode_videos["h264_cfr"]
    good = build_frame_index(v.path)
    # Simulate a packet scan that missed the last frame.
    bad = FrameIndex(
        pts=good.pts[:-1],
        is_keyframe=good.is_keyframe[:-1],
        seek_pts=good.seek_pts[:-1],
        time_base=good.time_base,
        method="packets",
    )
    path = tmp_path / "idx.parquet"
    write_index(bad, path)
    report = verify_video_index(v.path, path)
    assert report.method == "decode"
    assert report.frame_count == v.frame_count
    assert any("rebuilt" in w for w in report.warnings)
