"""Tests for core.audio.SequencePlayer (desktop gapless mode and browser sequential mode)."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import core.audio as audio
import core.pyglet_compat as pyglet_compat


class TestDesktopMode:
    def test_uses_a_single_player_with_source_group(self):
        media = sys.modules["pyglet.media"]
        with patch.object(pyglet_compat, "AudioPlayer") as player_cls, patch.object(media, "SourceGroup") as group_cls:
            sp = audio.SequencePlayer(["s1", "s2"], sequential=False)
            sp.play()
        group_cls.return_value.add.assert_any_call("s1")
        group_cls.return_value.add.assert_any_call("s2")
        player_cls.return_value.queue.assert_called_once_with(group_cls.return_value)
        player_cls.return_value.play.assert_called_once()

    def test_uses_a_gapless_player_without_source_group(self, monkeypatch):
        """pyglet 3 development branch: SourceGroup was replaced by GaplessAudioPlayer."""
        media = SimpleNamespace(GaplessAudioPlayer=MagicMock())  # No SourceGroup
        monkeypatch.setitem(sys.modules, "pyglet.media", media)
        monkeypatch.setattr(pyglet_compat.pyglet, "media", media, raising=False)
        sp = audio.SequencePlayer(["s1", "s2"], sequential=False)
        sp.play()
        sp.volume = 0.0
        player = media.GaplessAudioPlayer.return_value
        player.queue.assert_called_once_with(["s1", "s2"])
        player.play.assert_called_once()
        assert player.volume == 0.0
        assert sp.source is player.source


class TestSequentialMode:
    def _make(self, sources):
        players = []

        def new_player():
            p = MagicMock()
            players.append(p)
            return p

        patcher = patch.object(audio, "AudioPlayer", side_effect=new_player)
        patcher.start()
        sp = audio.SequencePlayer(sources, sequential=True)
        return sp, players, patcher

    def test_plays_sources_one_after_the_other(self):
        sp, players, patcher = self._make(["s1", "s2"])
        try:
            sp.play()
            assert players[-1].queue.call_args[0][0] == "s1"
            sp._on_player_eos()  # end of s1
            sp._next(0)
            assert players[-1].queue.call_args[0][0] == "s2"
            assert sp.source == "s2"
            sp._on_player_eos()  # end of s2
            sp._next(0)
            assert sp.source is None
            assert len(players) == 2
        finally:
            patcher.stop()

    def test_pause_then_play_restarts_current_sound(self):
        sp, players, patcher = self._make(["s1", "s2"])
        try:
            sp.play()
            sp._on_player_eos()
            sp._next(0)
            sp.pause()
            players[-1].delete.assert_called_once()
            sp.play()
            assert players[-1].queue.call_args[0][0] == "s2"
        finally:
            patcher.stop()

    def test_sound_ended_just_before_a_pause_is_not_played_again(self):
        """Paused in the frame its sound ended (before _next): the same sound was played again on resume."""
        sp, players, patcher = self._make(["s1", "s2"])
        try:
            sp.play()
            sp._on_player_eos()  # end of s1, _next scheduled for the next frame
            sp.pause()
            sp._next(0)
            sp.play()
            assert players[-1].queue.call_args[0][0] == "s2"
        finally:
            patcher.stop()

    def test_next_after_pause_is_ignored(self):
        sp, _players, patcher = self._make(["s1", "s2"])
        try:
            sp.play()
            sp.pause()
            sp._next(0)
            assert sp.source == "s1"
        finally:
            patcher.stop()

    def test_volume_applies_to_current_player(self):
        sp, players, patcher = self._make(["s1"])
        try:
            sp.play()
            sp.volume = 0.0
            assert players[-1].volume == 0.0
        finally:
            patcher.stop()

    def test_empty_sequence_does_nothing(self):
        sp, players, patcher = self._make([])
        try:
            sp.play()
            assert sp.source is None
            assert players == []
        finally:
            patcher.stop()


class TestLoadSound:
    def test_sounds_are_cached(self):
        audio._cache.clear()
        with patch.object(audio, "load_audio", side_effect=lambda *a, **k: object()) as load:
            first = audio.load_sound("x.wav")
            second = audio.load_sound("x.wav")
        assert first is second
        load.assert_called_once()


class TestWaitForDecoding:
    """Browser sounds are decoded asynchronously: a sound played before its decoding was silently skipped."""

    def _make(self, sources):
        players = []

        def new_player():
            p = MagicMock()
            players.append(p)
            return p

        patchers = [patch.object(audio, "AudioPlayer", side_effect=new_player), patch.object(audio, "pyglet")]
        clock = patchers[1].start().clock
        patchers[0].start()
        return audio.SequencePlayer(sources, sequential=True), players, clock, patchers

    def test_starts_only_once_decoded(self):
        source = SimpleNamespace(audio_buffer=None)
        sp, players, clock, patchers = self._make([source])
        on_start = MagicMock()
        sp = audio.SequencePlayer([source], sequential=True, on_start=on_start)
        try:
            sp.play()
            on_start.assert_not_called()
            assert players == []
            clock.schedule_once.assert_called_once_with(sp._start_when_decoded, audio.DECODING_POLL_INTERVAL)
            source.audio_buffer = object()  # Decoded
            sp._start_when_decoded(0.01)
            assert players[-1].queue.call_args[0][0] is source
            players[-1].play.assert_called_once()
            on_start.assert_called_once()
        finally:
            [p.stop() for p in patchers]

    def test_gives_up_waiting_after_the_timeout(self):
        sp, players, _, patchers = self._make([SimpleNamespace(audio_buffer=None)])
        try:
            sp.play()
            sp._start_when_decoded(audio.DECODING_TIMEOUT)
            assert len(players) == 1
        finally:
            [p.stop() for p in patchers]

    def test_pause_while_waiting_cancels_the_start(self):
        sp, players, clock, patchers = self._make([SimpleNamespace(audio_buffer=None)])
        try:
            sp.play()
            sp.pause()
            clock.unschedule.assert_called_with(sp._start_when_decoded)
            sp._start_when_decoded(0.01)
            assert players == []
        finally:
            [p.stop() for p in patchers]
