# Online 开局前规则契约

作者 ZiQi_Star。本页适用于商店正式 Online `0.1.37` 与 Framework `0.1.4`。Online 的必需 Framework 依赖声明为 `0.1.2 || 0.1.3 || 0.1.4`。API 仍为 v1；0.1.27 的公开接口均保留。

## 发现服务与登记

在 Framework 模块主线程通过 `context.Services.TryGet<IPreMatchRuleRegistry>(out var rules)` 查找服务。类型位于 Online 的 `ZiQi.CE2.OnlineApi`。当前服务键为 `ziqi.online.pre-match`，服务版本 `1`，执行域为 `SharedSimulation`。网络决议协议版本也为 `1`。包版本、服务版本、协议版本、提供者能力版本及其载荷版本各自独立。

在能力冻结前登记，持有返回的 `IDisposable` 并由模块主线程释放。可调用 `Register(IPreMatchRuleProvider provider)`，或使用以下回调入口。支持纯单人的插件可把类型化桥放进可选联机代码路径，先确认 Online 与服务可用再进入该路径。缺少 Online 时仍需单人加载验证。把依赖 Online 的接口放进会被 Framework 扫描的类型继承列表，曾使候选单人加载失败。

```csharp
IDisposable PreMatchRules.Register(
    IPreMatchRuleRegistry registry, ExtensionDescriptor descriptor,
    Func<bool> isEnabled,
    Func<PreMatchContext, byte[]> capture,
    Func<PreMatchContext, ReadOnlyMemory<byte>, ValidationResult> validate,
    Action<PreMatchContext, ReadOnlyMemory<byte>> prepare,
    Action cancel,
    IEnumerable<ConfigDefinition> hostSettings = null)
```

描述符使用 `SharedSimulation`、唯一能力名、正数 `CapabilityVersion` 和 `DataVersion`。当前能力名接受 1–64 个小写字母、数字、点、下划线或连字符，能力版本上限为 65535。已声明的提供者 GUID 和包版本须与实际 BepInEx 登记吻合。回调必须来自同一个实际加载的插件程序集。Online 读取入口程序集并核对真实 GUID、版本、DLL 摘要和启动锁中的同步范围。包 SHA-256 从可核验的启动锁获得；如有声明，必须与核验结果一致。普通外部提供者需有确证的同步范围。重复能力、超额登记或已冻结后的登记会拒绝。

## 真实房主设置和提案

只有实际 Online 房主在未开局的房间更新设置。持有原生管理权限或某个席位不会获得该权限。房主写入有效设置后调用 `SettingsChanged()`。倒计时已锁定、已放行或当前端不是实际房主时，返回 `false`。声明 `hostSettings` 时只列出提供者自己的 `ConfigDefinition`，且这些值须由房主的 `Capture` 写进冻结载荷。客机按载荷执行，即使本机相同键值不同。Online 只对通过提供者身份验证的这些键取消本地配置差异检查。其它配置、程序集、包及规则文件仍参与各自校验。

| 回调或属性 | 职责 |
| --- | --- |
| `ExtensionDescriptor Descriptor { get; }` | 标识提供者的能力与数据版本。 |
| `bool IsEnabled { get; }` | 供房主判断是否在本次候选中捕获规则。客机和记录恢复对收到的规则按实际载荷校验。 |
| `byte[] Capture(PreMatchContext context)` | 由真实房主按当前设置和上下文产生确定性的独立字节。返回 `null` 表示该提供者使用原生行为。 |
| `ValidationResult Validate(PreMatchContext context, ReadOnlyMemory<byte> payload)` | 纯校验。检查载荷格式、边界和上下文。本次候选可能被反复校验，包括原生读档或录像切换之前。 |
| `void Prepare(PreMatchContext context, ReadOnlyMemory<byte> payload)` | 只暂存本次候选所需状态。候选替换、取消和恢复都可能重复调用。 |
| `void Cancel()` | 清掉本提供者的暂存内容，对重复调用和部分准备保持安全。 |

`PreMatchContext` 提供 `HostNetworkId`、`Mode`、`NativeAreaSize`、`NativeCircleSize`、`MissingCircleChance`、`MirrorMap`、`ComputerCount`、`Cooperative`、`Seed` 和有序的 `Seats`。尺寸与模式字段是实际原生设置值。每个 `PreMatchSeat` 有 `NetworkId`、`PlayerId`、`Seat`、`Team`、`Race` 和 `Role`。公开角色枚举为 `Player`、`Observer`、`Computer`。当前原生快照保留观察者的连接身份，其 `Seat` 为 `-1`。Online 以真实连接核对需要确认的人，AI 数量另外记录。当前决议最多包含 16 条规则及共计 8192 字节的规范编码，其中包含上下文和提供者指纹。单条载荷应为非空并远小于总预算。

## 确认、倒计时与共同放行

1. Online 将房间、版次、真实房主、实际设置、席位及规则绑定到同一决议摘要。房主校验并预备。客机先应用可信的原生设置，再按本端实际上下文校验、预备并发送同一决议的确认。
2. 房主收齐当前真实参与端的确认并复核席位后，才进入原生倒计时。观察者也在真实连接集合内。倒计时末端各端报告到达。房主再次核验上下文、席位和到达集合，广播统一放行。过期确认、过期房间或变更前的席位资料无法放行。
3. 提供者在实际生图入口确认 `Phase == PreMatchPhase.Released` 后，才可读取其暂存状态。应保留该状态供同一决议下的原生重建复用，直到 `Cancel`。`Prepare` 阶段和预览读数用于等候开局。

`Phase` 返回 `Idle`、`Waiting`、`Incompatible`、`Countdown` 或 `Released`。放行前的 `TryReadProposal(string capability, out PreMatchContext context, out byte[] payload)` 用于大厅摘要，返回只读上下文和独立载荷副本。`Reason` 提供运行时诊断，正式 UI 可按阶段和本地化语义提示。实际房主可在放行前调用 `CancelStart()` 撤销尝试。取消、断线、席位变更或提供者撤销可清掉预备。失败尝试的迟到消息仍由闸门拒绝，回到原生走明确的关闭规则路径。选择原生时，提供者仍须依据自身规则确保地图设置回到原生支持的值。

未送齐资料的连接仍可能等待。完成握手后确认不支持同一协议的旧端，或实际规则提供者缺失、不兼容、明确拒绝时，扩展开局显示不兼容。关闭规则或所有提供者返回 `null` 时进入原生路，仍由游戏执行其原有版本和开局检查。无规则的同版真实 LAN 两端已完成倒计时和生图。混装 0.1.26 的样本确认了等待、明确不兼容和取消暂存，关闭 Q13 后抵达既有刷怪池同版检查。完整混版开局仍未验证。

## 存档、恢复和录像

- 放行的开局决议记入原生设置的版本化记录。新录像和保存读取相同决议，单人正常新开局与无标记旧记录按各自原生路径处理。冻结决议供恢复时使用，当前大厅偏好不重新参与捕获。
- **原生选档菜单。** 游戏先判断单人限制，再只读校验水路、既有南瓜刷怪池政策和开局决议。r16 的损坏记录及缺提供者用例均在排队前拒绝。正式 r17 将带标记且通过校验的同一个 `GameState` 交给原生延迟读档。冷菜单实测在下一帧 `Net.Update` 预备失败时，原菜单仍可操作，原生重建未执行。预备成功时，原生读档重建世界后才收起菜单。两条路径均保留原始存档；无标记记录沿用原生入口。
- **实际读档。** 有效和重复决议各进入一次原生恢复生命周期。损坏、缺失、不兼容、校验或预备失败，以及已有政策先否决的样本，均未进入原生重建或共享恢复回调。准备新决议失败时，Online 会清理该准备并尝试重新预备旧决议，已有用例保留了原局。普通单人下一局无旧开局规则或记录标记残留。
- **录像。** 解码一次，在同一个对象上先校验既有刷怪池策略和开局记录，再进入重置、观看和生图。生命周期复验的合法冷回放实际生图并应用保存的决议。错误记录冷拒绝时未重置或生图，热拒绝保留正在播放的对象、地图、倍速和待跳转目标。r15 用例验证了旧刷怪池 v2 后缀损坏时的专属拒绝。r16 用例验证原生读取返回空时仍保留 4 倍速和既有跳转，随后实际跳到原目标。
- **联机接收器。** 原生恢复将记录决议摘要与当前已放行摘要比对。不一致或缺少应有标记时停止应用，同时遵守既有水路和刷怪池检查。r16 双端已在真实 LAN 连通，坏记录由已连接客机在本进程内交给原生接收器。用例观察到一次拒绝、零应用，模拟继续且两端各七次可比校验零差异。坏记录没有从网络传输，完整链路传输和成功恢复有效记录仍须另证。

开局前接口只负责首轮生图及恢复、录像所需的同一开局决议。对战已进入原生锁步后的动作继续使用 `ISharedCommandService` 和对应的共同指令提供者。持续演化的回放或恢复状态使用相应的状态扩展契约。领地拓展的布局、权限和规则取舍由其提供者实现。

## 大厅视图与现役验证

现役增加 `IPreMatchLobbyView`，服务键 `ziqi.online.pre-match.lobby`、版本 1、执行域 LocalPresentation。`TryReadHostLobby(out PreMatchContext context, out bool canEdit)` 提供真实房主可读上下文；`HasAppliedRemoteProposal(PreMatchContext context)` 供客机确认该上下文的提案已应用。它用于显示和设置权限，以规则注册表的状态决定共同生图。

12 月 7 日在 1.285 完成普通 LAN 和领地双端开局、共同校验及完整同局恢复，前文带 r15/r16/r17 的记录为对应历史版证据。旧第三方示例仍需基于现役环境单独验证注册与实机。
