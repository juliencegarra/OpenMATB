# Copyright 2023-2026, by Julien Cegarra & Benoît Valéry. All rights reserved.
# Institut National Universitaire Champollion (Albi, France).
# License : CeCILL, version 2.1 (see the LICENSE file)

from __future__ import annotations

from pathlib import Path
from typing import Any

import plugins
from core import validation
from core.constants import DEPRECATED, REPLAY_MODE, SYSTEM_COMMANDS, SYSTEM_PSEUDO_PLUGIN
from core.constants import PATHS as P
from core.error import get_errors
from core.event import Event
from core.logger import get_logger
from core.platform import IS_WEB
from core.utils import get_conf_value, has_conf_value

# Browser: the destinations of web_session_output that limit the size of a session file, as (MB accepted, MB written
# per hour of session once compressed): DataPipe accepts 32 MB per request (gzip + base64: about 19 MB per hour),
# JATOS 30 MB per result file by default (gzip: about 14 MB per hour). See web/session_output.js
SESSION_SIZE_LIMITS: dict[str, tuple[float, float]] = {"datapipe": (32, 19), "jatos": (30, 14)}


def _agent_names() -> list[str]:
    from agents import AGENT_REGISTRY  # Late import, as in the scheduler (the agents import core)

    return list(AGENT_REGISTRY)


class Scenario:
    """
    This object converts scenario to Events, loads the corresponding plugins,
    and checks that some criteria are met (e.g., acceptable values)
    """

    def __init__(self, contents: list[str] | None = None, scenario_path: Path | None = None) -> None:
        self.events: list[Event] = list()
        self.plugins: dict[str, Any] = dict()

        if contents is None:
            if scenario_path is not None:
                sp: Path = scenario_path
            else:
                sp = P["SCENARIOS"].joinpath(get_conf_value("Openmatb", "scenario_path"))

            if sp.is_file():  # A folder (e.g. scenario_path without its file name) raised IsADirectoryError
                # utf-8-sig: also reads files saved "UTF-8 with BOM" (e.g. by Windows Notepad)
                with open(sp, "r", encoding="utf-8-sig") as f:
                    contents = f.readlines()
                get_logger().log_manual_entry(sp, key="scenario_path")
            else:
                get_errors().add_error(_("%s was not found") % str(sp), fatal=True)
                return

        # Convert the scenario content into a list of events #
        # (Squeeze empty and commented [#] lines, even indented)
        for line_n, line_str in enumerate(contents, start=1):  # Line numbers of the file, for the error messages
            if len(line_str.strip()) == 0 or line_str.lstrip().startswith("#"):
                continue
            try:
                self.events.append(Event.parse_from_string(line_n, line_str))
            except ValueError:  # e.g. a line without ';' separators or with a wrong time
                get_errors().add_error(
                    _("Scenario error: line %s is not formatted as H:MM:SS;plugin;command (%s)")
                    % (line_n, line_str.strip()),
                    fatal=True,
                )

        # Drop the deprecated events (e.g. the former pumpstatus plugin), with a warning, before the plugin names
        # are checked: they are no longer plugins
        self.events = self.events_retrocompatibility()

        # Next load the scheduled plugins into the class, so we can check potential errors
        # But first, check that only available plugins are mentioned
        for event in self.events:
            if event.plugin == SYSTEM_PSEUDO_PLUGIN:
                continue
            if not hasattr(plugins, event.plugin.capitalize()):
                get_errors().add_error(
                    _("Scenario error: %s is not a valid plugin name (l. %s)") % (event.plugin, event.line), fatal=True
                )

        if get_errors().some_fatals:
            return

        self.plugins = {name: getattr(plugins, name.capitalize())() for name in self.get_plugins_name_list()}

        event_errors: list[str] = self.check_events()  # Check that events are properly expressed

        with open(P["SCENARIO_ERRORS"], "w", encoding="utf-8") as errorf:
            if len(event_errors) > 0:
                for this_error in event_errors:
                    print(this_error, file=errorf)
            else:
                print(_("No error"), file=errorf)

        if len(event_errors) > 0:
            get_errors().add_error(
                _("There were some errors in the scenario. See the %s file.") % P["SCENARIO_ERRORS"].name, fatal=True
            )
        elif IS_WEB and not REPLAY_MODE:
            self.check_session_size()

    def check_session_size(self) -> None:
        """Browser: a warning (the session can go on) if the session file of the scenario may exceed the limit of a
        destination (web_session_output): it would not be received. Its size from the duration of the scenario (a
        session writes about 70 MB of CSV per hour), 10 % of margin"""
        if not self.events or not has_conf_value("Openmatb", "web_session_output"):
            return
        hours: float = max(e.time_sec for e in self.events) / 3600
        destinations: str = str(get_conf_value("Openmatb", "web_session_output")).lower()
        for destination in (d.strip() for d in destinations.split(",")):
            if destination not in SESSION_SIZE_LIMITS:
                continue
            limit_mb, mb_per_hour = SESSION_SIZE_LIMITS[destination]
            if hours * mb_per_hour > 0.9 * limit_mb:
                max_minutes: int = int(0.9 * limit_mb / mb_per_hour * 60)
                get_errors().add_error(
                    _(
                        "This scenario lasts %s min: its session file may exceed what %s accepts (about %s min of "
                        "session). Split it into several scenarios, or choose another destination (web_session_output)."
                    )
                    % (round(hours * 60), destination, max_minutes),
                    fatal=False,
                )

    def reload_plugins(self) -> None:
        for name, plugin in self.plugins.items():
            for _w, widget in plugin.widgets.items():
                widget.empty_batch()

            plugin.widgets = dict()

            del plugin

            if hasattr(plugins, name):
                delattr(plugins, name)

            # Instantiate plugins
            self.plugins[name] = getattr(plugins, name.capitalize())()

    def events_retrocompatibility(self) -> list[Event]:
        new_list: list[Event] = list()
        for _n, e in enumerate(self.events):
            # If plugin or command is DEPRECATED, ignore the event
            if e.is_deprecated():
                get_errors().add_error(_("Line %s: '%s' is deprecated and will be ignored") % (e.line, e), fatal=False)

            # For parameters
            # SYSMON now manages failures with two separated variables
            elif (
                len(e) == 2
                and "scales" in e.command[0]
                and "failure" in e.command[0]
                and e.command[1] in ["up", "down"]
            ):
                sysmon_dict: dict[str, str] = dict(up="1", down="-1")
                command_1: list[str] = [e.command[0], "True"]
                command_2: list[str] = [e.command[0].replace("failure", "side"), sysmon_dict[e.command[1]]]
                new_list.append(Event(e.line, e.time_sec, e.plugin, command_1))
                new_list.append(Event(e.line, e.time_sec, e.plugin, command_2))

            # If no retrocompatibility to apply, just append the event
            else:
                new_list.append(e)
        return new_list

    def get_parameters_value(self, plugin: str, command: list[str]) -> tuple[Any, bool]:
        current_level: Any = self.plugins[plugin].parameters
        parameter_address: list[str] = command[0].split("-")

        for entry in parameter_address:  # Is this parameter existing ?
            if not isinstance(current_level, dict) or entry not in current_level:  # Entry not found
                return None, False
            current_level = current_level[entry]

        # The address must end on a value, not on a group of parameters (e.g. pump-1 instead of pump-1-state)
        if isinstance(current_level, dict):
            return None, False
        return current_level, True

    def get_plugin_methods(self, plugin: str) -> list[str]:
        return [f for f in dir(self.plugins[plugin]) if callable(getattr(self.plugins[plugin], f))]

    def get_plugin_events(self, plugin_name: str) -> list[Event]:
        return [e for e in self.events if e.plugin == plugin_name]

    def check_events(self) -> list[str]:
        errors: list[str] = list()

        # Rule 1 - all the mentioned plugins should have a start and a stop commands
        # Only non-blocking plugins must have a stop command
        for plug_name in self.get_plugins_name_list():
            if not any(["start" in e.command for e in self.get_plugin_events(plug_name)]):
                errors.append(_("The (%s) plugin does not have a start command.") % plug_name)

            # A blocking plugin that does not stop at its end (the LSL plugin) stays alive: the session never ended
            plugin_ends_itself: bool = getattr(self.plugins[plug_name], "stop_on_end", True)
            if self.plugins[plug_name].blocking is False or not plugin_ends_itself:
                if not REPLAY_MODE:
                    if not any(["stop" in e.command for e in self.get_plugin_events(plug_name)]):
                        errors.append(_("The (%s) plugin does not have a stop command.") % plug_name)
                else:
                    pass  # Not a problem during a replay (because a scenario can have been exited
                    # manually before the end, it's not mandatory to have it)

        # Rule 1 bis - Blocking plugins should have their input file
        # defined before they start
        for plug_name in self.get_plugins_name_list():
            plugin = self.plugins[plug_name]
            if plugin.blocking is True and getattr(plugin, "needs_input_file", True):
                # In the order of the session (the scheduler sorts the events by time), not of the file
                plug_events = sorted(self.get_plugin_events(plug_name), key=lambda e: (e.time_sec, e.line))
                for i, e in enumerate(plug_events):
                    if "start" in e.command:
                        preceding = plug_events[:i]
                        if not any("filename" in pe.command for pe in preceding):
                            errors.append(
                                _("The (%s) plugin has a start command without a preceding filename command.")
                                % plug_name
                            )

        for e in self.events:
            # System pseudo-plugin: validate command and skip plugin checks
            if e.plugin == SYSTEM_PSEUDO_PLUGIN:
                if len(e) == 0 or e.command[0] not in SYSTEM_COMMANDS:
                    errors.append(_("Error on line %s. Invalid system command: %s") % (e.line, e.get_command_str()))
                elif e.command[0] == "agent" and len(e.command) != 2:
                    errors.append(_("Error on line %s. Agent command requires a name argument") % e.line)
                elif e.command[0] == "agent" and e.command[1] not in _agent_names():
                    # create_agent raised it during the session
                    errors.append(_("Error on line %s. Unknown agent: %s") % (e.line, e.command[1]))
                elif e.command[0] == "mousecontrol" and (
                    len(e.command) != 2 or validation.is_boolean(str(e.command[1]))[1] is not None
                ):
                    errors.append(_("Error on line %s. mousecontrol command requires True/False argument") % e.line)
                elif e.command[0] not in ("agent", "mousecontrol") and len(e.command) != 1:
                    errors.append(_("Error on line %s. Invalid system command: %s") % (e.line, e.get_command_str()))
                continue

            # Rule 2 - all events should trigger a command to a plugin
            if len(e) == 0:
                errors.append(_("Error on line %s. This event does not trigger any command.") % e.line)

            # Rule 2 bis - maximum length of a command is 2 (parameter;value)
            elif len(e) > 2:
                errors.append(_("Error on line %s. Maximum length of an event is 2 (parameter;value).") % e.line)

            # Rule 3 - when present, a command should match either a plugin method or
            # a parameter, the value of the latter being acceptable
            elif len(e) == 1:  # Method expected
                if e.command[0] not in self.get_plugin_methods(e.plugin):
                    errors.append(
                        _("Error on line %s. Method (%s) is not available for the plugin (%s)")
                        % (e.line, e.command[0], e.plugin)
                    )

            elif len(e) == 2:  # Parameter expected
                _current_value, exists = self.get_parameters_value(e.plugin, e.command)

                # If the current parameter exists in the plugin
                if exists:
                    method_args: list[Any] | None = None

                    # Check that the parameter has a verification method
                    # either globally or in the plugins itself
                    # Else trigger a warning (should not happen)
                    validation_dict: dict[str, Any] = self.get_validation_dict(e.plugin)

                    if e.command[0] in validation_dict:
                        eval_method: Any = validation_dict[e.command[0]]
                    else:
                        eval_method = None
                        errors.append(
                            _("Warning on line %s. Parameter (%s) has no verification method") % (e.line, e.command[0])
                        )

                    if eval_method is not None:
                        if isinstance(eval_method, tuple):
                            # Method-args will receive extra arguments
                            eval_method, *method_args = eval_method

                        # Remove potential blank spaces in the command argument
                        # (except is the eval_method is waiting for a string, like title, or a file name, which
                        # may contain spaces: only those around it are removed)
                        if eval_method.__name__ in ("is_available_text_file", "is_available_audio_file"):
                            e.command[1] = e.command[1].strip()
                        elif eval_method.__name__ != "is_string":
                            e.command[1] = e.command[1].replace(" ", "")

                        # ...extra arguments are unpacked here if present
                        method_args = (e.command[1], *method_args) if method_args is not None else (e.command[1],)
                        eval_value, error = eval_method(*method_args)

                        if error is not None:
                            preamble: str = _("Error on line %s. %s ") % (e.line, e.command[0])
                            error_msg: str = preamble + error
                            errors.append(error_msg)
                        else:
                            # If no error, replace the event value by its evaluated version
                            e.command[1] = eval_value
                else:
                    errors.append(
                        _("Error on line %s. The %s plugin does not have a %s parameter")
                        % (e.line, e.plugin, e.command[-2])
                    )
        return errors

    def get_validation_dict(self, pluginname: str) -> dict[str, Any]:
        validation_dict: dict[str, Any] = base_validation_dict.copy()

        plugin_validation_dict: dict[str, Any] | None = getattr(self.plugins[pluginname], "validation_dict", None)

        if plugin_validation_dict is not None:
            validation_dict.update(plugin_validation_dict)

        return validation_dict

    def get_plugins_name_list(self) -> set[str]:
        return set([e.plugin for e in self.events if e.plugin not in DEPRECATED and e.plugin != SYSTEM_PSEUDO_PLUGIN])


# This dictionary associates to each parameter name a checking method
base_validation_dict: dict[str, Any] = {
    "title": validation.is_string,
    "taskplacement": validation.is_task_location,
    "taskupdatetime": validation.is_positive_integer,
}
