"""Chinese and English UI messages for the Circle Empires 2 Mod Manager.

Keys are original Chinese UI templates. Values supplied to tr() are formatted
after translation, so Mod names, author names and other user metadata are preserved.
"""
from __future__ import annotations

import ctypes
import locale
import re

from i18n_backend import MESSAGES as BACKEND_MESSAGES
from i18n_settings import MESSAGES as SETTINGS_MESSAGES

MESSAGES = {
    "配置档所属游戏不一致": "The profile belongs to another game.",
    "引导器与游戏架构不匹配": "Loader architecture does not match the game.",
    "未找到 Steam 中已安装的当前游戏": "The selected game was not found in Steam.",
    "Rivals 仅使用原生联机": "Rivals uses native multiplayer.",
    "前置元数据尚未核实。": "Dependency metadata is unverified.",
    "服务返回了另一款游戏的 Mod": "The service returned a Mod belonging to another game.",
    "环形帝国2 Mod 管理器": "Circle Empires 2 Mod Manager",
    "关于": "About",
    "选择配置档，或直接启动原版游戏。": "Choose a profile or launch the vanilla game.",
    "当前配置将以 Steam 原版启动": "This profile will launch the vanilla game through Steam",
    "新建配置档": "New profile",
    "配置档名称": "Profile name",
    "添加 Mod": "Add Mods",
    "已从当前配置档移出。可通过「添加」重新选用。": "Removed from this profile. Use Add to select it again.",
    "启停设置已保存，下一次及后续启动均使用此设置。": "Saved. These settings apply to future launches.",
    "可点击底部「反馈问题」查看并提交脱敏诊断。": "Use Report an issue below to review and submit sanitized diagnostics.",
    "游戏已退出，可通过「反馈问题」提交最近一次诊断。": "The game has exited. Use Report an issue to submit the latest diagnostics.",
    "反馈问题": "Report an issue",
    "问题描述（可选，最多 2,000 字符）": "Description (optional, up to 2,000 characters)",
    "图片附件": "Images",
    "Ctrl+V 粘贴截图，或点击 + 选择图片。截图请先遮盖私人信息。": "Paste a screenshot with Ctrl+V or click + to select images. Hide private information first.",
    "正在下载并校验程序更新…": "Downloading and verifying the application update…",
    "Mod 开发与投稿标准": "Mod development and publishing guide",
    "正在校验 ZIP…": "Validating ZIP…",
    "Mod 商店": "Mod shop",
    "新建": "New",
    "导入整包": "Import profile",
    "导出整包": "Export profile",
    "回滚引导": "Restore bootstrap",
    "当前安装版本": "installed build",
    "管理器允许继续启动。": "You can still launch the game.",
    "清理候选预设，自动排序单位建造栏": "Delete custom candidates and sort the build menu",
    "在单位列表编辑器中，右键可删除符合条件的自定义候选预设。「自动排序」只重排当前角色建造栏中的激活预设。": "In the unit list editor, right-click to delete eligible custom candidates. Auto-sort rearranges only the current leader's active build menu.",
    "打洞和中继联机，房内核对双方 Mod": "P2P and relay multiplayer with Mod checks",
    "在多人房间列表选择打洞或中继，队友通过橙色房间加入。开局前会核对双方的 Mod 版本和规则配置。启用后会自动提交脱敏的联机故障诊断，包括游戏及 Mod 版本、连接方式、故障阶段和诊断事件。": "Choose P2P or relay in the multiplayer lobby. Players join through orange room entries. Mod versions and rule settings are compared before starting. Enabling this Mod also enables automatic sanitized diagnostics, including game and Mod versions, connection mode, failure stage and diagnostic events.",
    "自建普通联机房间最多 8 人": "Up to 8 players in hosted multiplayer rooms",
    "适用于局域网以及联机服务的打洞和中继房间，含房主最多 8 人。房主和客机均需启用本 Mod，地图也须容纳相应人数。": "Supports LAN, P2P and relay rooms, with up to 8 players including the host. All players must enable this Mod and the map must support the player count.",
    "尚未加载": "Not loaded yet",
    "未运行": "Not running",
    "配置档名称为空或重复": "The profile name is empty or already in use.",
    "导入配置": "Import profile",
    "只导入你信任的配置包。导入后请检查启用项。": "Import profiles from sources you trust. Review the enabled Mods after importing.",
    "配置整包已导出": "Profile exported.",
    "添加后可在配置档中启用。": "Enable the Mods in the profile after adding them.",
    "管理器引导已回滚": "Manager bootstrap restored.",
    "未找到该游戏目录的可管理引导记录": "No managed bootstrap record was found for this game directory.",
    "请先退出正在运行的游戏": "Exit the running game first.",
    "暂时无法确认游戏进程，请稍后重试。": "Could not check whether the game is running. Try again shortly.",
    "正在等待 Steam 启动游戏，请勿重复启动。": "Waiting for Steam to launch the game. Please wait.",
    "正在收尾上一次游戏，请稍后重试。": "Finishing the previous game session. Try again shortly.",
    "仍在等待 Steam 启动游戏。可关闭管理器结束等待。": "Still waiting for Steam. You can close the manager to stop waiting.",
    "等待 Steam 启动超时，未检测到游戏进程。可以重试。": "Steam launch timed out. No game process was detected. You can retry.",
    "游戏正在运行。": "The game is running.",
    "游戏正在运行，但未收到运行回执。": "The game is running, but the runtime status has not been received.",
    "游戏异常退出，可通过「反馈问题」提交最近一次诊断。": "The game exited unexpectedly. Use Feedback to submit the latest diagnostics.",
    "结束启动等待": "Stop waiting for the game",
    "Steam 可能稍后打开游戏。仍要结束等待并关闭管理器吗？": "Steam may still open the game. Stop waiting and close the manager?",
    "关闭管理器会停止本次联机服务。": "Closing the manager stops its multiplayer service for this session.",
    "游戏已启动，请先退出游戏再结束等待。": "The game has started. Exit the game before stopping the wait.",
    "已结束等待 Steam 启动。": "Stopped waiting for Steam to launch the game.",
    "正在等待 Steam 启动游戏，程序更新已延后。": "Waiting for Steam to launch the game. The application update has been deferred.",
    "正在启动 Steam 原版…": "Launching the vanilla game through Steam…",
    "正在启动游戏并等待插件回执…": "Launching the game and waiting for plugin status…",
    "正在启动游戏并等待运行回执…": "Launching the game and waiting for runtime status…",
    "已有诊断正在上传": "Diagnostics are already being uploaded.",
    "诊断服务器尚未配置": "The diagnostics server is not configured.",
    "当前构建未接入手动反馈格式": "This build does not support manual feedback.",
    "正在提交反馈…": "Submitting feedback…",
    "提交反馈": "Submit",
    "正在检查应用更新…": "Checking for application updates…",
    "应用更新": "Application update",
    "商店清单格式无效": "Invalid shop catalog.",
    "请先退出游戏和房间，再安装程序更新": "Exit the game and leave the room before installing the update.",
    "商店服务地址尚未配置。": "The Mod shop server is not configured.",
    "正在上传，完成后自动上架…": "Uploading. The Mod will be listed when complete…",
    "正在查询商店…": "Loading the Mod shop…",
    "上传 Mod": "Upload Mod",
    "上一页": "Previous",
    "下一页": "Next",
    "添加到当前配置": "Add to profile",
    "下载并安装": "Download and install",
    "联机服务正在运行。请先退出游戏，再关闭管理器。": "Multiplayer services are running. Exit the game before closing the manager.",
    "配置档": "Profile",
    "当前配置档的 Mod": "Mods in this profile",
    "按住左侧手柄拖动排序 · 启停自动保存": "Drag the left handle to reorder · Toggles save automatically",
    "其他版本": "Other build",
    "已加载": "Loaded",
    "加载失败": "Load failed",
    "名称": "Name",
    "作者": "Author",
    "版本": "Version",
    "请先选择至少一个 Mod。": "Select at least one Mod.",
    "同一个 Mod 请只选一个版本。": "Select only one version of each Mod.",
    "未收到游戏启动或插件加载回执": "No game startup or plugin status was received.",
    "附件合计不得超过 6 MiB。": "Images must total no more than 6 MiB.",
    "选择反馈图片": "Select feedback images",
    "已粘贴截图。": "Screenshot pasted.",
    "已有诊断正在上传。": "Diagnostics are already being uploaded.",
    "请将问题描述缩短至 2,000 字符。": "Shorten the description to 2,000 characters.",
    "描述中的可识别信息已隐藏，请核对后再次提交。": "Identifying information has been hidden. Review the description and submit again.",
    "更新服务器尚未配置": "The update server is not configured.",
    "\n\n现在下载并安装？": "\n\nDownload and install now?",
    "Mod 更新": "Mod update",
    "已取消更新。": "Update canceled.",
    "游戏正在运行，程序更新已延后": "The game is running. The application update has been deferred.",
    "更新失败：": "Update failed: ",
    "上传失败：": "Upload failed: ",
    "已取消上传。": "Upload canceled.",
    "安装状态": "Installation",
    "使用教程": "User guide",
    "添加": "Add",
    "启动游戏": "Launch game",
    "启动原版": "Launch vanilla",
    "未加载": "Not loaded",
    "等待回执": "Waiting for status",
    "作者未提供功能简介。": "The author has not provided a description.",
    "配置整包": "Profile bundle",
    "这个版本已在当前配置档。": "This version is already in the profile.",
    "没有待添加的 Mod，可导入 ZIP 或从商店下载。": "No more Mods to add. Import a ZIP or download from the shop.",
    "添加所选": "Add selected",
    "导入 Mod": "Import Mod",
    "显示本地其他版本": "Show other installed versions",
    "选择 Steam 安装目录": "Select the Steam installation directory",
    "需要可用的 Steam 安装目录": "A valid Steam installation directory is required.",
    "部分 Mod 加载失败": "Some Mods failed to load.",
    "Mod 实际加载回执已收到": "Plugin status received.",
    "游戏运行回执已收到": "Game runtime status received.",
    "反馈超过服务允许的大小。": "The feedback exceeds the server's size limit.",
    "移除": "Remove",
    "反馈报告编号 ": "Feedback report ID ",
    "检查应用更新失败：": "Application update check failed: ",
    "检查更新失败：": "Update check failed: ",
    "另存为 Markdown": "Save as Markdown",
    "Mod 包": "Mod package",
    "服务回执与上传包不一致": "The server response does not match the uploaded package.",
    "未找到匹配的 Mod。": "No matching Mods found.",
    "安装社区 Mod": "Install community Mod",
    "搜索": "Search",
    "开发标准": "Developer guide",
    "本机商店管理": "Local shop administration",
    "从商店或本地 ZIP 重新安装该版本。": "Reinstall this version from the shop or a local ZIP.",
    "已自动提交诊断 ": "Diagnostics submitted automatically: ",
    "PNG、JPEG 图片": "PNG and JPEG images",
    "部分图片未添加：": "Some images were not added: ",
    "未添加图片：": "No images added: ",
    "无法粘贴图片：": "Could not paste the image: ",
    "当前管理器已是最新版": "The manager is up to date.",
    "当前渠道尚未发布应用更新": "No application update is available on this channel.",
    "商店暂不可用：": "The shop is currently unavailable: ",
    "已安装": "Installed",
    "安装失败：": "Installation failed: ",
    "未安装": "Not installed",
    "收起": "Collapse",
    "详情": "Details",
    "当前配置档还没有 Mod": "This profile has no Mods yet.",
    "检查更新": "Check updates",
    "检查应用更新": "Check app updates",
    "环形帝国2 Mod 开发与投稿标准.md": "Circle Empires 2 Mod Development Guide.md",
    "移出": "Remove",
    "已启用": "Enabled",
    "已停用": "Disabled",
    "环形帝国2 Mod 管理器 v{value0}\n开发者 {value1}": "Circle Empires 2 Mod Manager v{value0}\nDeveloper {value1}",
    "\n作者 {value0}  ·  目标游戏 {value1}  ·  Mod ID {value2}": "\nAuthor {value0}  ·  Target game {value1}  ·  Mod ID {value2}",
    "当前配置将启用 {value0} 个 Mod": "This profile will enable {value0} Mods",
    "{value0}  ·  开发者 {value1}  ·  环二QQ群交流：952233958": "{value0}  ·  Developer {value1}  ·  CE2 QQ group: 952233958",
    "正在检查 {value0} 的更新…": "Checking for updates to {value0}…",
    "{value0}  v{value1}\n作者 {value2}  ·  游戏 {value3}\nSHA-256 {value4}\n\n格式校验通过后，ZIP 将在商店公开。确定上传？": "{value0}  v{value1}\nAuthor {value2}  ·  Game {value3}\nSHA-256 {value4}\n\nOnce validated, the ZIP will be publicly listed in the shop. Upload?",
    "管理器 {value0}   ·   游戏 {value1}": "Manager {value0}   ·   Game {value1}",
    "管理器 {value0}   ·   游戏 ": "Manager {value0}   ·   Game ",
    "当前使用 v{value0}，可用新版为 v{value1}。": "Using v{value0}; v{value1} is available.",
    "此 Mod 声明支持游戏 {value0}，与本机的游戏构建（{value1}）不同。": "This Mod targets game {value0}, which differs from your installed build ({value1}).",
    "此 Mod 与本机都显示版本 {value0}。目标游戏文件的校验值与本机不同。": "Both builds show version {value0}. The Mod's target checksum differs from your game files.",
    "已向「{value0}」添加或切换 {value1} 个 Mod。": "Added or switched {value1} Mods in \"{value0}\".",
    "已导入 {value0} v{value1}。": "Imported {value0} v{value1}.",
    "应用 {value0} → {value1}": "App {value0} → {value1}",
    "正在下载并校验 {value0}…": "Downloading and verifying {value0}…",
    "{value0} 已加入「{value1}」。": "Added {value0} to \"{value1}\".",
    "v{value0} · 作者 {value1} · {value2}": "v{value0} · Author {value1} · {value2}",
    "选择要添加到「{value0}」的 Mod，可多选。": "Select Mods to add to \"{value0}\". Multiple selection is supported.",
    "一并发送：配置 {value0} 项，启用 {value1} 项，加载 {value2} 项，脱敏日志 {value3} 条。": "Included: {value0} selected, {value1} enabled, {value2} loaded Mods, and {value3} sanitized log entries.",
    "图片 {value0} · {value1:.0f} KB": "Image {value0} · {value1:.0f} KB",
    "最多添加 {value0} 张图片。": "You can attach up to {value0} images.",
    "已添加 {value0} 张图片。": "Added {value0} images.",
    "商店尚无 {value0} 的版本。": "No version of {value0} is listed in the shop.",
    "{value0} 已是最新版本。": "{value0} is up to date.",
    "{value0}\n{value1} → {value2}\n\n下载并应用到当前配置档？": "{value0}\n{value1} → {value2}\n\nDownload and apply to this profile?",
    "{value0} {value1} 已下载。": "Downloaded {value0} {value1}.",
    "{value0} v{value1} 已上架。": "Published {value0} v{value1}.",
    "共 {value0} 个 Mod": "{value0} Mods",
    "{value0}\n作者 {value1}\n\n确认安装此作者提供的插件？": "{value0}\nAuthor {value1}\n\nInstall this author's plugin?",
    "{value0} 已安装，可添加到配置档。": "{value0} is installed and can be added to a profile.",
    "v{value0} · 本地包缺失": "v{value0} · Local package missing",
    "已下载 {value0}。应用到配置档失败：{value1}": "Downloaded {value0}. Could not apply to the profile: {value1}"
}

MESSAGES.update(BACKEND_MESSAGES)
MESSAGES.update(SETTINGS_MESSAGES)


def default_language():
    """Use the Windows UI language, falling back to the process locale."""
    try:
        language_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        return "zh" if language_id & 0x3FF == 0x04 else "en"
    except (AttributeError, OSError):
        language = locale.getlocale()[0] or ""
        return "zh" if language.lower().startswith("zh") else "en"


_language = default_language()


def get_language():
    return _language


def set_language(language):
    """Select Chinese or English for subsequent UI rendering."""
    global _language
    if not isinstance(language, str):
        raise ValueError("Language must be zh or en")
    normalized = language.lower().replace("_", "-").split("-", 1)[0]
    if normalized not in ("zh", "en"):
        raise ValueError("Language must be zh or en")
    _language = normalized
    return normalized


def tr(text, **params):
    """Translate a known UI template and preserve unknown text unchanged."""
    translated = MESSAGES.get(text, text) if _language == "en" else text
    return translated.format(**params) if params else translated


OFFICIAL_DISPLAY = {
    "cn.ziqi.ce2.experience": (
        "ZiQi's Experience Fixes",
        "Delete inactive custom presets, sort the active roster, and fix shortcuts and garrisons.",
    ),
    "cn.ziqi.ce2.online": (
        "ZiQi's Online Services",
        "Direct WebRTC and relay rooms with Mod compatibility checks.",
    ),
    "cn.ziqi.ce2.framework": (
        "ZiQi's Mod Framework",
        "Shared APIs and runtime services for compatible Mods.",
    ),
    "cn.ziqi.ce2.capacity": (
        "ZiQi's Multiplayer Capacity Extension",
        "Up to 8 players in hosted multiplayer rooms, including the host.",
    ),
    "ziqi_star.ce2.basiccontrols": (
        "ZiQi's Basic Controls",
        "RTS controls, control groups, worker policies and single-player patrol.",
    ),
}


RENAMED_OFFICIAL = {
    "cn.ziqi.ce2.framework": ((0, 1, 5), "Mod 基础框架", "Mod Framework"),
    "cn.ziqi.ce2.online": ((0, 1, 38), "联机服务 Mod", "Online Services"),
}


def display_mod(meta):
    """Return display metadata without changing the package's identity fields."""
    displayed = dict(meta)
    if meta.get("game_id", "ce2") != "ce2":
        return displayed
    ident = meta.get("id")
    entry = OFFICIAL_DISPLAY.get(ident) if _language == "en" else None
    renamed = RENAMED_OFFICIAL.get(ident)
    number = meta.get("version")
    if renamed and isinstance(number, str) and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", number):
        threshold, chinese, english = renamed
        if tuple(map(int, number.split("."))) >= threshold:
            entry = (english, entry[1]) if _language == "en" else (chinese, None)
    if entry is None:
        return displayed
    title, description = entry
    if "label" in displayed:
        displayed["label"] = title
    elif "name" in displayed:
        # Catalog names are display titles; local package names are dependency IDs.
        displayed["name"] = title
    if "title" in displayed:
        displayed["title"] = title
    if description is not None:
        displayed["description"] = description
    return displayed
