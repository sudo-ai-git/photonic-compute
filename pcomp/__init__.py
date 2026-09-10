"""photonic-compute — deterministic photonic compute core for Hermes.

Pillars:
  cmat     — P1 optimized complex-value / coherent phase matrix math
  quant    — P2 fp32 bit-sliced + ADC (optical-to-digital) quant layers
  ringbuf  — P3 ring-buffer memory + sub-ns optical interconnect to the ALU
  phase_registers / bridge — P4 phase-register file (mmap zero-copy) + loopback
             RPC bridge + driver.token_driver wiring all four in token lockstep

Numpy-only, deterministic.  Canonical math lives here (single source of truth);
the Hermes in-process toolset (photonic_compute) imports these modules by path
so plugin, CLI and tests cannot drift apart.
"""
from . import cmat, quant, ringbuf, phase_registers, bridge, driver
from .driver import token_driver

__version__ = "0.1.0"
__all__ = ["cmat", "quant", "ringbuf", "phase_registers", "bridge", "driver",
           "token_driver"]
