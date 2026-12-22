# Replay 0.1.11 消费与扩展契约 / Replay consumption and extension contract

状态：Replay 0.1.11，契约 v1 已发布；静态与实际运行验收分开。唯一提供者 `cn.ziqi.ce2.replay`，本地，作者 `ZiQi_Star`。依赖 Framework API v1；Online 是多人能力提供者，其他战斗玩家无需安装 Replay。旧 Observer 独立保留。

## 原生重演边界 / Native replay boundary

使用原生 `ReplayManager.CreateReplayAtGameStartIfApplicable`、实际 `OrderManager.ApplyAllOrderTypes`、`ReplayManager.SaveReplayToFile`、`LoadReplay`、`LoadAndPlayLastReplay` 和未经修改的 `AreaCheckSumManager.CompareSums`。文件仍为原生设置、真实有效订单及空订单、seed、原生 GS/LS/dTime 历史和校验；不记录视频、不注入中途 checkpoint、不写 watching/PN/kernel、不跳步、不跳校验。

自动录制启用本机 ReplayManager 的 recording 开关。`IModuleContext.Recording.RequestPreservation()` 申请 Framework 原生来源保留，实际 Apply 后追加真实空订单。新录像要求实际原生起点，中途载入存档产生的录像入口会明确显示缺少可重演起点。Online 负责多人共同来源的确认。原生 Save 生成文件，侧车与文件 SHA256 绑定，保存在本机。

## Framework v1 消费 / Framework consumption

`FrameworkAccess.Current.RegisterModule(new ModuleDescriptor("cn.ziqi.ce2.replay","0.1.11",1),module)`；所有回调主线程。配置、热键、日志、服务和事件归 module lifetime。`C` 是 Replay context 热键，可自定义。Camera/SelectionChanged 的 `InputOrigin.User` 取消整体跟随；Playback/Module 不取消。悬停、数据面板及播放器 UI 不取消。播放选区独立显示，不调用原生模拟 SelectionManager。

使用 `ICameraService.TryGet/TrySet(CameraState,InputOrigin.Playback,out reason)`；只写展示镜头。选择服务若未提供安全本地 adapter，保持独立头像/高亮。轨迹 10Hz + 变化检测，包含 playerId、GS/LS、镜头/缩放、单位 ID、受限操作标记；不采系统键、聊天文本。

## Online 服务需求 / Online service requirements

既有 v1 `IPresentationTrackService` 的 PublishLocal/Observe/IsComplete 和 `IObserverRoleService.CanObserve`；发包、接收、重连/结束补齐及真实角色验证均由 Online 实施。Online 无 Replay 也采集自身最小视角；只有真实合法观察者可订阅实时完整轨迹，观看对象不改变身份/队聊权限。Replay 在离线回放读已存轨迹，在 SP 只记自己的本地轨迹。缺段明确标 incomplete。

`IReplayExtensionRegistry.List` 为 shared 描述入口；shared Capture/Validate/Restore 必须由 Online 对原生录制/保存/恢复生命周期执行。Replay 不调用 local registry 恢复 shared 状态。需 Online 额外提供“本机共同录制来源已批准/可用”和规则配置摘要，不能从装了 Online 推断完整能力。Framework `IExtensionStateRegistry.CaptureLocal/RestoreLocal` 仅 LocalPresentation。

独立迷雾选择与数据面板分离。录像采集真实 `CircleUI.isVisible`，离线播放通过原生视觉入口更新圆域雾面和单位显示。缺失轨迹明确显示玩家视野不可用。`PresentationSample.SimulationSeconds` 定位原生步，`PresentationSeconds` 与 `Sequence` 保留展示采样顺序。`PresentationTrackCompletedEvent` 绑定当前 Framework 对局身份，完成或部分轨迹都能回填至原文件哈希一致的侧车。实时数据订阅使用真实观察者授权。

## 存储和配置接口 / Storage and requirements

持久目录：`Application.persistentDataPath/cloud/Replays` 原生文件及 `ZiQiReplay` 下逐录像 sidecar/轨迹；均仅本机。sidecar format `ce2-replay-v1`，绑定 native replay SHA、本次游戏构建、原生语言、真实 Mod ID/version/DLL SHA、capability/version/dataVersion、rules/config 摘要（缺少则记录 unavailable）。public `IReplayRequirementsService.GetRequirements(replayId)` 只返回版本、哈希、能力和配置引用；不修改用户常用配置，不含凭据/绝对机器路径/可执行 Mod。管理器据独立配置引用准备环境；差异仅提示并允许尝试，不静默换版本。

## 可靠性与验收 / Reliability

只读 native CompareSums postfix 统计非 placeholder 可比结果；有真实差异立即暂停、取消定位、停止“可靠”状态，保留 native 差异与 GS/LS。无可比值标 waiting/unverified，不能标通过。暂停/倍速仅原生播放器；向后从头 LoadAndPlay、向前有限加速到目标，取消停在真实到达步，不修改步号。旧 native 无 sidecar/轨迹：自由观看且明确视角不可用；版本差异可尝试。

定向验收范围见 SDK 指南。完整检查项包括：主菜单位置与中英、SP 自动保存/空输入/从头校验、MP 仅一端 Replay、观察者角色、轨迹取消/插值、迷雾 adapter、定位取消和真实校验失败停播。已有 Lab 固定结果不自动成为本产品运行通过。

12 月 22 日 Replay 0.1.11 实际加载于 1.285 双端七件组合，原生开局和同局恢复校验一致。12 月 7 日 Replay 0.1.10 的 1.285 新进程冷播八次可比原生校验一致，保留为该历史版本的证据。当前 Replay 0.1.11 的冷播未重复实测。实时观战、完整统计与社区示例新一轮实测仍按各项证据验证。
