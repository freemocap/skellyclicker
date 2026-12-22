"""Calibration and multi-view geometry (docs/rewrite/components/05).

numpy only: OpenCV must not be imported into the backend process (its FFmpeg clashes with
PyAV's), so projection, undistortion and triangulation follow OpenCV's formulas here, and the
browser port (``frontend/src/features/geometry/camera-geometry.ts``) follows the same ones.
"""
