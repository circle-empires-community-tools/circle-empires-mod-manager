# SDK 适配范围

Framework API v1、Online 公共共同指令和 Replay 扩展已随对应版本发布。两项适配仍有明确限制。

- `ISelectionService.Current` 可读取本地选区。`Selection.TrySet` 当前返回 `local-selection-adapter-unavailable`。Replay 用独立选区标记展示录到的单位。
- `UserViewingIntentEvent` 支持已有的原生摄像机键、中键、边缘滚动、滚轮和选择入口。小地图点击入口仍待确定，游戏 1.280 的本轮场景没有可验的活跃原生小地图控件。

联机与观战的定向运行验证使用同机隔离双端。异地连接、八人实局、UU/Radmin 和公开服务带宽仍待各自验证。[Framework 公共契约](sdk/contracts/framework.md)
