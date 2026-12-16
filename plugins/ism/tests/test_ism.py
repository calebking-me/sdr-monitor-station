"""ISM pulse analysis: noise is not a packet."""

from __future__ import annotations

import numpy as np

from ism.pulses import analyse


def test_ism_rejects_noise_like_packets():
    rng = np.random.default_rng(3)
    assert analyse(list(rng.integers(5, 60, 30)), list(rng.integers(5, 60, 30)), 48000) is None
    assert analyse([20, 20, 20], [20, 20, 20], 48000) is None
