# 环形帝国 Mod 管理器 / Circle Empires Mod Manager

作者 / Author · ZiQi_Star

Windows 独立管理器，提供 Mod 配置组、安装与启停、加载状态、更新、商店和联机服务辅助。公共开发资料包含 Mod 包规范、Framework SDK v1、Online 和 Replay 接口说明与示例。

多游戏客户端在顶部选择环形帝国2或环形帝国：竞争者，独立保存配置、Mod 库、订阅及游戏运行资料，共用账号与应用更新。竞争者使用原生联机以及经验证来源的 x86 加载器。当前 1.5.0 开发候选的真实 Rivals 游戏运行需在合法安装上继续验证。

## 本地开发与构建

使用 Windows、Python 3.13（已验证 3.13.13）和 Tk。仓库已包含经过许可的加载器依赖及既有 Observer 编译件。

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -B tools/run_checks.py
.venv\Scripts\python.exe -B build.py
```

单文件 EXE 与 SHA-256 回执生成在 `.build/package-*/dist/` 和该次构建目录。源代码入口为 `manager.py`。本地工具测试使用隔离用户目录，WebRTC 检查仅走本机数据通道。

共同维护 SDK、同件发布与签名备用渠道参见 [共同维护与应用发布](docs/maintenance.md)。本地签名测试使用合成密钥。

默认构建使用项目原创图标及空服务配置。接入自有服务时，复制 `resources/service.json.example` 到独立配置文件，设置 HTTPS origin，再使用 `build.py --service-config <配置文件>`。可选 `--ca-file <PEM公证书>` 供私有 CA 使用。只有明确配置的同一 HTTPS origin 可启用既有本机管理员迁移功能。实际账号认证仍由服务端验证。生产服务发布配置由正式维护渠道保管。

## 开发 Mod

- [Mod 包格式及制作规范](resources/Mod包格式.md)
- [Mod package standard (English)](resources/Mod包格式_en.md)
- [Framework SDK v1、接口与编译示例](resources/help_center/sdk/README.md)
- [SDK 发行关联](resources/help_center/sdk/RELEASES.md)
- [Rivals 开发与兼容包说明](resources/help_center/developer-rivals-zh.md)
- [Rivals x86 加载器与许可证](docs/rivals-loader.md)
- [最小 BepInEx 示例](resources/help_center/examples/MinimalMod.csproj)
- [管理器用户教程](resources/user_guide.html)

当前 SDK 对应 Framework 0.1.5、Online 0.1.38、Replay 0.1.11，API v1。示例编译所需 Unity 与游戏程序集由开发者自己的合法游戏安装提供。开局前规则示例需要正式 Online DLL 的编译引用，设置方法见 SDK。CE2 Observer 源码位于 `plugins/Observer`，使用合法游戏 Managed 路径和 `resources/loader/core` 作为构建引用。

```powershell
$env:DOTNET_ADD_GLOBAL_TOOLS_TO_PATH = '0'
dotnet build plugins/Observer/CE2.Observer.csproj -c Release "-p:GameManaged=$managed" "-p:LoaderCore=$loader"
```

## 版本来源

首个公共源码基线关联正式管理器 1.3.9。对应正式 EXE 的 SHA-256 为 `fe8604f93669d21e3de942688a0bacbb58250080fb9e1bab24ff72cd209a016c`。公共工作区另外提供通用构建入口、原创图标和可配置服务地址，并将 SDK 更新到现役发布件。详见 [发行基线](docs/release-baseline.json)。由于资源与配置不同，本地构建的 EXE 有独立摘要。

原创项目材料遵循 [MIT](LICENSE)，第三方组件见 [许可及来源](THIRD_PARTY.md)。提交代码请参阅 [贡献说明](CONTRIBUTING.md)。
