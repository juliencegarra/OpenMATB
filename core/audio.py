# Copyright 2023-2026, by Julien Cegarra & Benoît Valéry. All rights reserved.
# Institut National Universitaire Champollion (Albi, France).
# License : CeCILL, version 2.1 (see the LICENSE file)

"""Audio helpers shared by desktop and browser.

In the browser, pyglet decodes sounds asynchronously with the Web Audio API and its
player does not play sounds back to back (one decoded buffer per player, a stopped buffer
can't be restarted). SequencePlayer hides these differences: on desktop it plays them
with a single gapless player; in the browser it chains one AudioPlayer per sound.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyglet.clock

from core.platform import IS_WEB
from core.pyglet_compat import AudioPlayer, gapless_player, load_audio

_cache: dict[str, Any] = dict()

# Browser: how often, and how long at most (seconds), a sound waits for the end of its decoding
DECODING_POLL_INTERVAL: float = 0.01
DECODING_TIMEOUT: float = 3.0


def load_sound(path: Path) -> Any:
    """Load (and cache) a static sound. Cached sources can be played by several players."""
    key: str = str(path)
    if key not in _cache:
        _cache[key] = load_audio(key, streaming=False)
    return _cache[key]


def allow_fast_playback(max_speed: float) -> None:
    """Windows: pyglet creates its XAudio2 voices for a pitch (speed) of 2 at most. Call it before any sound is
    played (the voices are reused). The other drivers (OpenAL, PulseAudio, the browser) have no such limit."""
    try:
        from pyglet.media.drivers.xaudio2.interface import XAudio2Driver
    except Exception:  # Not on Windows (or another pyglet version)
        return
    XAudio2Driver.max_frequency_ratio = max(XAudio2Driver.max_frequency_ratio, float(max_speed))


def preload_sounds(folder: Path) -> None:
    """Load every .wav of a folder, so that decoding (asynchronous in the browser) is done in advance."""
    for wav_path in sorted(folder.glob("*.wav")):
        try:
            load_sound(wav_path)
        except Exception:
            pass


class SequencePlayer:
    """Play a list of sounds one after the other. Exposes the subset of the Player API used by OpenMATB."""

    def __init__(
        self, sources: list[Any], sequential: bool = IS_WEB, *, on_start: Callable[[], None] | None = None
    ) -> None:
        self._sources: list[Any] = list(sources)
        self._sequential: bool = sequential
        self._on_start = on_start
        self._volume: float = 1.0
        self._pitch: float = 1.0  # The playback speed too (e.g. a replay played faster)
        self._index: int = 0  # Sequential mode: index of the sound being played
        self._playing: bool = False
        self._player: Any = None

        if not self._sequential:
            self._player = gapless_player(self._sources)

    @property
    def source(self) -> Any:
        """The sound being played, or None once the whole sequence has been played."""
        if not self._sequential:
            return self._player.source
        return self._sources[self._index] if self._index < len(self._sources) else None

    @property
    def volume(self) -> float:
        return self._volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._volume = value
        if self._player is not None:
            self._player.volume = value

    @property
    def pitch(self) -> float:
        return self._pitch

    @pitch.setter
    def pitch(self, value: float) -> None:
        self._pitch = value
        if self._player is not None:
            self._player.pitch = value

    def play(self) -> None:
        if not self._sequential:
            self._player.play()
            if self._on_start is not None and self.source is not None:
                self._on_start()
        elif not self._playing and self.source is not None:
            self._playing = True
            self._start_current()

    def pause(self) -> None:
        if not self._sequential:
            self._player.pause()
        else:
            # A Web Audio buffer can't be resumed: the current sound restarts on play()
            self._playing = False
            self._stop_current()

    def delete(self) -> None:
        self._playing = False
        self._stop_current() if self._sequential else self._player.delete()
        self._player = None

    # ---- Sequential mode ----

    def _start_current(self) -> None:
        self._decoding_wait = 0.0
        self._start_when_decoded(0)

    def _start_when_decoded(self, dt: float) -> None:
        if not self._playing:
            return
        # Browser sounds are decoded asynchronously, and a sound played before the end of its decoding is
        # silently skipped (pyglet starts an empty buffer): wait for it (e.g. a prompt just after loading)
        self._decoding_wait += dt
        decoded = getattr(self.source, "audio_buffer", True) is not None
        if not decoded and self._decoding_wait < DECODING_TIMEOUT:
            pyglet.clock.schedule_once(self._start_when_decoded, DECODING_POLL_INTERVAL)
            return

        self._player = AudioPlayer()
        self._player.volume = self._volume
        self._player.pitch = self._pitch
        self._player.push_handlers(on_player_eos=self._on_player_eos)
        self._player.queue(self.source)
        self._player.play()
        if decoded and self._on_start is not None:
            self._on_start()

    def _stop_current(self) -> None:
        pyglet.clock.unschedule(self._start_when_decoded)
        if self._player is not None:
            self._player.remove_handlers(on_player_eos=self._on_player_eos)
            self._player.pause()
            self._player.delete()
            self._player = None

    def _on_player_eos(self) -> None:
        # This sound has been played, even if the sequence is paused before _next (it was played again on resume)
        self._index += 1
        # Don't delete the player inside its own event dispatch
        pyglet.clock.schedule_once(self._next, 0)

    def _next(self, dt: float) -> None:
        if not self._playing:
            return
        self._stop_current()
        if self._playing and self.source is not None:
            self._start_current()
        else:
            self._playing = False
