"""Per-user profiles. My Machines decides who receives a finished report."""

from __future__ import annotations

import getpass
import json
import os
import re
import sys
from pathlib import Path

from .settings import project_root

ENV_USERS = "PYLINAC_IMAGEQA_USERS_DIR"


def users_dir() -> Path:
    """Where per-user profiles are stored.

    UsersFolder in settings.json is the shared location. When it is blank, the
    process environment can point at a folder. A packaged program then uses
    ``_users`` beside the exe. A source checkout uses the project ``_users`` folder.
    """
    from .settings import load_settings

    folder = str(load_settings().get("UsersFolder") or "").strip()
    if folder:
        return Path(folder)
    override = str(os.environ.get(ENV_USERS) or "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        path = Path(sys.executable).resolve().parent / "_users"
        path.mkdir(parents=True, exist_ok=True)
        return path
    return project_root() / "_users"


def _file_id(user_id: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(user_id or "").strip())
    return text or "user"


def looks_like_email(text: str) -> bool:
    value = str(text or "").strip()
    if "@" not in value or any(ch.isspace() for ch in value):
        return False
    local, _, domain = value.partition("@")
    return bool(local) and "." in domain


def normalize_my_machines(value) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return []
    names: list[str] = []
    seen: set[str] = set()
    for item in value:
        name = str(item or "").strip()
        key = name.casefold()
        if not name or key in seen:
            continue
        seen.add(key)
        names.append(name)
    return names


def current_user_id() -> str:
    return getpass.getuser().strip() or "user"


def os_user_email() -> str:
    """Email carried by the Windows sign-in, when the account principal name is an address."""
    upn = _windows_user_principal_name()
    return upn if looks_like_email(upn) else ""


def suggested_email(saved: str, os_email: str = "") -> str:
    """Keep an address the user already entered. Otherwise use the OS user email."""
    text = str(saved or "").strip()
    if text:
        return text
    candidate = str(os_email or "").strip()
    return candidate if looks_like_email(candidate) else ""


def _windows_user_principal_name() -> str:
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return ""
    try:
        get_user_name_ex = ctypes.windll.secur32.GetUserNameExW
    except Exception:
        return ""
    name_user_principal = 8
    size = wintypes.ULONG(256)
    buffer = ctypes.create_unicode_buffer(256)
    if get_user_name_ex(name_user_principal, buffer, ctypes.byref(size)):
        return buffer.value.strip()
    needed = int(size.value or 0) + 2
    if needed < 2 or needed > 4096:
        return ""
    buffer = ctypes.create_unicode_buffer(needed)
    size = wintypes.ULONG(needed)
    if get_user_name_ex(name_user_principal, buffer, ctypes.byref(size)):
        return buffer.value.strip()
    return ""


def profile_path(user_id: str, root: Path | None = None) -> Path:
    return (root or users_dir()) / f"{_file_id(user_id)}.json"


def load_user_profile(user_id: str, root: Path | None = None) -> dict | None:
    path = profile_path(user_id, root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def current_user_profile(root: Path | None = None) -> dict:
    user_id = current_user_id()
    existing = load_user_profile(user_id, root) or {}
    return {
        "id": user_id,
        "display_name": str(existing.get("display_name") or user_id).strip() or user_id,
        "email": str(existing.get("email") or "").strip(),
        "my_machines": normalize_my_machines(existing.get("my_machines")),
    }


def save_user_profile(profile: dict, root: Path | None = None) -> dict:
    user_id = str(profile.get("id") or "").strip() or current_user_id()
    saved = {
        "id": user_id,
        "display_name": str(profile.get("display_name") or user_id).strip() or user_id,
        "email": str(profile.get("email") or "").strip(),
        "my_machines": normalize_my_machines(profile.get("my_machines")),
    }
    path = profile_path(user_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
    return saved


def list_user_profiles(root: Path | None = None) -> list[dict]:
    folder = root or users_dir()
    if not folder.is_dir():
        return []
    profiles: list[dict] = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and str(data.get("id") or "").strip():
            data["my_machines"] = normalize_my_machines(data.get("my_machines"))
            data["email"] = str(data.get("email") or "").strip()
            profiles.append(data)
    return profiles


def _machine_tokens(machine: dict) -> set[str]:
    tokens = set()
    for key in ("id", "name"):
        text = str(machine.get(key) or "").strip()
        if text:
            tokens.add(text.casefold())
    return tokens


def profile_has_machine(profile: dict, machine: dict) -> bool:
    mine = {item.casefold() for item in normalize_my_machines(profile.get("my_machines"))}
    return bool(mine & _machine_tokens(machine))


def machines_for_profile(settings: dict, profile: dict) -> list[dict]:
    """Machines from settings that this user listed under My Machines."""
    chosen: list[dict] = []
    for machine in settings.get("Machines") or []:
        if isinstance(machine, dict) and profile_has_machine(profile, machine):
            chosen.append(machine)
    return chosen


def machine_for_case(settings: dict, device: str) -> dict | None:
    key = str(device or "").strip().casefold()
    if not key:
        return None
    for machine in settings.get("Machines") or []:
        if not isinstance(machine, dict):
            continue
        if key in _machine_tokens(machine):
            return machine
    return None


def report_recipients(settings: dict, device: str, root: Path | None = None) -> list[str]:
    """Email addresses of users who listed this machine under My Machines."""
    machine = machine_for_case(settings, device)
    if machine is None:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for profile in list_user_profiles(root):
        if not profile_has_machine(profile, machine):
            continue
        email = str(profile.get("email") or "").strip()
        if not looks_like_email(email):
            continue
        key = email.casefold()
        if key in seen:
            continue
        seen.add(key)
        found.append(email)
    return found
