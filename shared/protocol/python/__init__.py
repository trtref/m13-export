# SPDX-License-Identifier: Apache-2.0
"""JIHAD shared wire-protocol Python codecs.

Currently exports the bridge_v1 codec (J-R4.8.1).  Mirror of the C++
implementation at ``embedded/protocols/bridge_v1.hpp``.  Bit-exact parity
is locked by ``py_glue/tests/test_bridge_v1_parity.py``.
"""
