# 环形帝国2 SDK v1 / Circle Empires 2 SDK v1

最新正式关联 / Current release association: [RELEASES.md](RELEASES.md) · [release-association.json](release-association.json). 以下说明对应现役发布件，历史示例验证见清单。

作者 / Author · ZiQi_Star  
状态 / Status · `published`

Mod 基础框架（Framework）`0.1.5`、联机服务 Mod（Online）`0.1.38` 和 Replay `0.1.11` 已发布。SDK 目标为 `netstandard2.1`，API 版本为 `1`。各提供者的包版本、加载范围、已有验证和文件哈希见 [机器可读清单](manifest.json)。

Mod Framework `0.1.5`, Online Services `0.1.38` and Replay `0.1.11` are published. The SDK targets `netstandard2.1` with API version `1`. The [portable manifest](manifest.json) records versions, scopes, verification, and file hashes.

编译示例时，把 `FrameworkApiPath` 指向本目录的 [CE2.Framework.Api.dll](CE2.Framework.Api.dll)。它是由固定的公共源码生成的编译引用。运行时使用 Framework 提供的 API 支持程序集。清单分别记录两种程序集的哈希。BepInEx、Unity 和游戏引用从开发者已安装的环境取得。

Set `FrameworkApiPath` to [CE2.Framework.Api.dll](CE2.Framework.Api.dll) in this folder when compiling the examples. This is a compiler reference built from the fixed public definitions. Framework supplies the API support assembly at runtime. The manifest records their hashes separately. Resolve BepInEx, Unity and game references from your own installation.

- [公共定义与 Framework 契约 / Framework public contract](contracts/framework.md)
- [回放扩展契约 / Replay extension contract](contracts/replay.md)
- [能力索引 / Capability index](capabilities.md)
- [本地 UI / Local UI](examples/LocalUiExample/README.md)
- [共同指令提供者 / Shared command provider](examples/SharedProviderExample/README.md)
- [回放展示扩展 / Replay presentation extension](examples/ReplayExample/README.md)
- Online Services `0.1.38` + Mod Framework `0.1.5` · 开局前规则 / Pre-match rules · [中文](contracts/pre-match-zh.md) · [English](contracts/pre-match-en.md)

`IReplayRequirementsService` 是 Replay 提供者的接口说明。此导出只带 Framework API 引用，示例使用其中公开的回放扩展类型。

`IReplayRequirementsService` is documented as a Replay provider interface. The export contains the Framework API reference, whose public extension types are used by the replay example.

现役版本的公共 API 签名和产品运行验收见 [RELEASES.md](RELEASES.md)。历史示例的编译结果与运行记录独立保留。
