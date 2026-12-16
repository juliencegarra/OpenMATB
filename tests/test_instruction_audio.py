from unittest.mock import MagicMock, patch

import pytest

from core.scenario import Scenario
from core.scheduler import Scheduler
from plugins import instructions
from plugins.abstractplugin import AbstractPlugin


def test_scenario_accepts_instruction_audio_filename(tmp_path, monkeypatch, mock_logger, mock_errors):
    monkeypatch.setitem(instructions.P, "INSTRUCTIONS", tmp_path)
    (tmp_path / "prompt.txt").write_text("Listen to the instructions", encoding="utf-8")
    (tmp_path / "audio prompt.wav").touch()

    scenario = Scenario(
        contents=[
            "0:00:00;instructions;filename;prompt.txt",
            "0:00:00;instructions;audiofilename; audio prompt.wav ",
            "0:00:00;instructions;start",
            "0:00:01;instructions;audiofilename;none",
        ]
    )

    mock_errors.add_error.assert_not_called()
    assert scenario.events[1].command == ["audiofilename", "audio prompt.wav"]
    assert scenario.events[3].command == ["audiofilename", None]


@pytest.mark.parametrize("mode", ("audio", "early_exit", "no_audio", "cleanup_error", "eos"))
def test_instruction_audio_follows_the_blocking_plugin_lifecycle(
    tmp_path, monkeypatch, mock_logger, mock_window, mock_errors, mode
):
    monkeypatch.setitem(instructions.P, "INSTRUCTIONS", tmp_path)
    monkeypatch.setattr(instructions, "load_sound", MagicMock(return_value="wave"))
    player = MagicMock()
    player.source = "wave"
    sequence = MagicMock(return_value=player)
    monkeypatch.setattr(instructions, "SequencePlayer", sequence)
    player.play.side_effect = lambda: sequence.call_args.kwargs["on_start"]()
    slides = "First slide\n" if mode == "early_exit" else "First slide\n<newpage>\nSecond slide"
    (tmp_path / "first.txt").write_text(slides, encoding="utf-8")
    plugin = instructions.Instructions()
    plugin.parameters["filename"] = "first.txt"
    if mode != "no_audio":
        plugin.parameters["audiofilename"] = "first.wav"
    other = MagicMock(alive=True, blocking=False, paused=False)
    scheduler = object.__new__(Scheduler)
    scheduler.plugins = {"instructions": plugin, "other": other}
    scheduler.pause_scenario_time = False
    scheduler.paused_plugins = []

    with (
        patch.object(AbstractPlugin, "create_widgets"),
        patch.object(AbstractPlugin, "update"),
        patch.object(plugin, "make_slide_graphs"),
    ):
        plugin.start()
        plugin.update(0)
        sequence.assert_not_called()
        assert plugin.current_slide == "First slide\n"

        scheduler.execute_events()
        assert scheduler.is_scenario_time_paused()
        other.pause.assert_called_once()

        if mode == "early_exit":
            assert plugin.do_on_key("SPACE", "release") == "SPACE"
        plugin.update(0)

        if mode in ("audio", "cleanup_error", "eos"):
            instructions.load_sound.assert_called_once_with(tmp_path / "first.wav")
            assert sequence.call_args.args == (["wave"],)
            player.play.assert_called_once()

            plugin.pause()
            player.pause.assert_called_once()
            plugin.resume()
            assert player.play.call_count == 2
            if mode == "eos":
                player.source = None
                plugin.update(0)

            assert plugin.do_on_key("SPACE", "release") == "SPACE"
            plugin.update(0)
            assert plugin.current_slide == "Second slide"
            sequence.assert_called_once()
            if mode == "cleanup_error":
                player.delete.side_effect = RuntimeError("audio driver unavailable")
            plugin.stop()
            player.delete.assert_called_once()
            if mode == "cleanup_error":
                mock_errors.add_error.assert_called_once()
                assert "audio driver unavailable" in mock_errors.add_error.call_args.args[0]
        else:
            instructions.load_sound.assert_not_called()
            sequence.assert_not_called()
            if mode == "early_exit":
                assert not plugin.alive
            else:
                plugin.stop()
        phase = "ended" if mode == "eos" else "interrupted"
        expected = (
            [("instructions", "audio_started", "first.wav"), ("instructions", f"audio_{phase}", "first.wav")]
            if mode in ("audio", "cleanup_error", "eos")
            else []
        )
        actual = [
            entry.args for entry in mock_logger.log_performance.call_args_list if entry.args[1].startswith("audio_")
        ]
        assert actual == expected
        scheduler.execute_events()
        assert not scheduler.is_scenario_time_paused()
        other.resume.assert_called_once()


@pytest.mark.parametrize("headless", (True, False))
def test_instruction_audio_remains_available_in_replay(tmp_path, monkeypatch, mock_logger, headless):
    monkeypatch.setitem(instructions.P, "INSTRUCTIONS", tmp_path)
    monkeypatch.setattr(instructions, "REPLAY_MODE", True)
    monkeypatch.setattr(instructions, "HEADLESS_MODE", headless)
    sequence = MagicMock()
    monkeypatch.setattr(instructions, "SequencePlayer", sequence)
    (tmp_path / "prompt.txt").write_text("Text", encoding="utf-8")
    plugin = instructions.Instructions()
    plugin.parameters.update(filename="prompt.txt", audiofilename="audio.wav")
    plugin.alive = True
    plugin.paused = False

    with patch.object(AbstractPlugin, "create_widgets"), patch.object(instructions, "load_sound") as load:
        plugin.create_widgets()
        plugin.current_slide = "Text"
        with patch.object(instructions.BlockingPlugin, "update"):
            plugin.update(0)

    if headless:
        load.assert_not_called()
    else:
        load.assert_called_once_with(tmp_path / "audio.wav")
        assert sequence.return_value.volume == 0
        sequence.return_value.play.assert_called_once()


@pytest.mark.parametrize("ended", (False, True))
def test_instruction_audio_never_started_is_logged_as_not_played(tmp_path, monkeypatch, mock_logger, ended):
    # Browser: the recording was still decoding when the instructions closed, or its decoding timed out
    monkeypatch.setitem(instructions.P, "INSTRUCTIONS", tmp_path)
    monkeypatch.setattr(instructions, "HEADLESS_MODE", False)
    monkeypatch.setattr(instructions, "REPLAY_MODE", False)
    player = MagicMock(source="wave")  # Its play() never calls on_start
    monkeypatch.setattr(instructions, "SequencePlayer", MagicMock(return_value=player))
    (tmp_path / "prompt.txt").write_text("Text", encoding="utf-8")
    plugin = instructions.Instructions()
    plugin.parameters.update(filename="prompt.txt", audiofilename="audio.wav")
    plugin.alive = True
    plugin.paused = False

    with patch.object(AbstractPlugin, "create_widgets"), patch.object(instructions, "load_sound"):
        plugin.create_widgets()
        plugin.current_slide = "Text"
        with patch.object(instructions.BlockingPlugin, "update"):
            plugin.update(0)
            player.play.assert_called_once()
            if ended:
                player.source = None
                plugin.update(0)
            else:
                plugin._finish_audio()

    actual = [entry.args for entry in mock_logger.log_performance.call_args_list if entry.args[1].startswith("audio_")]
    assert actual == [("instructions", "audio_not_played", "audio.wav")]
    player.delete.assert_called_once()
