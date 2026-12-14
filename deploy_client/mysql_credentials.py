"""Private MySQL option-file values shared by client setup and backup."""
import csv
import os
import re
import subprocess


def _restrict_defaults_file(path):
    if os.name != "nt":
        os.chmod(path, 0o600)
        return
    identity = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        capture_output=True, text=True, check=True,
    )
    sid = next(csv.reader(identity.stdout.splitlines()))[1].strip()
    if not re.fullmatch(r"S-\d+(?:-\d+)+", sid):
        raise RuntimeError("无法确认临时凭据文件的所有者")
    subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:F", "*S-1-5-18:F"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    )


def _option_value(value):
    if "\0" in value:
        raise ValueError("数据库凭据不能包含空字符")
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
               .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))
    return f'"{escaped}"'
