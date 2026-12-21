# Framework SDK v1 开发指南

作者 ZiQi_Star。Framework、Online 和 Replay 已按下表版本发布。SDK 供编译与隔离测试使用。[SDK 文件与版本清单](sdk/README.md)

针对 Online 0.1.37 与 Framework 0.1.4 的 [开局前规则接口](developer-prematch-zh.md) 另附编译示例和对应版本要求。

| 运行时 | Mod ID | 已发布包版本 | 加载范围 |
| --- | --- | --- | --- |
| Framework | `cn.ziqi.ce2.framework` | 0.1.4 | 本地 |
| Online | `cn.ziqi.ce2.online` | 0.1.37 | 联机同步 |
| Replay | `cn.ziqi.ce2.replay` | 0.1.10 | 本地 |

SDK 程序集为 `CE2.Framework.Api.dll`，目标框架 `netstandard2.1`，命名空间为 `ZiQi.CE2.Framework`，API 版本为 1。导出的是根据同一份已固定公共源码生成的无调试符号引用程序集，仅用于编译。随包清单分别记录导出引用程序集的 SHA-256 和实测所用运行时支持程序集的 SHA-256。游戏运行时使用 Framework 包自带的支持程序集。Mod 包版本、API 版本、联机协议和能力版本各自独立。现役版本对应游戏 1.285，例程的既有运行记录见 SDK 发布关联。安装或更新时核对实际包版本和程序集。[Framework 公共契约](sdk/contracts/framework.md)

## 在干净目录编译

将导出包解压到独立目录。准备支持 `netstandard2.1` 的 .NET SDK、合法安装的游戏和相匹配的 BepInEx。编译三个例程时，分别把下列 MSBuild 属性指向自己的文件或目录：

| 属性 | 指向 |
| --- | --- |
| `FrameworkApiPath` | 随包导出的 `CE2.Framework.Api.dll` |
| `LoaderCore` | 含 `BepInEx.dll` 的核心目录 |
| `GameManaged` | 游戏的 Managed 目录，含 `UnityEngine.dll` 和 `UnityEngine.CoreModule.dll`。同步提供者还使用其中的 `Newtonsoft.Json.dll`。 |

在相应例程目录运行以下命令。将项目名换为 `SharedProviderExample.csproj` 或 `ReplayExample.csproj` 即可编译其余两例。

```powershell
dotnet build LocalUiExample.csproj -c Release "-p:FrameworkApiPath=$api" "-p:LoaderCore=$loader" "-p:GameManaged=$managed"
```

先将 `$api`、`$loader`、`$managed` 设为上表的实际路径。项目将这些程序集标为仅编译引用。示例作为 Mod 打包时使用自己的入口 DLL 和正常的 Mod 包声明及资源，Framework API 支持程序集由 Framework 运行时随包提供。

## 模块生命周期

在 BepInEx 的 `Awake` 中检查 `FrameworkAccess.IsReady`，再通过 `FrameworkAccess.Current.RegisterModule` 注册 `IFrameworkModule`。描述符应匹配加载的 Mod 身份与版本。框架在主线程调用 `Initialize(IModuleContext)`。通过 `Own` 或 `OwnCleanup` 管理模块自有资源，使用有归属的服务注册释放回调。游戏启动期间可能销毁 BepInEx 包装组件，框架仍持有模块。主动卸载时在主线程释放模块上下文。

## 三个例程

| 例程 | 编译与定向验证 | 实际运行所需 |
| --- | --- | --- |
| [本地界面](sdk/examples/LocalUiExample/README.md) | 编译通过，原生运行中已验证本地热键和按钮回调。演示通过 `IUiService` 创建窗口，代码含语言切换刷新及热键冲突处理。 | Framework。进入对局后按 F10 打开窗口。窗口按钮写本地日志。 |
| [联机同步提供者](sdk/examples/SharedProviderExample/README.md) | 编译和纯托管检查通过。双端原生测试验证了受信发送者的共同指令实际执行，双方状态一致。 | Framework 和兼容 Online。各参与端使用同一已核定的同步示例，按包声明由管理器生成与实际加载一致的启动锁。对局协商到示例能力后，玩家按 F9 为自己的示例标记置位。 |
| [回放展示扩展](sdk/examples/ReplayExample/README.md) | 编译通过，原生运行中已验证本地界面扩展状态的采集和恢复。示例通过 `IExtensionStateProvider` 保存一字节面板显隐，并验证版本和内容摘要。 | Framework 和 Replay。按 F9 切换本地面板。多人轨迹与共同状态能力由兼容 Online 提供。 |

共同指令先用 `IOnlineSessionService.HasCapability` 检查本局协商能力，再调用 `ISharedCommandService.Submit`。收到 `Queued` 后通过 `Observe` 等待最终结果。只有 `Applied` 表示已在实际游戏步和锁步执行，`Rejected` 会给出原因。共同提供者通过 Online 的 `ISynchronizedCommandRegistry` 注册并验证受信发送者。回放示例用 `IModuleContext.Extensions` 注册 `LocalPresentation` 状态，恢复只更新本地面板。[回放扩展契约](sdk/contracts/replay.md)

三个例程已在干净目录编译。上表列出各例程的定向原生验证，双端测试在同机隔离环境运行。[适配范围](pending-zh.md)
