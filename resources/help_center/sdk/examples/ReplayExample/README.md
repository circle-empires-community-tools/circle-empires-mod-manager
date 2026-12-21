# 回放展示扩展示例 / Replay presentation extension

作者 / Author · ZiQi_Star  
API v1 · 本地 / Local · Replay 0.1.10

按 `F9` 切换本地面板。扩展以一字节记录显隐，并校验提供者、程序集 SHA256、能力版本、数据版本及内容 SHA256。恢复只更新本示例窗口。回放校验事件只写入本地诊断。Framework 卸载模块时会释放注册与界面。

Press `F9` to toggle the local panel. The provider stores visibility in one byte and validates provider identity, assembly SHA256, capability and data versions, and payload SHA256. Restore only affects this example's window. The native replay comparison event provides a local diagnostic. Module disposal releases registrations and UI.

示例在 BepInEx `Awake` 中注册，后续服务由 Framework 上下文管理。原生包装组件的生命周期与回放模块分开。  
The BepInEx `Awake` method registers the module. The Framework context owns the registered resources across the native wrapper's lifetime.

编译时提供公开 Framework API 程序集、BepInEx 核心目录和游戏 Managed 目录。实际录制和恢复需要提供跨模块本地扩展收集的 Framework 运行时及 Replay。只有注册和构建通过时，真实录像往返仍待验收。

Build with the public Framework API assembly, the BepInEx core directory, and the game's Managed directory. Recording and restore require Replay and a Framework runtime that collects local extensions from other modules. A successful build covers compilation. A real recording and playback run verifies the extension.

```powershell
dotnet build ./ReplayExample.csproj -c Release "-p:FrameworkApiPath=$api" "-p:LoaderCore=$loader" "-p:GameManaged=$managed"
```

验收 / Acceptance:

1. 开局前开启面板并录制真实对局。保存后关闭面板，从录像库重新打开该录像。 / Show the panel before match start. Record a real match, hide the panel, then open that recording.
2. 确认面板恢复显隐，日志出现 `REPLAY_EXAMPLE_PANEL_RESTORED`，原生校验可比且一致。 / Verify restored visibility, the restore log, and matching comparable native checks.
3. 使用隔离副本验证未知数据版本或损坏字节被拒绝。 / In an isolated copy, verify rejection of an unsupported data version or corrupt byte.

现役产品通过 1.285 录像冷播，示例回调的独立新一轮实测仍待完成。
