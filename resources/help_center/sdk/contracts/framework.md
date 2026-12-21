# Framework 公共 API v1 / Framework public API v1

状态：Framework API v1 已发布。Framework 包 `cn.ziqi.ce2.framework@0.1.4`，加载范围 local。SDK `CE2.Framework.Api.dll` 目标 netstandard2.1，命名空间 `ZiQi.CE2.Framework`。包版本、API 版本、Online 协议和单项能力版本分别管理。

Status: Framework API v1 is published. The API assembly ships with Framework as a support assembly. It uses only .NET types. Use a legally installed copy of the game and BepInEx to build plugin entry points. SDK export consists of public definitions, documentation, and examples.

## 启动和释放 / Startup and lifetime

`FrameworkAccess.IsReady`、`FrameworkAccess.Current`、`FrameworkAccess.ApiVersion` 用于能力探测。`IFramework.RegisterModule(ModuleDescriptor, IFrameworkModule)` 返回模块的 `IModuleContext`。BepInEx 元数据、程序集位置和版本必须与 descriptor 相符。初始化失败释放该模块注册；其他模块继续。退出时调用 context.Dispose，资源由 `Own<T>(T)` 或 `OwnCleanup(Action)` 逆序释放。返回注册 lease 的框架服务已自动归属模块。模块自己的 Harmony owner 可用 OwnCleanup 注册其 UnpatchSelf。

Main-thread initialization and disposal are required. `IMainThread.Post(Action)` can enqueue work from another thread and skips callbacks after owner disposal. Engine-originated events are read-only to consumers. Do not issue game commands from a presentation event.

游戏 1.280 启动时可能提前销毁 BepInEx 引导组件。模块在 Awake 注册后由 Framework 持有，原生帧继续驱动主线程工作，应用退出时按模块注册的逆序释放。示例在引导组件的 OnDestroy 不释放 context。主动卸载模块时仍可在主线程调用 Dispose。

Framework holds the registered module for the process lifetime and drains queued work from native frames. A bootstrap component can be detached during native startup. Register cleanup with the module context and let Framework run it at application exit, or dispose explicitly for an intentional module unload.

## 适配服务 / Adapter services

| 接口 / Interface | 用法与实际范围 / Contract and current scope |
| --- | --- |
| `IEventBus.Subscribe<T>(Action<T>)` | 主线程帧、语言及原生场景／对局／保存／恢复事件。Main-thread frame, language and native lifecycle notifications. |
| `IConfiguration.Get/Set/Migrate/Save` | 按 Mod ID 分区。迁移先更新副本，显式 Save 写入。Partitioned configuration with explicit persistence. Existing Mod preferences keep their existing migration paths. |
| `ILocalization.Register/Get`、`ISettingsRegistry.Register/List` | `LanguageChangedEvent.Language` 为原生语言文件标识。Settings registers metadata for module views. |
| `IUiService.Create(UiElement)` | 主线程本地控件，检查 IsAvailable，调用 Refresh 后重绘。头像读取当前原生对象的 sprite。最小例程已验证热键和按钮回调。Native-style controls can display live entity sprites. |
| `IHotkeyService.Register/FindConflicts/IsContextActive` | 同步快照识别文本焦点、选中单位和资源。冲突查询按上下文，框架热键不拦截原生输入。Context-aware queries and observational shortcuts. |
| `ISelectionService.Current`、`ICameraService.TryGet/TrySet` | 本地选择观测和镜头读写。当前 `Selection.TrySet` 返回 `local-selection-adapter-unavailable`。Playback may render its own selection overlay. |
| `UserViewingIntentEvent(ViewingIntentKind,SimulationPoint)` | 原生摄像机键、中键、边缘滚动、滚轮和选择入口分发。小地图入口仍待确定。Actual gesture intent is distinct from a subsequent camera state change. |
| `IEntityService.FromId/TryGet` | `EntityHandle(Match,Id)` 绑定当前对局。升级事件提供 exact old/new IDs。恢复后重新解析当前原生对象。运输和归属事件来自同步原生回调。 |
| `ILogService.Write`、`IServiceRegistry.Register/TryGet/List` | 结构化日志和 owner 服务表。SharedSimulation 注册须匹配实际加载 ID、版本、程序集哈希以及启动锁中的 synchronized 声明。Online 专属入口由 Online 提供。 |

## 共同指令、状态与录像 / Shared commands, state and recording

`IOnlineSessionService.Current/HasCapability` 读取已协商的能力。`ISharedCommandService.Submit(SharedCommand)` 返回 `CommandResult(RequestId,Status,Reason,ActualPoint)`，随后 `Observe(RequestId,Action<CommandResult>)` 观察最终结果。Queued 代表入队。Applied 代表受信的原生发送者和实际 GS／LS 已校验并执行。Rejected 附原因。缺能力时停用对应功能。

`ISynchronizedCommandRegistry.Register(ISharedCommandProvider)` 由 Online 实现。Provider 提供 `ExtensionDescriptor`，实现 `Validate(SharedExecutionContext,SharedCommand)` 和 `Execute(SharedExecutionContext,SharedCommand)`。验证无副作用，执行使用共同的确定性数据。`SharedExecutionContext` 含受信的 `ActorId` 和 `Point`。Framework 的本地扩展 registry 只运行本地提供者，Online 负责共同扩展的协商和执行。

`IExtensionStateProvider` 提供 `Capture/Validate/Restore`，数据附声明与校验。声明含 provider ID、包版本、程序集 SHA-256、可选的已核定 ZIP SHA-256、能力和数据版本。以加载锁和实际模块确认身份；程序集摘要与发行包摘要分别记录。

普通模块的 `IExtensionStateRegistry` 限本模块。已验证的 Replay 模块可在 ReplayInitial／ReplayCheckpoint 聚合当前模块的 LocalPresentation 状态。恢复先核对保存记录的提供者、版本和实际程序集摘要，再校验负载 SHA-256。所有记录通过提供者 Validate 后，按提供者 ID、能力顺序调用 Restore。各提供者负责单项 Restore 的一致性。

Ordinary registry calls remain module-scoped. The verified Replay module can collect local presentation states at replay boundaries. Restore preflights every saved identity, payload digest and provider validator before dispatching any Restore call. Providers manage their own restore transaction.

`IModuleContext.Recording.RequestPreservation()` 申请被动保留原生录像输入。原生录制开启且 lease 存续时，Framework 可保留经原生 checksum 核实的实际设置和实际接受的空订单。`NativeRecordingStatus` 与 `ReplayReliabilityEvent` 用于报告状态。Replay 控制录制开关、保存和观看。Online 可提供 `IRecordingRequirementsService.Current` 及共同扩展记录状态。

`PresentationSample.Sequence` 是玩家轨迹序号。`PresentationSeconds` 为展示时钟，`SimulationSeconds` 为原生游戏秒数。`NativeVisibleCircleIds` 为 null 时表示未取得，空集合表示已知没有可见环。`IPresentationTrackService.Observe(int,Action<PresentationSample>)` 订阅 Online 采集的轨迹。由 Online 发布的 `PresentationTrackCompletedEvent` 提供已收集样本和完整性标记。镜头和选择轨迹只用于呈现。

Online executes synchronized state at the authoritative simulation point. Consumers can display capability status, queued and applied outcomes, or incomplete recording data. Presentation clocks, local selections and camera state are viewer data.

## 开发资料 / Developer material

机器索引记录 API 入口、候选状态和例子路径。最小 UI 示例已有独立编译证据。共享指令和录像扩展示例跟随相应 Online 与 Replay 能力验收。清洁开发目录验收、Unity 原生行为和正式发布分别记录。

早期 API 固定候选为 r4，Framework runtime 为 r7，均编译 0 警告／0 错误。实际 API 的程序集引用仅 `netstandard`。Runtime 包含同一 API 支持程序集。原生初始化、各钩子实际行为与混装组合作为独立隔离验收。

Published provider hashes and relative developer sources are in the machine-readable index. The public API references only netstandard. Native integration verification remains a separate acceptance step.

[Framework capability index](../capabilities/framework.json) · [Published SDK manifest / 已发布 SDK 清单](../manifest.json) · [Example overview / 示例总览](../README.md)

1.285 正式兼容批验证七件加载、相机位置与缩放、普通和领地双端开局及恢复。公共 API v1 的全部 457 项定义与既有编译引用相符。各项历史示例验收、未获证的接口行为和当前产品实测仍分别引用。
