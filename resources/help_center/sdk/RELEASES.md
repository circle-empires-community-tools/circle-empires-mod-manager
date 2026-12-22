# 最新正式 SDK 使用入口

本目录来自正式管理器 1.3.9 发布时的 28 个 SDK 文件。manifest.json 更新为现役产品及历史示例证据；release-association.json 同时记录 1.3.9 原始 SDK 文件和本次导出的摘要。最新公开组件为 Mod 基础框架（Mod Framework）0.1.5、联机服务 Mod（Online Services）0.1.38、Replay 0.1.11，API 版本 1，编译引用程序集名称 CE2.Framework.Api，CLR 版本 1.0.0.0。编译引用和原生 Framework 运行时 API 的 74 个公共类型、457 项公开定义逐名一致。

- api 目录是 MIT 公共源码，可独立编译为 API 引用。正式运行由 Framework 包提供 API。
- PreMatchProviderExample 引用合法获取的正式 Online DLL，路径由 OnlineApiPath 指定，构建时 Private=false。0.1.38 保留 0.1.37 的公开接口。0.1.37 延续 0.1.27 的公开开局接口，并提供 IPreMatchLobbyView（TryReadHostLobby、HasAppliedRemoteProposal），服务 ID ziqi.online.pre-match.lobby / v1 / LocalPresentation。公共文档与发布记录应随以后变更更新。
- 示例、能力索引与契约以本目录为入口。第三方编译依赖从开发者自己的合法游戏及加载器中取得；附带的第三方许可证保留归属。
- 地图运行提供者后续复用 Framework 的模块、配置和事件服务，Online 的 PreMatch provider 及已发布 IPreMatchLobbyView，Replay 历史与 Territory 的唯一生图合同。当前阶段仅有已有公共接口的来源和签名清单。

本目录的 API、示例及开发者资料供公共仓库采用。私有 Mod 产品实现及游戏程序集由各自的授权存储或正式渠道取得。
