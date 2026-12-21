# 环形帝国2开发入口

维护者：ZiQi_Star。此资料包的版本和兼容信息以 index.json 为准；index.json 同时是机器可读能力索引。文档内的 published 表示已发布的约定；internal 仅是内部实现参考，不能视为 SDK；unreleased 表示待发布且现在不可调用。

推荐流程：查能力索引 → 检查接口版本与上下文 → 调用公共接口 → 运行相关测试 → 打包发布。

先阅读 [包格式与已发布适配](package-zh.md)。已发布的起点是 BepInEx 插件入口、可选 Ready 状态和管理器包格式；public 方法、反编译结果或内部类不自动成为稳定公共 SDK。已有公共接口优先，其次使用已发布适配；确有缺口再新增实现并说明原因，避免重复实现输入拦截、锁步、恢复与回放。

## 最小日志插件

资料包含 [插件源码](examples/MinimalMod.cs)、[构建项目](examples/MinimalMod.csproj)、[包元数据](examples/manifest.json) 和 [管理器元数据](examples/ce2mod.json)。在 examples 目录执行：

```powershell
dotnet build MinimalMod.csproj -c Release "-p:GameManaged=<你持有的匹配游戏Managed目录>" "-p:BepInExCore=<匹配BepInEx的core目录>"
```

需要 .NET SDK、你合法持有的游戏1.280和BepInEx 5.4.23.5；本包不分发这些程序集。将作者、GUID和包名改为自己的标识。插件在 Awake 初始化写 Hello 日志，完成后 Ready=true；不要把加载器线程之外的工作直接当作游戏主线程。初始化失败不应报告Ready；退出时释放自己注册的事件、钩子和资源。

此示例仅验证编译/加载，不提供框架 UI、Online 指令或录像扩展接口。完成编译后按包格式准备必需文件和你自己的256×256图标，导入新配置并核对实际加载日志；运行游戏验证须使用单独测试目录，不能将打包成功视为行为通过。

## 公共 SDK

Framework 0.1.0、Online 0.1.15 和 Replay 0.1.0 已发布。开发资料含公共定义、编译引用和三个示例。接口版本、前置条件和验证范围见 [公共 SDK](framework-sdk-zh.md)。

Online 0.1.27 与 Framework 0.1.1 提供 [开局前规则接口](developer-prematch-zh.md)，附双语契约及编译示例。
