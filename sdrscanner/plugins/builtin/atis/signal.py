"""Build an ATIS telegram's bit stream and modulate it to an AFSK test signal.

ATIS / DSC-VHF is 1200 baud FSK with tones 1300 Hz ("1") and 2100 Hz ("0"),
frequency-modulated onto the carrier, so on the FM discriminator output it is an
audio-frequency FSK signal. This module produces that discriminator-level signal
for tests, the self-test and the measurement bench; the live decoder uses only
receiver.py and framer.py.
"""

from __future__ import annotations

import numpy as np

from .code import DIVERSITY, PHASING_DX, PHASING_RX, message_chars, symbol_bits

BAUD = 1200.0
MARK_HZ = 1300.0            # binary 1
SPACE_HZ = 2100.0           # binary 0
DOT_BITS = 24               # bit-synchronisation (alternating) preamble
SYNC_REPEAT = 4             # repeats of the Dx phasing symbol for word synchronisation


def telegram_chars(identity: str) -> tuple[list[int], list[int]]:
    """(the message characters, the full transmitted character stream with diversity + sync)."""
    body = message_chars(identity)                  # format, 5 identity chars, EOS, ECC
    stream: list[int] = [PHASING_DX] * SYNC_REPEAT  # word sync
    n = len(body)
    for i in range(n + DIVERSITY):                  # interleaved Dx/Rx pairs (4-slot time diversity)
        dx = body[i] if i < n else PHASING_DX
        rx = PHASING_RX[i] if i < DIVERSITY else body[i - DIVERSITY]
        stream += [dx, rx]
    return body, stream


def telegram_bits(identity: str) -> np.ndarray:
    """The complete transmitted bit sequence (dotting + word sync + interleaved content)."""
    bits: list[int] = [(i + 1) % 2 for i in range(DOT_BITS)]      # 1,0,1,0,... dotting
    _, stream = telegram_chars(identity)
    for ch in stream:
        bits += symbol_bits(ch)
    return np.array(bits, dtype=np.int8)


def modulate(bits: np.ndarray, rate: int = 48_000, baud: float = BAUD, amplitude: float = 0.6,
             mark: float = MARK_HZ, space: float = SPACE_HZ) -> np.ndarray:
    """Continuous-phase FSK of a bit sequence, at discriminator level (float32)."""
    spb = rate / baud
    n = int(round(len(bits) * spb))
    idx = np.minimum((np.arange(n) / spb).astype(int), len(bits) - 1)
    freq = np.where(np.asarray(bits)[idx] > 0, mark, space)
    phase = 2 * np.pi * np.cumsum(freq) / rate
    return (amplitude * np.sin(phase)).astype(np.float32)


def atis_signal(identity: str, rate: int = 48_000, snr_db: float | None = None,
                lead_s: float = 0.03, tail_s: float = 0.03, amplitude: float = 0.6,
                seed: int | None = None, freq_offset: float = 0.0) -> np.ndarray:
    """A full ATIS burst at discriminator level: silence, the telegram, silence, optional noise.

    `freq_offset` shifts both tones (Hz) to model mistuning. `snr_db` adds white noise relative
    to the tone amplitude.
    """
    tone = modulate(telegram_bits(identity), rate, amplitude=amplitude,
                    mark=MARK_HZ + freq_offset, space=SPACE_HZ + freq_offset)
    lead = np.zeros(int(lead_s * rate), dtype=np.float32)
    tail = np.zeros(int(tail_s * rate), dtype=np.float32)
    out = np.concatenate([lead, tone, tail])
    if snr_db is not None:
        rng = np.random.default_rng(seed)
        noise_rms = amplitude / (10 ** (snr_db / 20.0))
        out = out + rng.standard_normal(len(out)).astype(np.float32) * noise_rms
    return out.astype(np.float32)
