"""A soft, looping tone for the mode shape animation.

Each mode gets a note from the A minor pentatonic scale (mode 1 lowest), played as a
gentle chord (note, fifth, octave) whose loudness swells and fades with the swinging
shape. Every frequency fits a whole number of cycles in the loop, so it repeats
without a click. Pure numpy + the wave module: no Qt here, so it can be tested.
"""

import math
import wave
from pathlib import Path

import numpy as np

RATE = 44100
LOOP_SECONDS = 5.0
# A minor pentatonic from A2 upwards: any of these notes sound well together
PENTATONIC = [110.0, 130.81, 146.83, 164.81, 196.0]


def mode_note(mode_number: int) -> float:
    """Frequency (Hz) of the note for a mode: 1 -> A2, 2 -> C3, ... climbing octaves."""
    k = max(int(mode_number), 1) - 1
    return PENTATONIC[k % 5] * 2 ** (k // 5)


def swing_rate(speed: int) -> float:
    """Swings per second of the viewer's animation at a speed setting (it advances
    0.025 * speed radians every 40 ms)."""
    return 0.025 * speed / 0.040 / (2 * math.pi)


def _whole_cycles(frequency: float) -> float:
    """The nearest frequency with a whole number of cycles in the loop."""
    return max(round(frequency * LOOP_SECONDS), 1) / LOOP_SECONDS


def tone(note: float, swing: float, volume: float = 0.5) -> np.ndarray:
    """One loop of the tone as floats in [-1, 1]."""
    t = np.arange(int(RATE * LOOP_SECONDS)) / RATE
    chord = (np.sin(2 * np.pi * _whole_cycles(note) * t)
             + 0.45 * np.sin(2 * np.pi * _whole_cycles(1.5 * note) * t)       # fifth
             + 0.25 * np.sin(2 * np.pi * _whole_cycles(2.0 * note) * t))      # octave
    # loudness follows the swing: loudest as the shape passes through the middle
    breath = 0.55 + 0.45 * np.cos(2 * np.pi * _whole_cycles(swing) * t) ** 2
    signal = chord * breath
    return volume * signal / np.abs(signal).max()


def write_tone(path, note: float, swing: float, volume: float = 0.5) -> Path:
    """Write the loop as a 16-bit mono WAV file and return its path."""
    samples = (tone(note, swing, volume) * 32767).astype("<i2")
    path = Path(path)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(samples.tobytes())
    return path
