#!/usr/bin/env python3
"""photonic_compute_verify — verify photonic-compute plugin integrity.

Calls ComputeTools.verify() and prints the result.
"""
from __future__ import annotations
import sys
from pathlib import Path

sys.path.insert(0, str(Path.home()))

from photonic_pipeline import PhotonicPipeline  # type: ignore

pp = PhotonicPipeline()
r = pp.compute.verify()
print(r)
