"""The commands typed in the interface: the same ones as the CLI, read by its own parser."""
from __future__ import annotations

import argparse
import contextlib
import io
from typing import Any

from client.cli import _build_parser

#: group, name, arguments, what it does. These run through the code of ``client.cli``.
CLI = [
    ("files", "ls", "[folder]", "List a folder"),
    ("files", "put", "<your file> <name here> [--overwrite]", "Upload a file from your computer"),
    ("files", "get", "<name here> <your file>", "Download a file to your computer"),
    ("files", "mv", "<name> <new name>", "Move or rename"),
    ("files", "rm", "<name>", "Delete a file"),
    ("files", "stat", "<name>", "Show the details of a file or folder"),
    ("files", "touch", "<name>", "Create an empty file"),
    ("folders", "cd", "[folder]", "Change the current folder"),
    ("folders", "pwd", "", "Show the current folder"),
    ("folders", "mkdir", "<folder> [-p]", "Create a folder"),
    ("folders", "rmdir", "<folder> [-r]", "Delete a folder, with -r also what is inside"),
    ("people", "share", "<name> user:<who> <r|rw|none>", "Let someone read or change a file"),
    ("people", "acl", "<name> [user:<who> <r|rw|none>]", "See or change who can open it"),
    ("people", "group", "<group> [--create | --add <who> | --remove <who>]", "See or change a group"),
    ("people", "apikey", "<create|list|revoke> [name or id]", "Keys to use DFSha from a program"),
    ("locks", "lock", "<name> [--mode shared|exclusive] [--ttl seconds]", "Reserve a file for a while"),
    ("locks", "unlock", "<name or lock id>", "Release your lock"),
]
#: Only in the demo cluster, whose processes belong to this program.
DEMO = [
    ("failures", "stop", "<machine>", "Turn a machine off with no warning, for example: stop dn2"),
    ("failures", "start", "<machine>", "Turn it on again"),
    ("people", "as", "<ana|leo>", "Act as another person"),
    ("screen", "tour", "", "Learn how it works in about a minute"),
]
SCREEN = [
    ("screen", "map", "", "See the cluster"),
    ("screen", "home", "", "Go back to the first screen"),
    ("screen", "help", "", "How to use this, and every command"),
    ("screen", "theme", "", "Switch between black and white"),
    ("screen", "quit", "", "Leave"),
]
GROUPS = ("files", "folders", "people", "locks", "failures", "screen")


def available(demo: bool) -> list[tuple[str, str, str, str]]:
    every = [*CLI, *(DEMO if demo else []), *SCREEN]
    return sorted(every, key=lambda command: GROUPS.index(command[0]))


def split(line: str) -> list[str]:
    """Splits a command, keeping Windows paths and quoted names whole."""
    words, current, quoted, started = [], "", False, False
    for char in line.strip().removeprefix("/"):
        if char == '"':
            quoted, started = not quoted, True
        elif char == " " and not quoted:
            if started:
                words.append(current)
            current, started = "", False
        else:
            current, started = current + char, True
    if started:
        words.append(current)
    return words


def parse(words: list[str]) -> argparse.Namespace | None:
    """What the CLI understands from these words, or None if it does not."""
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            return _build_parser().parse_args(words)
    except SystemExit:
        return None


def readable(result: Any) -> list[str]:
    """An answer of the API as lines a person can read."""
    if isinstance(result, dict):
        if not result:
            return ["Done"]
        pad = max(len(str(key)) for key in result) + 2
        lines = []
        for key, value in result.items():
            title = str(key).replace("_", " ").ljust(pad)
            if isinstance(value, dict | list) and value:
                lines += [title.rstrip(), *("  " + line for line in readable(value))]
            else:
                lines.append(title + ("none" if value in (None, {}, []) else str(value)))
        return lines
    if isinstance(result, list | tuple):
        lines = []
        for item in result:
            if isinstance(item, dict):
                lines.append("   ".join(f"{str(k).replace('_', ' ')} {v}" for k, v in item.items() if v is not None))
            else:
                lines.append(str(item))
        return lines or ["Nothing here yet"]
    return [str(result) if result is not None else "Done"]
