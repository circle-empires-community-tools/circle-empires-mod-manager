"""Read-only game registration and Steam installation lookup for both titles."""
from dataclasses import dataclass
from pathlib import Path
import re
import struct


@dataclass(frozen=True)
class GameDefinition:
    game_id: str
    steam_app_id: str
    executable: str
    runtime_assembly: str
    native_machine: int
    loader_resource: str
    loader_requirement: str
    native_build_file: str | None = None

    @property
    def managed_directory(self):
        return Path(self.runtime_assembly).parent

    def valid_install(self, path):
        path = Path(path)
        try:
            return ((path / self.runtime_assembly).is_file() and
                    pe_machine(path / self.executable) == self.native_machine)
        except (OSError, ValueError):
            return False


CE2 = GameDefinition("ce2", "3093020", "Circle Empires 2.exe",
                     "Circle Empires 2_Data/Managed/Project.Runtime.dll", 0x8664,
                     "loader", "BepInEx-x64-5.4.23.5", "Circle Empires 2_Data/StreamingAssets/buildnumber.txt")
RIVALS = GameDefinition("rivals", "1100260", "Circle Empires Rivals.exe",
                       "Circle Empires Rivals_Data/Managed/Assembly-CSharp.dll", 0x14C,
                       "loader-rivals", "BepInEx-x86-5.4.23.3")
GAMES = {definition.game_id: definition for definition in (CE2, RIVALS)}


def pe_machine(path):
    with Path(path).open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ValueError("Invalid Windows executable")
        offset = struct.unpack_from("<I", header, 60)[0]
        if offset < 64:
            raise ValueError("Invalid PE offset")
        stream.seek(offset)
        signature = stream.read(6)
        if len(signature) != 6 or not signature.startswith(b"PE\0\0"):
            raise ValueError("Invalid PE signature")
        return struct.unpack_from("<H", signature, 4)[0]


def steam_libraries(steam_root):
    root = Path(steam_root)
    candidates = [root]
    library_file = root / "steamapps/libraryfolders.vdf"
    if library_file.is_file():
        candidates.extend(Path(value.replace("\\\\", "\\")) for value in re.findall(
            r'"path"\s*"([^"]+)"', library_file.read_text("utf-8-sig")))
    return tuple(dict.fromkeys(candidates))


def locate_install(steam_root, definition, *, override=None):
    """Use the requested game's own Steam manifest and executable architecture."""
    if override is not None:
        path = Path(override)
        return path.resolve() if definition.valid_install(path) else None
    for library in steam_libraries(steam_root):
        manifest = library / "steamapps" / f"appmanifest_{definition.steam_app_id}.acf"
        if not manifest.is_file():
            continue
        match = re.search(r'"installdir"\s*"([^"\\/]+)"', manifest.read_text("utf-8-sig"))
        if match and match.group(1) not in (".", ".."):
            path = library / "steamapps/common" / match.group(1)
            if definition.valid_install(path):
                return path.resolve()
    return None
