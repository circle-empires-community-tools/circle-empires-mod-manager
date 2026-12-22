# 多游戏包格式与 Rivals 开发

规范 ZIP 沿用包格式 schema 1。在 `ce2mod.json` 使用明确的 `game_id`，允许 `ce2` 与 `rivals` 两种小写值；缺失该字段的旧包归属环形帝国2。新建 Rivals 包必须显式填写 `"game_id":"rivals"`。

完整作品身份由所属游戏、Mod ID 和版本组成。同一 ID 可在两个游戏存在，各自独立维护。其他 `ce2mod.json` 字段、Thunderstore 清单以及插件目录保持 [包格式](package-zh.md) 的要求。

Rivals 的 BepInEx 编译与部署使用 x86 5.4.23.3 加载器。所需 Unity 或原生游戏程序集从开发者的合法 Rivals 安装取得。规范包的 `game_build` 填实际核对的游戏构建，`game_sha256` 填原生 Managed/Assembly-CSharp.dll 的 SHA-256。

原历史 `mod.json` 格式用于本地兼容导入，由原作者提供合法规范包后方可投稿。组合指纹、缺失作者及原生版本的情况须保留真实记录。Rivals 首版沿用游戏原生联机，CE2 公共框架及联机服务的接口只对应 CE2。
