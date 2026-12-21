# 开局前规则提供者

作者 ZiQi_Star。现役 Online 0.1.37 与 Framework 0.1.4 已在商店发布，接口沿用 v1。历史 opening-r17 验证见 SDK 发布关联。服务键为 `ziqi.online.pre-match`，服务版本为 `1`。Framework 通过 API v1 提供服务发现。

1. 需要房主设置影响首轮地图或开局布局时，阅读[开局前规则契约](sdk/contracts/pre-match-zh.md)。从真实房主捕获选项，按同一原生上下文校验与暂存，再让原生生图读取已放行的结果。
2. 参考[最小示例](sdk/examples/PreMatchProviderExample/README-zh.md)。示例只演示完整生命周期，不插入原生生图代码。开发者可用已有 BepInEx、Framework API 和正式 Online 引用离线编译。
3. 工具可读[能力条目](sdk/capabilities/online-pre-match.json)。其中服务键用于发现注册表。提供者的能力名、能力版本和载荷版本独立由其包声明。

局内操作继续通过现有共同指令接口进入原生锁步。兼容性检查、更新大厅摘要和持久化扩展状态都应在各自生命周期处理。契约列出了已验的选档、冷回放及拒绝分支。原生 LAN 的拒绝用例在真实已连接客机内调用接收器，完整网络传档及有效联机恢复仍须独立验证。
