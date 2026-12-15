# Copyright 2023-2026, by Julien Cegarra & Benoît Valéry. All rights reserved.
# Institut National Universitaire Champollion (Albi, France).
# License : CeCILL, version 2.1 (see the LICENSE file)

# Validation methods
# The following methods, associated with the valid_type dictionary, allows to check that
# each scenario parameter value is accepted.

import ast
import math
import re
from pathlib import Path
from typing import Any, Optional

from pyglet.window import key as winkey

from core.constants import COLORS as C
from core.constants import PATHS as P
from core.joystick import joykey

# Type alias for validation return values: (parsed_value, error_message)
ValidationResult = tuple[Any, Optional[str]]


def is_string(x: str) -> ValidationResult:
    # Should always be True as we are reading parameters from a text file
    # If a simple string is accepted, hence any input should be correct
    if isinstance(x, str):
        return x, None
    else:
        return None, _("should be a string (not %s).") % x


def is_natural_integer(x: str) -> ValidationResult:
    msg: str = _("should be a natural (0 included) integer (not %s).") % x
    try:
        val = int(float(x))
    except (ValueError, TypeError, OverflowError):  # OverflowError: inf, 1e400 (a typo crashed the loading)
        return None, msg
    else:
        if val >= 0:
            return val, None
        else:
            return None, msg


def is_positive_integer(x: str) -> ValidationResult:
    val, _err = is_natural_integer(x)
    if val is not None and val > 0:
        return val, None
    else:
        return None, _("should be a positive (0 excluded) integer (not %s).") % x


def is_trigger_value(x: str) -> ValidationResult:
    # A value of the 8 data lines of a parallel port (0 is the down value)
    val, _err = is_positive_integer(x)
    if val is not None and val <= 255:
        return val, None
    else:
        return None, _("should be an integer from 1 to 255 (not %s).") % x


def is_boolean(x: str) -> ValidationResult:
    if x.capitalize() in ["True", "False"]:
        return x.capitalize() == "True", None
    elif x in ["1", "0"]:
        return bool(int(x)), None
    else:
        return None, _("should be a boolean (not %s).") % x


def is_color(x: str) -> ValidationResult:  # Can be an hexadecimal value, a constant name, or an RGBa value
    m: Optional[re.Match[str]] = re.search(r"^#(?:[0-9a-fA-F]{3}){1,2}$", x)
    if m is not None:
        x = x.lstrip("#")
        if len(x) == 3:  # Short form: #0f0 is #00ff00
            x = "".join(c * 2 for c in x)
        rgba: tuple[int, ...] = tuple(list(int(x[i : i + 2], 16) for i in (0, 2, 4)) + [255])
        return rgba, None
    elif x.upper() in C:  # In any case (the documentation wrote them in lowercase)
        return C[x.upper()], None
    else:
        try:
            x = ast.literal_eval(x)
        except (ValueError, TypeError, SyntaxError):
            return None, _("must be a color name (%s), (R,G,B,a) or hexadecimal (e.g., #00ff00) values (not %s)") % (
                ", ".join(C),
                x,
            )
        else:
            # Integers only: a string item raised a TypeError on the comparison, and True or 1.5 were accepted
            if (
                isinstance(x, (tuple, list))
                and len(x) == 4
                and all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 255 for v in x)
            ):
                return tuple(x), None
            else:
                x = str(x)
                return None, _("should be (R,G,B,a) values each comprised between 0 and 255 (not %s)") % x


def is_positive_float(x: str) -> ValidationResult:
    # An integer (e.g. 118) or an exponent is a float too, but not nan or inf
    msg: str = _("should be a positive float (not %s)") % x
    try:
        value: float = float(x)
    except ValueError:
        return None, msg
    if math.isfinite(value) and value > 0:
        return value, None
    return None, msg


def is_in_list(x: str, li: list[str]) -> ValidationResult:
    # Turn x into a list
    x = [str(el) for el in x.split(",")] if "," in x else [x]

    # Check that all elements of x is in the target (li) list
    result: bool = bool(all([el in li for el in x]))

    # Retrieve erroneous elements
    errors: list[str] = [el for el in x if el not in li] if not result else list()

    if result:  # If all elements of x are in target (li) list
        # Try to get an evaluated version of the (x) input
        try:
            x = [ast.literal_eval(el) for el in x]
        except (ValueError, SyntaxError):
            if len(x) == 1:
                x = x[0]
            return x, None
        else:
            if len(x) == 1:
                x = x[0]
            return x, None
    else:
        return None, _("should be comprised in %s (not %s)") % (li, ", ".join(errors))


def is_a_regex(x: str) -> ValidationResult:
    try:
        re.compile(x)
    except re.error:
        return None, _("should be a valid regex expression (not %s)") % (x)
    else:
        return x, None


def is_keyboard_key(x: str) -> ValidationResult:
    keys_list: list[str] = list(winkey._key_names.values())
    if x in keys_list:
        return x, None
    else:
        return None, _("should be an acceptable keyboard key value (not %s). See documentation.") % x


def is_sublist_of(x: str, li: list[str]) -> ValidationResult:
    """Like is_in_list, but a single value is also a list (e.g. a list of radios reduced to one)"""
    value, error = is_in_list(x, li)
    if error is None and not isinstance(value, list):
        value = [value]
    return value, error


def is_joystick_key(x: str) -> ValidationResult:
    if joykey is not None:  # Means that the joystick is plugged
        if x in joykey:
            return x, None
        else:
            return None, _("should be an acceptable joystick key value (not %s). See documentation.") % x
    # No joystick plugged (or replay): a joystick key is accepted from its name only
    if re.fullmatch(r"JOY_(BTN_\d+|HAT_(LEFT|UP|RIGHT|DOWN))", x):
        return x, None
    return None, _("should be an acceptable joystick key value (not %s). See documentation.") % x


def is_key(x: str) -> ValidationResult:
    _kk, kmsg = is_keyboard_key(x)
    if kmsg is None:
        return is_keyboard_key(x)

    _jk, jmsg = is_joystick_key(x)
    if jmsg is None:
        return is_joystick_key(x)

    return None, _("should be an acceptable (keyboard or joystick) key value (not %s). See documentation.") % x


def is_task_location(x: str) -> ValidationResult:
    location_list: list[str] = ["fullscreen", "topmid", "topright", "topleft", "bottomleft", "bottommid", "bottomright"]
    return is_in_list(x, location_list)


# In callsign, only letters and digits are allowed
allowed_char_list: list[str] = list("abcdefghijklmnopqrstuvwxyz0123456789")


def is_callsign(x: str) -> ValidationResult:
    if all([el.lower() in allowed_char_list for el in x]):
        return x, None
    else:
        # Get unallowed char
        errors: list[str] = [el for el in x if el.lower() not in allowed_char_list]
        return None, _("should be composed of letters [a-z] or digits [0-9] (not %s in %s)") % ("".join(errors), x)


def is_callsign_or_list_of(x: str) -> ValidationResult:
    # Turn x into a list
    x = [str(el) for el in x.split(",")] if "," in x else [x]

    # Check that all elements are valid callsigns
    result: bool = all([is_callsign(el)[0] is not None for el in x])

    if result:
        return x, None
    else:
        # Retrieve unallowed callsigns
        err_cs: str = ",".join([cs for cs in x if is_callsign(cs)[0] is None])
        return None, _("should be composed of valid callsigns (not %s)") % err_cs


def is_in_unit_interval(x: str) -> ValidationResult:
    msg: str = _("should be a float between 0 and 1 (included) (not %s)") % x
    try:
        x = float(x)
    except (ValueError, TypeError):
        return None, msg
    else:
        if 0 <= x <= 1:
            return x, None
        else:
            return None, msg


def is_available_text_file(x: str, folder: Any = None) -> ValidationResult:
    # The filename of a blocking plugin is to be found in its folder (given by the plugin: it reads the file there),
    # else either in the instructions or the questionnaire folder. A file (not a folder, e.g. an empty value)
    folders: list[Any] = [Path(folder)] if folder is not None else [P["QUESTIONNAIRES"], P["INSTRUCTIONS"]]
    if len(str(x).strip()) > 0 and any(p.joinpath(x).is_file() for p in folders):
        return x, None
    else:
        return None, _("should be available either in the Instruction or Questionnaire folder (not %s)") % x


def is_available_audio_file(x: str, folder: Path) -> ValidationResult:
    if x.casefold() == "none":
        return None, None
    path = folder / x
    if path.suffix.lower() == ".wav" and path.is_file():
        return x, None
    return None, _("should be an available WAV file in the Instruction folder (not %s)") % x
