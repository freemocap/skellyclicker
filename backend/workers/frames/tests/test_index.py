import numpy as np
import pytest

from skellyclicker_frames.index import FrameIndexError, build_frame_index
from skellyclicker_frames.verify import verify_index


def test_frame_count_matches_generated(barcode_video):
    index = build_frame_index(barcode_video.path)
    assert index.method == "packets"
    assert index.frame_count == barcode_video.frame_count


def test_index_invariants(barcode_video):
    index = build_frame_index(barcode_video.path)
    assert np.all(np.diff(index.pts) > 0)
    assert np.all(index.seek_pts <= index.pts)
    assert index.is_keyframe[index.pts == index.seek_pts].all()
    assert len(index.to_columns()["frame_index"]) == index.frame_count


def test_vfr_detected_only_for_vfr_variant(barcode_video):
    index = build_frame_index(barcode_video.path)
    assert index.is_vfr() == (barcode_video.spec.vfr_jitter > 0)


def test_edit_list_hides_packets(barcode_video):
    index = build_frame_index(barcode_video.path)
    if barcode_video.spec.trim_start_frames:
        assert index.hidden_packets > 0
        assert index.warnings
        # The keyframe for the first frames is hidden by the edit list, so their seek
        # anchor is not the PTS of any indexed frame.
        assert index.frame_index_of_pts(int(index.seek_pts[0])) is None
    else:
        assert index.hidden_packets == 0


def test_packet_index_agrees_with_decode_index(barcode_video):
    packets = build_frame_index(barcode_video.path, method="packets")
    decoded = build_frame_index(barcode_video.path, method="decode")
    np.testing.assert_array_equal(packets.pts, decoded.pts)
    np.testing.assert_array_equal(packets.seek_pts, decoded.seek_pts)
    assert packets.time_base == decoded.time_base


def test_verification_pass(barcode_video):
    index = build_frame_index(barcode_video.path)
    result = verify_index(barcode_video.path, index)
    assert result.ok, result.message
    assert result.decoded_count == barcode_video.frame_count
    assert len(result.dhash) == len(result.content_hash) == index.frame_count
    # Every frame differs (barcode + bright pixel), so exact hashes are all distinct.
    assert len(np.unique(result.content_hash)) == index.frame_count


def test_verification_detects_wrong_index(barcode_video):
    index = build_frame_index(barcode_video.path)
    shifted = type(index)(
        pts=index.pts[1:],
        is_keyframe=index.is_keyframe[1:],
        seek_pts=index.seek_pts[1:],
        time_base=index.time_base,
        method=index.method,
    )
    result = verify_index(barcode_video.path, shifted)
    assert not result.ok
    assert result.first_mismatch == 0


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_frame_index(tmp_path / "nope.mp4")


def test_no_video_stream(tmp_path):
    import av

    path = tmp_path / "audio.wav"
    with av.open(str(path), "w") as c:
        s = c.add_stream("pcm_s16le", rate=8000)
        frame = av.AudioFrame.from_ndarray(
            np.zeros((1, 800), dtype=np.int16), format="s16", layout="mono"
        )
        frame.sample_rate = 8000
        for p in s.encode(frame):
            c.mux(p)
    with pytest.raises(FrameIndexError):
        build_frame_index(path)
