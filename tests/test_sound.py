"""The mode viewer's soothing tone: right notes, a seamless loop, no clipping."""

import wave

import numpy as np
import pytest

from opensees_gui.gui.sound import (LOOP_SECONDS, RATE, mode_note, swing_rate, tone,
                                    write_tone)


def test_notes_climb_the_pentatonic_scale():
    assert [mode_note(k) for k in (1, 2, 3, 4, 5)] == [110.0, 130.81, 146.83, 164.81, 196.0]
    assert mode_note(6) == pytest.approx(220.0)              # next octave
    assert mode_note(11) == pytest.approx(440.0)


def test_main_pitch_is_the_mode_note():
    s = tone(mode_note(3), swing_rate(6))
    spectrum = np.abs(np.fft.rfft(s))
    freqs = np.fft.rfftfreq(len(s), 1 / RATE)
    assert freqs[spectrum.argmax()] == pytest.approx(mode_note(3), abs=0.2)


def test_loop_is_seamless_and_never_clips():
    s = tone(mode_note(1), swing_rate(6), volume=0.5)
    assert len(s) == int(RATE * LOOP_SECONDS)
    assert np.abs(s).max() == pytest.approx(0.5)              # volume respected
    # wrapping from the last sample to the first is no bigger a step than any other
    steps = np.abs(np.diff(s))
    assert abs(s[0] - s[-1]) <= steps.max() * 1.01


def test_wav_file(tmp_path):
    path = write_tone(tmp_path / "t.wav", 220.0, 1.0)
    with wave.open(str(path)) as f:
        assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (1, 2, RATE)
        assert f.getnframes() == int(RATE * LOOP_SECONDS)
