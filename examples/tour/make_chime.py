"""Generate the TIDE entrance chime with Python's standard library.

Run python examples/tour/make_chime.py from the repository root.
"""

import math
import struct
import wave
from pathlib import Path

RATE = 16_000
DURATION = 4.8
PEAK = 0.38
OUTPUT = Path(__file__).resolve().parents[2] / "src/omnimind/_tour/assets/chime.wav"

# Each resonant mode has a frequency ratio, gain, attack and decay (seconds).
# The short upper modes give the first strike a wooden mallet sound. A close
# pair of longer resonances lends the second note a slow shimmer as it fades.
WOOD = (
    (1.000, 1.00, 0.005, 0.61),
    (2.004, 0.21, 0.004, 0.30),
    (4.013, 0.18, 0.002, 0.12),
    (9.610, 0.04, 0.001, 0.04),
)
GLASS = (
    (1.0000, 1.00, 0.009, 0.81),
    (1.0013, 0.14, 0.064, 0.90),
    (2.0060, 0.15, 0.007, 0.46),
    (2.7370, 0.11, 0.004, 0.32),
    (5.4030, 0.06, 0.002, 0.14),
    (8.9280, 0.02, 0.001, 0.05),
)


def render() -> bytes:
    signal = [0.0] * round(RATE * DURATION)
    d4 = 440 * 2 ** (-7 / 12)
    for onset, pitch, level, modes in ((0.12, d4, 1.0, WOOD), (1.08, 440, 0.82, GLASS)):
        start = round(RATE * onset)
        for ratio, gain, attack, decay in modes:
            omega = math.tau * pitch * ratio
            for i in range(start, len(signal)):
                t = (i - start) / RATE
                envelope = -math.expm1(-t / attack) * math.exp(-t / decay)
                signal[i] += level * gain * envelope * math.sin(omega * t)

    # A few quiet early reflections give both notes the same room.
    room = signal.copy()
    for delay, gain in ((0.031, 0.105), (0.049, 0.071), (0.083, 0.043), (0.131, 0.028)):
        lag = round(delay * RATE)
        for i in range(lag, len(signal)):
            room[i] += gain * signal[i - lag]

    fade = round(0.85 * RATE)
    for i in range(fade):
        room[-1 - i] *= math.sin(math.pi * i / (2 * fade)) ** 2
    scale = PEAK * 32767 / max(map(abs, room))
    return struct.pack(f"<{len(room)}h", *(round(x * scale) for x in room))


if __name__ == "__main__":
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(OUTPUT), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(render())
