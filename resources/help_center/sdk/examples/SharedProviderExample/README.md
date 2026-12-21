# 同步提供者示例 / Shared provider example

共同指令示例，使用 Framework API v1、Framework 0.1.4 和 Online 0.1.37。开发者 ZiQi_Star。以玩家已安装的游戏及 BepInEx 为构建引用。发行示例只包含示例自身代码和资源。

Sample for Framework API v1 with Framework 0.1.4 and Online 0.1.37. Build with your own installed game and BepInEx. Reference assemblies are excluded from the sample's build output.

```powershell
dotnet build SharedProviderExample.csproj -p:FrameworkApiPath="<SDK>/CE2.Framework.Api.dll" -p:GameManaged="<Game>/Circle Empires 2_Data/Managed" -p:LoaderCore="<BepInEx>/core"
```

用管理器加载本例，`ce2mod.json` 声明 synchronized。启动锁应由管理器据实际加载生成，ID、版本、DLL SHA-256 和 synchronized 均须相符。可选的 `package_sha256` 由管理器据实际验证的 ZIP 填入。多人各端需要同一已核定示例和兼容 Online。服务、身份或能力缺失时示例功能停用。

Use a manager-generated launch lock tied to the real loaded package. Include the same verified synchronized provider on each peer. The DLL and optional ZIP fingerprints have separate meanings.

启动组件在 Awake 注册。Framework 持有模块和注册 lease，应用退出时释放。Native startup can detach the BepInEx bootstrap component before normal frames, so the sample leaves registration cleanup to Framework.

在共同能力生效的对局按 F9 给自己的示例状态置一位。它只改变示例的标记。请求含小端有符号 32 位玩家 ID 和一个 0／1 字节。Online 从实际发送者得到 ActorId。提供者重复检查有效负载、归属与边界，日志只有原生 Apply 后显示实际 GS／LS。另一个玩家的 ID、畸形字节或缺少共同能力应产生拒绝。

Press F9 in a negotiated game to set your own example mark. Observe Queued followed by Applied at the actual game and lock steps, or a Rejected result. The provider stores a bounded per-player bitset. The capture payload is 128 bytes with SHA-256. Restore checks identity, capability, data version and digest before replacing its state.

验收应覆盖实际双端提交、外人目标拒绝、保存／恢复与损坏状态拒绝。单独编译用于确认 SDK 依赖和签名。

包声明示例已对齐 1.285 和现役依赖；历史示例 DLL 的签收属于原测试环境。
