# Copyright 2023-2026, by Julien Cegarra & Benoît Valéry. All rights reserved.
# Institut National Universitaire Champollion (Albi, France).
# License : CeCILL, version 2.1 (see the LICENSE file)

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any

from core import validation
from core.audio import SequencePlayer, load_sound
from core.constants import HEADLESS_MODE, REPLAY_MODE
from core.constants import PATHS as P
from core.error import get_errors
from core.platform import IS_WEB
from core.widgets import SimpleHTML
from plugins.abstractplugin import BlockingPlugin


class Instructions(BlockingPlugin):
    def __init__(self) -> None:
        super().__init__()

        self.folder: Path = P["INSTRUCTIONS"]
        # Its file is read in its folder: checked there (not in the folder of the other blocking plugin)
        self.validation_dict["filename"] = (validation.is_available_text_file, self.folder)
        self.validation_dict["audiofilename"] = (validation.is_available_audio_file, self.folder)
        new_par: dict[str, Any] = dict(
            filename=None,
            audiofilename=None,
            pointsize=0,
            maxdurationsec=0,
            response=dict(text=_("Press SPACE to continue"), key="SPACE"),
            allowkeypress=True,
        )
        self.parameters.update(new_par)
        self._audio_player: SequencePlayer | None = None
        self._pending_audio: str | None = None
        self._audio_filename: str | None = None
        self._audio_started = False

    def on_scenario_loaded(self, scenario: Any) -> None:
        if IS_WEB and not HEADLESS_MODE:
            for event in scenario.get_plugin_events(self.alias):
                if len(event.command) == 2 and event.command[0] == "audiofilename" and event.command[1]:
                    # Begin decoding the recordings used by this scenario before the slides open.
                    with suppress(Exception):
                        load_sound(self.folder / event.command[1])

    def create_widgets(self) -> None:
        super().create_widgets()
        self._pending_audio = None if HEADLESS_MODE else self.parameters.get("audiofilename")

    def update(self, dt: float) -> None:
        # The scheduler pauses the concurrent tasks after the first slide update.
        if self._audio_player is not None and self._audio_player.source is None:
            self._finish_audio()
        had_visible_slide = self.current_slide is not None
        super().update(dt)
        if had_visible_slide and self.alive and not self.paused and self._pending_audio is not None:
            filename, self._pending_audio = self._pending_audio, None
            try:
                sound = load_sound(self.folder / filename)
                self._audio_filename = filename
                self._audio_player = SequencePlayer([sound], on_start=self._record_audio_start)
                if REPLAY_MODE:
                    self._audio_player.volume = 0.0  # The replay scheduler applies mute and speed each update.
                self._audio_player.play()
            except Exception as error:
                self._delete_audio()
                get_errors().add_error(_("Could not play instruction audio %s: %s") % (filename, error))

    def _record_audio_start(self) -> None:
        if not self._audio_started:
            self._audio_started = True
            self.log_performance("audio_started", self._audio_filename)

    def _finish_audio(self) -> None:
        if self._audio_player is not None:
            if not self._audio_started:
                # Browser: stopped while it was decoding, or its decoding timed out (played silent at most)
                self.log_performance("audio_not_played", self._audio_filename)
            elif self._audio_player.source is not None:
                self.log_performance("audio_interrupted", self._audio_filename)
            else:
                self.log_performance("audio_ended", self._audio_filename)
            self._delete_audio()

    def pause(self) -> None:
        super().pause()
        if self._audio_player is not None:
            self._audio_player.pause()

    def resume(self) -> None:
        super().resume()
        if self._audio_player is not None and self._audio_player.source is not None:
            self._audio_player.play()

    def stop(self) -> None:
        self._pending_audio = None
        self._finish_audio()
        super().stop()

    def _delete_audio(self) -> None:
        player, self._audio_player = self._audio_player, None
        self._audio_started = False
        self._audio_filename = None
        if player is not None:
            try:
                player.delete()
            except Exception as error:
                with suppress(Exception):
                    player.pause()
                get_errors().add_error(_("Could not stop instruction audio: %s") % error)

    def make_slide_graphs(self) -> None:
        super().make_slide_graphs()
        self.add_widget(
            "instructions",
            SimpleHTML,
            container=self.container,
            text=self.current_slide,
            wrap_width=0.8,
            draw_order=self.m_draw + 1,
        )
