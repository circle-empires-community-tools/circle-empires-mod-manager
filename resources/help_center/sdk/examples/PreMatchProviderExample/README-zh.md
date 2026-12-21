# 开局前规则提供者编译示例

本例只演示一个由房主决定的整数。运行时注册要求通过管理器启动，并在启动锁中确认插件 ID、包版本、程序集 SHA-256 和联机同步范围。编译通过只证明接口签名匹配，实际注册、联机开局和读档需另行验证。

本例声明 Framework 和 Online 为运行时硬依赖，因为它只有开局前联机功能。需要同时支持单人玩法的 Mod 应隔离 Online 专用代码，在确定已加载的版本与能力后再进入该分支。

房主配置 `Opening/Enabled` 默认关闭，`Opening/Intensity` 默认 2。房主启用后，`Capture` 把 1 至 3 的值编码为一个字节。客机和记录恢复路径均以收到的决议为依据。纯函数 `Validate` 检查上下文、长度和取值范围。回调注册中的两个 `ConfigDefinition` 标记房主偏好，客机的本地配置无需与房主一致。

`Prepare` 仅保存经过校验的值，`TryReadReleased` 只在 `Released` 时读取，`Cancel` 可重复清空。示例不消耗暂存值，因此原生重建期间还能读取同一结果。若将来添加大厅设置界面，编辑后应调用 `SettingsChanged()` 并处理拒绝。示例没有加入游戏钩子和大厅按钮，也没有实现地图规则。

将 `OnlineApiPath` 指向已安装或从正式 Online 0.1.37 包提取的 `CE2.Online.dll`。将 `FrameworkApiPath` 指向 SDK 的 `CE2.Framework.Api.dll` 编译引用，再指定 BepInEx `core` 和游戏 `Managed` 目录。原示例曾用 opening-r10 离线编译并对照正式 r17。0.1.37 的公开 API 保留原签名，当前版本仍需独立编译及运行验收。

```powershell
dotnet build PreMatchProviderExample.csproj -c Release `
  "-p:FrameworkApiPath=$FrameworkApiPath" "-p:OnlineApiPath=$OnlineApiPath" `
  "-p:LoaderCore=$LoaderCore" "-p:GameManaged=$GameManaged"
```
