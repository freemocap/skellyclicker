import pytest

from skellyclicker_frames.testing.barcode import (
    BARCODE_ORIGIN,
    BLOCK_SIZE,
    BarcodeError,
    bright_pixel_location,
    find_bright_pixel,
    read_barcode,
    render_frame,
)


@pytest.mark.parametrize("index", [0, 1, 2, 255, 256, 12_345, 2**31, 2**32 - 1])
def test_render_read_round_trip(index):
    image = render_frame(index, 640, 480)
    assert read_barcode(image) == index
    assert find_bright_pixel(image) == bright_pixel_location(index, 640, 480)


def test_bright_pixel_is_exactly_one_pixel():
    image = render_frame(3, 641, 479)
    x, y = bright_pixel_location(3, 641, 479)
    below = image[BARCODE_ORIGIN[1] + 4 * BLOCK_SIZE :]
    assert below.max(axis=2).astype(bool).sum() == 1
    assert image[y, x].tolist() == [255, 255, 255]


def test_bright_pixel_locations_vary_and_stay_in_frame():
    locations = {bright_pixel_location(i, 641, 479) for i in range(300)}
    assert len(locations) > 250
    assert all(0 <= x < 641 and 0 <= y < 479 for x, y in locations)


def test_corrupted_barcode_is_detected():
    image = render_frame(5, 640, 480)
    x0, y0 = BARCODE_ORIGIN
    # Flip one bit in row 0 only: rows now disagree.
    block = image[y0 : y0 + BLOCK_SIZE, x0 : x0 + BLOCK_SIZE]
    block[...] = 255 - block
    with pytest.raises(BarcodeError):
        read_barcode(image)


def test_frame_too_small():
    with pytest.raises(ValueError):
        render_frame(0, 320, 240)
