"""Frame-exact video decoding shared by the SkellyClicker app and its model workers.

This package is installed into framework worker environments that may run
Python 3.10, so it must stay 3.10-compatible and depend only on av + numpy.
See docs/rewrite/components/02-video-and-frame-access.md.
"""

__version__ = "0.1.0.dev0"
