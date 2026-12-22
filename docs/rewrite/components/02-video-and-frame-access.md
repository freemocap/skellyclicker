# 02 · Video & Frame Access

[← Plan overview](../README.md)

## Purpose

Guarantee that **the frame the user labels, the frame stored in the dataset, and the frame a model reads are the same pixels**, and that a clicked location means the same thing everywhere. Deliver frames to the frontend quickly enough that labeling feels instant.

This is the component most likely to cause silent, dataset-wide errors, so it is built and verified first (M0).

## Why this is hard

- **Container metadata lies.** `CAP_PROP_FRAME_COUNT` and `nb_frames` are estimates for many files, especially VFR, phone footage, and files with edit lists.
- **Seeking is not frame-accurate by default.** `cv2.VideoCapture.set(CAP_PROP_POS_FRAMES, n)` is known to land on the wrong frame for some codecs and GOP structures. The current app relies on it (`video_handler.py:270`).
- **Browsers are worse.** `<video>.currentTime = t` lands on "a frame near t". `requestVideoFrameCallback` helps but is not exact for VFR or for frames near the end of the stream.
- **Frameworks read video differently.** DLC uses OpenCV sequential reads; Lightning Pose can use NVIDIA DALI; SLEAP uses its own backends (imageio-ffmpeg / OpenCV / `sleap-io`); Ultralytics uses OpenCV. With B-frames, VFR, or a leading discarded packet, they can disagree by a frame.
- **Pixel conventions differ.** "Pixel (0,0)" can mean the top-left corner or the center of the top-left pixel. Browser canvas/SVG uses corners. OpenCV/DLC use centers. YOLO uses normalized `[0,1]` over the full image extent.

## Frame identity

**Definition:** `frame_index` is the 0-based position of a frame in **presentation order** among all frames that PyAV decodes from the video's primary video stream, after the container's edit list is applied. That is what `av.open(path).decode(video=0)` yields, in order.

**The frame index file** (`video_index/<video_id>.parquet`), built once per video by a full demux pass (packets only, no decoding, so it is fast):

| column | meaning |
|--------|---------|
| `frame_index` | 0..N-1 |
| `pts` | presentation timestamp (stream time base) |
| `time_s` | `pts * time_base` |
| `is_keyframe` | whether the packet is a keyframe |
| `seek_pts` | PTS of the nearest keyframe at or before this frame in presentation order (the seek anchor) |
| `dhash`, `content_hash` | per-frame perceptual and exact hashes, filled in by the verification pass |

`seek_pts` is a PTS, not a `frame_index`, because with an edit list the keyframe a frame needs can be a packet the edit list hides: it is decoded but never presented, so it has no `frame_index`. Packets marked discard by the demuxer (`packet.is_discard`) are left out of the frame list but still count as seek anchors.

The index pass also records:
- `frame_count` = number of frames. This is the value stored on the Video; container metadata is only a fallback.
- `is_vfr` = the spread of PTS deltas is larger than a tolerance.
- Warnings: a mismatch between the container `nb_frames` / OpenCV `CAP_PROP_FRAME_COUNT` and the real count; non-monotonic PTS; edit lists; rotation metadata; unusual pixel formats (10-bit, 4:2:2).

During the build, sorting packets by PTS gives presentation order. A **verification decode pass** (optional, run in the background after indexing) decodes every frame, confirms the decoder yields exactly the indexed PTS in order, and stores two 64-bit hashes per frame: a perceptual `dhash` (survives re-encoding and other decoders; coarse, so a shortlist rather than proof) and an exact `content_hash` of the RGB bytes (for comparing two decodes made with our own code). These let the exporter, importer and dataset review check frame identity cheaply ([09](09-dataset-export-and-review.md)). If the packet scan disagrees with the decoder (e.g. packets that hold several frames), the index is **rebuilt from a full decode** and the report says so.

## Image sets

A folder of still images can stand in for a video (`Video.media = "images"`, 01 §Video): a DeepLabCut `labeled-data/<video>/` folder whose video is gone (01 §Importers), or any folder of pictures. It is labeled, reviewed, exported and trained on like video frames.

- **Frame identity:** when the set is indexed, its images (`.png .jpg .jpeg .bmp .tif .tiff`, not hidden) are listed in natural order (`img2` before `img10`), or the importer gives the list. The list is stored in the index (a `file` column in the parquet, `files` in a worker's npz copy) and `frame_index` `i` is the `i`-th file of it, whatever the folder holds later. `pts` is `0..N-1`, the time base 1, the method `images`.
- **One size per set:** images of another size than the first are left out of the index, with a warning (labels are in one pixel grid per video).
- **Decoding:** each image is decoded by PyAV and converted by the same `frame_to_rgb`, in the app and in workers (`FrameReader` reads an image set when its index has `files`). Nothing is seeked; a missing or unreadable image raises `FrameIdentityError`.
- **Verification** decodes every image and stores `dhash`/`content_hash` like for a video. A failure is an error, never a rebuild: re-listing the folder could renumber frames.
- **Fingerprint:** a hash of the images' names and sizes. Rotation is 0 (EXIF orientation is not applied, like rotation metadata on videos), `fps_nominal` is none.
- **Not in synchronized groups:** the images aren't moments in time, so there is nothing to sync. Calibration and multi-view geometry don't apply.
- **Relinking** (01 §Project): the folder must hold every image in the index; a missing folder serves 404 `file_not_found` like a missing video file.

Code: `skellyclicker_frames/images.py` (listing, natural order, `build_image_set_index`, `decode_image`), `index.py`, `reader.py`, `verify.py`; in the app `video/probe.py` (a folder is probed as an image set) and `video/indexer.py` (`index_image_set`). Adding a folder path to a group adds an image set (`POST /groups/{gid}/videos`, "Choose image folder…" in Add recording).

## Exact frame decoding

```python
class FrameReader:
    def get(self, video_id: str, frame_index: int) -> np.ndarray:  # HxWx3 uint8 RGB, source resolution
        ...
```

Algorithm:
1. Look up `pts` and `seek_pts` for the target in the index.
2. If the decoder's last output PTS is in `[seek_pts, pts)` (or within 30 frames before the target), decode forward without seeking. This is the common case when stepping with `d` or playing.
3. Otherwise `container.seek(seek_pts, backward=True, any_frame=False)`, then decode forward until `frame.pts == target_pts`.
4. **Verify**: the decoded frame's `pts` must equal the index `pts`. If the decoder passes the target (some demuxers seek to a later keyframe than asked), retry from up to two earlier keyframes and then from the start of the stream. If the frame still can't be reached, raise `FrameIdentityError`. Never return a "nearby" frame silently.

Pool: one `FrameReader` (open container + decoder state) per video, kept in an LRU of open readers (open file handles are limited). Decoding runs in a thread pool. PyAV releases the GIL during decode.

**Color conversion** happens in one place: `frame.to_ndarray(format="rgb24")`. The same function is used by the frame server, exporters and on-the-fly inference, so color handling (BT.601 vs BT.709 and range) is identical everywhere.

**Rotation metadata.** Phone videos can carry a display rotation. Decision: SkellyClicker works in **stored-frame orientation** (no rotation applied), because that is what OpenCV-based frameworks read. The UI may *display* rotated (a view transform), but coordinates are stored unrotated. A warning appears on import when rotation ≠ 0.

## Pixel coordinate convention

**Canonical:** floating-point `(x, y)` in source-resolution pixels. **The center of the top-left pixel is `(0.0, 0.0)`.** The image spans `[-0.5, W-0.5] × [-0.5, H-0.5]`. x points right, y points down.

This matches OpenCV, DeepLabCut (matplotlib/napari labeling), and the current SkellyClicker (integer click coordinates are pixel centers).

| Consumer | Conversion from canonical | Status |
|----------|---------------------------|--------|
| Frontend canvas/SVG (corner convention) | `x_canvas = x + 0.5` on draw; `x = x_canvas - 0.5` on click | Defined here |
| DeepLabCut / Lightning Pose CSV | identity | Verify with read-back test |
| SLEAP (`sleap-io`) | identity expected; confirm against the `sleap-io` / `sleap-nn` docs and a synthetic test | **Verify** |
| YOLO pose / detect (normalized) | `x_norm = (x + 0.5) / W`, `y_norm = (y + 0.5) / H` | **Verify** with Ultralytics' own loader + plotting |
| OpenCV / anipose geometry | identity | — |

Each exporter declares its conversion in code next to a unit test that uses a **single-bright-pixel synthetic image**: place a label on pixel (37, 52), export, load with the framework's own loader, and assert the coordinate maps back to that pixel's center within 1e-6.

## Frame transport to the frontend

**Decision: the backend serves decoded frames by index over HTTP.** The browser video decoder is not trusted for labeling.

```
GET /api/videos/{video_id}/frames/{frame_index}?format=jpeg|png|webp&quality=92&max_dim=0
→ 200 image/*   headers: X-Frame-Index, X-Frame-PTS, X-Source-Width, X-Source-Height, ETag
```

- `jpeg` at quality 92 is the default. `format=png` is lossless, for pixel-critical labeling (fine detail such as pupil edges). `webp` is available but not the default: at 1080p it took about 30 ms to encode a frame (Pillow, fastest method), most of the 40 ms budget for stepping forward, against about 6 ms for JPEG. The setting is user-selectable ([04](04-labeling-workspace.md#image-adjustments)).
- `max_dim` gives downscaled thumbnails for timeline strips and grid views. **Labeling a downscaled frame is allowed**, because the overlay maps through the known scale (as `sfn26`'s `LabelImageOverlay` does). The frontend fetches full resolution once zoom passes 1:1.
- Responses carry `X-Index-Version`, a digest of the video's frame index, and an `ETag` over `(fingerprint, index version, frame_index, format, quality, max_dim)`. A request with `?v=<index version>` is answered `Cache-Control: immutable`; without it the browser must revalidate (`304` via `If-None-Match`). The version matters because a rebuilt index (verification pass) can make the same URL mean different pixels, and an immutable cache entry would never notice.
- The frontend checks the `X-Frame-Index` header against what it asked for and refuses to place labels on a mismatched image.

**Prefetching.** The frontend asks for a window around the current frame (e.g. −5..+30 while stepping forward; ±2 for every camera in a synchronized group). The backend keeps an **encoded-frame LRU** (bytes) and a small **decoded-frame LRU** (arrays, reused by inference). When requests step forward it decodes the next frames in the background; when they step backward it decodes the 30 frames before the request in one forward pass, so stepping back through a long GOP costs one seek per 30 frames instead of one per frame (1080p long-GOP test: 101 seeks → 5, 23 → 7 ms per step).

**Playback mode.** Smooth real-time playback over HTTP images is expensive at high resolution and frame rate. Two options, both allowed:
1. *Image streaming* (default up to ~1080p30 per view): request frames at the playback rate. Drop frames when behind. Show the frame index actually shown.
2. *Native `<video>` playback*: for fast scrubbing and watching. **When playback pauses, the frontend snaps to an index and loads that frame from the backend before labeling is enabled.** This is the same rule `sfn26` used ("frame unavailable" if the presented frame can't be identified), made strict.

**WebSocket for frames?** Not needed initially. HTTP/2-style keep-alive with parallel requests and browser caching is simpler and debuggable. Revisit only if profiling shows per-request overhead dominating (then: a binary WS channel carrying CBOR frames via the SDK's `@freemocap/client` image decoding).

**WebCodecs (later option).** Demuxing MP4 in the browser (mp4box.js) and decoding with `VideoDecoder` can be frame-exact, because we control the sample order. It would remove backend decode load for local files. It is left out of this plan because it doubles the decode paths that must agree. Reconsider after M2 if latency is a problem.

## Performance

Targets on a typical lab workstation (1080p H.264, local SSD):

| Operation | Target |
|-----------|--------|
| Step ±1 frame (cache hit) | < 16 ms to display |
| Step ±1 frame (sequential decode) | < 40 ms |
| Random seek (long-GOP H.264) | < 250 ms |
| Synchronized 4-camera step | < 60 ms for all views |
| Index build | > 2000 frames/s (packet scan) |

Long-GOP or exotic codecs (HEVC 10-bit, ProRes) that miss the seek target get an **optional proxy**: an all-intra transcode (`-g 1`, high-quality H.264 or MJPEG) into `cache/proxy/`. The proxy is verified frame-by-frame against the original via the per-frame hashes from the verification pass. Proxies are used **only for display**. Exports always decode the original.

## Inference-time alignment

When a framework runs batch inference on a whole video with its own reader ([08](08-inference.md#batch-inference)):
- Compare the framework's output row count with our `frame_count`. If they differ, flag the prediction set as `misaligned` and refuse to overlay it until the user picks a fix.
- Preferred path: the worker gets frames from **our** decoder (`FrameReader` in the worker process, the same code shipped as a small package) and calls the framework's array-level predict API. Alignment is then true by construction. Framework-native video analysis is only a fallback.

## Verification suite

Built in M0. It has to pass before labeling is built on top.

**Synthetic barcode videos** (generated by a test helper with PyAV/ffmpeg):
- Every frame encodes its own index as a binary block pattern (e.g. a 32×4 grid of 16×16 black/white blocks, which survives lossy compression), plus a single bright pixel at a known, frame-dependent location.
- Variants: CFR 30 fps H.264 (no B-frames), H.264 with B-frames and long GOP (250), VFR with jittered timestamps, MP4 with an edit list (leading frames trimmed), HEVC, MJPEG AVI, odd resolution (e.g. 641×479), rotation metadata 90°, 10-bit.

**Checks:**
1. Index: `frame_count` equals the generated count. PTS are monotonic.
2. `FrameReader.get(i)` decodes barcode `i` for random-access, sequential, and reverse access patterns.
3. Frame server: an HTTP fetch of frame `i` decodes to barcode `i` in a headless browser (Playwright), for every format.
4. Exporters: the exported image for `(video, i)` decodes barcode `i`, and the bright pixel lands where the exported label says ([09](09-dataset-export-and-review.md)).
5. Framework readers: each worker env's own video reader (OpenCV, DALI if present, sleap-io) is run on the variants. **Disagreements are recorded as a compatibility table**, not hidden. That table drives the "misaligned" check above.
6. Frontend click mapping: Playwright clicks on the screen location of the bright pixel at zoom levels {fit, 1×, 3.7×, 10×} with arbitrary pans, and the stored label equals the pixel's canonical coordinate within 0.5/zoom px ([04](04-labeling-workspace.md#zoom-pan-and-coordinate-mapping)).

## Module layout

```
backend/skellyclicker/video/
  probe.py          # container/stream metadata, fingerprint
  indexer.py        # index parquet I/O; verification pass → per-frame hashes (rebuild on mismatch)
  server.py         # encode + caches + prefetch
  proxy.py          # optional all-intra proxies
```

The frame-identity code itself is a tiny dependency-light package, `skellyclicker-frames` (`backend/workers/frames/`, depends only on `av` and `numpy`, Python ≥ 3.10), installed into the app and into every framework worker env, so workers decode the exact same way:

```
backend/workers/frames/skellyclicker_frames/
  index.py          # FrameIndex + build_frame_index (packet scan or full decode): the definition of frame_index
  reader.py         # FrameReader (exact seek + verify), ReaderPool
  colors.py         # the single yuv→rgb path
  hashing.py        # dhash, content_hash
  verify.py         # verification decode pass
  images.py         # image sets: a folder of images as frames (§Image sets)
  testing/barcode.py  # synthetic video generator + barcode decoder (here so worker envs can run check 5)
```

The app's `indexer.py` stores the index as parquet and runs the verification pass; `probe.py` reads container metadata and the fingerprint.

## Open questions

- Is any lab footage in formats PyAV/FFmpeg handles poorly (e.g. proprietary camera containers)? ~~Image sequences~~: built as image sets (above).
- ~~Default image format for labeling?~~ Decided: JPEG q92, with PNG as the lossless toggle (WebP encode cost measured too high; see the frame endpoint above).
