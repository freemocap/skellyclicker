"""Importers from other formats (docs/rewrite/components/01 §Importers, 11 §Migration).

Keep this package's import light: :mod:`.opencv_frames` runs as a subprocess that must not
load PyAV (see there).
"""
