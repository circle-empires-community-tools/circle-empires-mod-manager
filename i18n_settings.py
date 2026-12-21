"""Settings and support translations."""
MESSAGES = {'设置': 'Settings', '界面语言': 'Interface language', '自动上传诊断（默认开启）': 'Automatic diagnostic uploads (on by default)', '设置已保存。': 'Settings saved.', '保存设置': 'Save settings', '取消': 'Cancel', '备用支持邮箱：colsuaustyn099@gmail.com': 'Support email: colsuaustyn099@gmail.com', '管理器 {value0}   ·   游戏 {value1}': 'Manager {value0}   ·   Game {value1}', '在多人房间列表选择打洞或中继，队友通过橙色房间加入。开局前会核对双方的 Mod 版本和规则配置。自动诊断可在设置中独立关闭。': 'Choose direct or relay hosting in the multiplayer browser. Teammates join the orange rooms. Mod versions and rule configurations are compared before starting. Automatic diagnostics can be turned off in Settings.', '诊断用于排查加载和联机故障，由 ZiQi_Star 的社区支持服务接收。自动上传仅在启用联机服务的启动中发送版本、随机会话标识和白名单故障事件。关闭后停止排队和重试，不影响联机；已经发出的请求可能完成。手动反馈仍可发送你确认的问题描述、Mod 状态、脱敏日志片段和所附图片。脱敏不能保证完全匿名，提交前请检查描述及图片。': "Diagnostics help ZiQi_Star's community support investigate loading and connection problems. During launches with Online Services enabled, automatic reports contain versions, a random session ID and allowlisted failure events. Turning this off stops queued reports and retries and leaves multiplayer available. Requests already sent may finish. Manual feedback can still send the description, Mod state, redacted log excerpts and images you choose. Redaction does not guarantee anonymity. Review your description and images before submitting."}

MESSAGES["第三方许可证"] = "Third-party licenses"
MESSAGES.update({
    "查看本机错误详情": "View local error details",
    "本机错误详情": "Local error details",
    "本机错误详情不可用。": "Local error details are unavailable.",
    "这些完整错误仅保存在本机，不会随反馈上传。": "These complete error details stay on this PC and are not uploaded with feedback.",
})

MESSAGES["默认"] = "Default"

MESSAGES.update({'本地包身份与所选版本不一致': 'The local package identity does not match the selected version.', '选定的 {value0} v{value1} 本地未安装，将跳过。': 'Selected {value0} v{value1} is not installed locally and will be skipped.', '{value0} v{value1} 要求 {value2}，本地未安装，将跳过该前置。': '{value0} v{value1} requires {value2}, which is not installed. This dependency will be skipped.', '{value0} v{value1} 要求 {value2} v{value3}，联机服务未启用。': '{value0} v{value1} requires {value2} v{value3}, but Online Services is disabled.', '{value0} v{value1} 要求 {value2} v{value3}，该前置已停用。': '{value0} v{value1} requires {value2} v{value3}, but that dependency is disabled.', '{value0} v{value1} 要求 {value2} v{value3}，选定版本本地缺失。': '{value0} v{value1} requires {value2} v{value3}, but the selected version is missing locally.', '{value0} v{value1} 要求 {value2} v{value3}，当前选用 v{value4}。': '{value0} v{value1} requires {value2} v{value3}; selected v{value4}.', '{value0} v{value1} 与 {value2} v{value3} 存在循环依赖，将继续加载可用部分。': '{value0} v{value1} and {value2} v{value3} have a dependency cycle. Available packages will still be loaded.', '{value0} 已更新至 {value1}。': '{value0} has been updated to {value1}.'})

MESSAGES["选定的 {value0} v{value1} 本地不可用，将跳过；启动时仍会校验文件。"] = "Selected {value0} v{value1} is unavailable locally and will be skipped. Files will still be validated at launch."

MESSAGES["{value0} v{value1} 要求 {value2} v{value3}，该前置已移出当前配置档。"] = "{value0} v{value1} requires {value2} v{value3}, but that dependency was removed from this profile."

MESSAGES.update({"本地加载": "Local load", "联机同步": "Multiplayer sync", "范围待核实": "Scope unverified", "加载范围": "Load scope", "load_scope 必须为 local 或 synchronized": "load_scope must be local or synchronized."})
MESSAGES["当前服务不支持作者管理，或作品不存在。"] = "This server does not support author management, or the listing does not exist."
MESSAGES["未找到可用的 Steam 安装目录，请先安装或启动 Steam。"] = "No usable Steam installation was found. Install or start Steam first."
MESSAGES["Mod 运行目录兼容处理失败：{value0}\n{value1}"] = "Mod runtime path compatibility setup failed: {value0}\n{value1}"
MESSAGES["默认路径可直接使用。更改下载目录会复制 ZIP 并切换，原文件保留；配置和存档不移动。"] = "The default paths are ready to use. Changing the package directory copies the ZIPs and switches the library. Original files are kept; profiles and game saves stay in place."

MESSAGES.update({
    "游戏目录": "Game directory",
    "Mod 下载包目录": "Mod package directory",
    "选择游戏目录": "Select the game directory",
    "选择 Mod 下载包目录": "Select the Mod package directory",
    "选择…": "Choose…",
    "未检测到游戏，可选择游戏目录。": "Game not detected. You can select its directory.",
    "路径可保留自动检测结果。更改下载目录会迁移本地 ZIP 库。": "You can keep the detected paths. Changing the package directory moves the local ZIP library.",
    "目录设置未完成：{reason}": "Directory settings could not be completed: {reason}",
    "未找到游戏，请在设置中选择包含游戏 EXE 的目录。": "Game not found. Select the directory containing its EXE in Settings.",
    "游戏目录不可用：{path}\n{reason}": "Game directory is unavailable: {path}\n{reason}",
    "卸载本地 Mod": "Uninstall local Mod",
    "选择要卸载的已安装版本。": "Select installed versions to uninstall.",
    "这些配置档正在引用所选版本：": "These profiles reference the selected versions:",
    "无配置档引用。": "No profile references.",
    "确认删除所选本地 ZIP，并移除列出的配置档引用？": "Delete the selected local ZIPs and remove the listed profile references?",
    "没有可卸载的本地版本。": "No local versions to uninstall.",
    "已卸载所选本地版本。": "Selected local versions uninstalled.",
    "仍有待清理文件，请稍后重试。": "Some files still need cleanup. Try again later.",
    "已启用": "Enabled",
    "隐式依赖": "Implicit dependency",
    "当前组成员": "Profile member",
    "作者作品管理": "Manage author listing",
    "读取后验证发布凭证，方可更改作者状态。": "Read the listing to verify your publisher credential before changing its author state.",
    "Mod ID（可查询自己的已下架作品）": "Mod ID (including your hidden listings)",
    "本机发布身份": "Local publisher identity",
    "作者管理响应无效。": "Invalid author-management response.",
    "{message}\n作者状态：{author}\n管理员状态：{admin}\n商店有效状态：{effective}": "{message}\nAuthor state: {author}\nAdministrator state: {admin}\nEffective shop state: {effective}",
    "已上架": "Listed",
    "已下架": "Hidden",
    "可见并可下载": "Visible and downloadable",
    "已隐藏": "Hidden",
    "作者下架": "Hide as author",
    "作者恢复": "Restore as author",
    "本机没有可用的原发布凭证。": "No original publisher credential is available on this device.",
    "正在验证作者身份…": "Verifying publisher identity…",
    "发布凭证已验证。": "Publisher credential verified.",
    "作者状态已保存。": "Author listing state saved.",
    "作品已变化，已重新读取。请核对后再提交。": "The listing changed and has been reloaded. Review it before submitting again.",
    "读取作品": "Read listing",
    "管理员上架": "Administrator listing enabled",
    "作者上架（独立状态）": "Author listing enabled (independent)",
    "商店有效状态：{state}": "Effective shop state: {state}",
    "旧服务未提供作者状态。": "The older server does not provide author state.",
    "作者状态": "Author state",
})

MESSAGES.update({
    "作者管理响应无效": "Invalid author-management response",
    "作者管理请求无效": "Invalid author-management request",
    "作者身份或本机发布凭据无效": "Invalid author identity or local publisher credential",
    "商店作者接口返回 HTTP {value0}": "Author service returned HTTP {value0}",
    "此目录缺少游戏程序或游戏程序集：{value0}": "The game executable or Managed assembly is missing from: {value0}",
    "Mod 库中的目标不是普通 ZIP 文件。": "The library target is not a regular ZIP file.",
    "Mod 库恢复文件缺失，恢复记录已保留。": "A library recovery file is missing. The recovery record has been preserved.",
    "Mod 库恢复时配置已变化，暂存文件已保留。": "The configuration changed during recovery. Staged files have been preserved.",
    "Mod 库恢复记录无效。": "The library recovery record is invalid.",
    "Mod 库目标已有不同内容：{value0}": "The library destination already contains different content: {value0}",
    "Mod 库目标必须是目录。": "The library destination must be a directory.",
    "卸载恢复遇到目标冲突，暂存文件已保留。": "Uninstall recovery found a conflicting target. Staged files have been preserved.",
    "新旧 Mod 库不能互相包含。": "The old and new library directories cannot contain each other.",
    "本地 Mod ZIP 已变化，请刷新后重试。": "The local Mod ZIP changed. Refresh and try again.",
    "迁移时 Mod ZIP 已变化，请重试。": "A Mod ZIP changed during migration. Try again.",
    "这些 Mod 仍被配置档使用，请先确认移除引用。": "These Mods are referenced by profiles. Confirm removal of those references first.",
    "将删除 {count} 个 ZIP，共 {size:.2f} MiB。": "{count} ZIPs will be deleted, totaling {size:.2f} MiB.",
    "该版本已卸载，已取消此前的下载应用。": "This version was uninstalled. Its earlier download will not be applied.",
    "请等待当前 Mod 下载完成后再更改目录。": "Wait for current Mod downloads to finish before changing the directory.",
    "Mod ID 无效": "Invalid Mod ID",
})
