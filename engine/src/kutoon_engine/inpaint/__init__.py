"""Erase the source text from the artwork ("去字") so the translation can be typeset on top.

Measured on the sample chapter (2026-11-05):
- text inside white bubbles: filling the glyph pixels with the bubble colour is exact and instant;
- SFX / captions drawn over artwork: LaMa (big-lama ONNX, 512x512) on a crop around the box
  rebuilds skin, gradients and panel borders cleanly in about 1.2 s per region on CPU.
"""
