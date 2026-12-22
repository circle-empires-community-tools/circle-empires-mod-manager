"""Read-only selection, storage and API namespace rules for supported games."""
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

from game_definition import GAMES
from package_format import game_id as validate_game_id, unique_json


API_PREFIX = "/ce2/v1/"


def select_game(global_root: Path, argv: Sequence[str]) -> str:
    """Prefer an explicit game flag over the saved choice. Missing history means CE2."""
    choices = []
    for index, arg in enumerate(argv):
        if arg == "--game-id":
            if index + 1 == len(argv):
                raise ValueError("缺少 --game-id 参数")
            choices.append(argv[index + 1])
        elif arg.startswith("--game-id="):
            choices.append(arg.split("=", 1)[1])
    if len(choices) > 1:
        raise ValueError("重复的 --game-id 参数")
    if choices:
        return validate_game_id(choices[0])

    try:
        choice = unique_json((Path(global_root) / "game-selection.json").read_bytes())
        return validate_game_id(choice.get("game_id")) if isinstance(choice, dict) else "ce2"
    except (OSError, ValueError, TypeError):
        return "ce2"


def game_root(global_root: Path, game_id: str) -> Path:
    """Keep the historical CE2 location. Additional games use dedicated roots."""
    ident = validate_game_id(game_id)
    root = Path(global_root)
    return root if ident == "ce2" else root / "games" / ident


def _path_parts(route: str) -> list[str]:
    if (not isinstance(route, str) or not route.startswith(API_PREFIX)
            or "#" in route or any(ord(char) <= 32 or ord(char) == 127 for char in route)):
        raise ValueError("服务接口无效")
    path = urlsplit(route).path
    # Every current route identifier uses a literal path segment. Encoded data
    # belongs in the query, which is preserved unchanged.
    if "%" in path or "\\" in path:
        raise ValueError("服务接口路径无效")
    parts = path[len(API_PREFIX):].split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("服务接口路径无效")
    return parts


def _route_kind(parts: Sequence[str]) -> str:
    if parts[0] in {"shop", "mods", "feedback", "diagnostics", "rooms"}:
        return parts[0]
    if parts[:2] == ["accounts", "config"]:
        if len(parts) != 2:
            raise ValueError("配置接口路径无效")
        return "config"
    if parts[0] in {"accounts", "app"}:
        return "global"
    return "legacy"


def route_for_game(game_id: str, route: str) -> str:
    """Scope per-game API calls while retaining legacy CE2 and global endpoints."""
    ident = validate_game_id(game_id)
    parts = _path_parts(route)
    explicit = parts[0] == "games"
    if explicit:
        if len(parts) < 3 or validate_game_id(parts[1]) != ident:
            raise ValueError("服务接口与当前游戏不一致")
        parts = parts[2:]
    kind = _route_kind(parts)
    if kind == "rooms" and ident != "ce2":
        raise ValueError("Rivals 使用游戏原生联机，暂不支持自建房服务")
    if explicit:
        if kind in {"global", "legacy"}:
            raise ValueError("该接口不属于游戏命名空间")
        return route
    if ident == "ce2" or kind == "global":
        return route
    if kind == "legacy":
        raise ValueError("该服务接口尚不支持当前游戏")
    return API_PREFIX + "games/" + ident + "/" + route[len(API_PREFIX):]


def _other_game(game_id: str) -> str:
    ident = validate_game_id(game_id)
    return next(other for other in GAMES if other != ident)


def other_library_path(global_root: Path, game_id: str) -> Path:
    """Find the other game's current library or its default without modifying it."""
    other = game_root(global_root, _other_game(game_id))
    try:
        profiles = unique_json((other / "profiles.json").read_bytes())
        configured = profiles.get("package_directory") if isinstance(profiles, dict) else None
        if isinstance(configured, str) and configured.strip():
            return Path(configured).expanduser()
    except (OSError, ValueError, TypeError, RuntimeError):
        pass
    return other / "packages"


def check_library_path(target: Path, global_root: Path, game_id: str) -> Path:
    """Reject a library that overlaps the other game's present or default library."""
    try:
        resolved = Path(target).expanduser().resolve()
        other_paths = (
            other_library_path(global_root, game_id).resolve(),
            (game_root(global_root, _other_game(game_id)) / "packages").resolve(),
        )
    except (OSError, RuntimeError, TypeError) as exc:
        raise ValueError("无法核实 Mod 库目录") from exc
    for other in other_paths:
        if resolved.is_relative_to(other) or other.is_relative_to(resolved):
            raise ValueError(f"Mod 库不可与另一款游戏的目录重合或互相包含：{other}")
    return resolved
