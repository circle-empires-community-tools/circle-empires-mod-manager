# 第三方材料与许可证

根目录 MIT 许可证覆盖 ZiQi_Star 可授权的原创管理器源码、公开 SDK、示例、说明和原创构建资源。下列第三方材料遵循各自的许可证。

- `ce2_webrtc/` 为 aiortc 的适配代码，保留该目录的 LICENSE、NOTICE.md 和 UPSTREAM.json。
- `resources/loader/` 中的 BepInEx、HarmonyX、Doorstop 等第三方运行时依赖保留原许可证。详见 `resources/third_party_licenses/` 的许可证文本、来源、二进制清单和 Doorstop 源码归档。CE2.Observer 为项目自有代码，源码见 plugins。
- `resources/loader-rivals/` 包含官方 BepInEx 5.4.23.3 x86 及 UnityDoorstop 4.4.0，具体许可、来源和完整 Doorstop 源码见 `resources/third_party_licenses/rivals/`。
- Python 构建和运行依赖以 requirements.txt 固定版本，各自许可证随其包提供。独立互操作测试所需 aiortc 可按 UPSTREAM.json 的版本另行安装。

游戏程序集通过使用者自己的合法安装取得。游戏图标、正式服务器配置及证书由正式构建环境单独提供，本仓库包含独立原创图标和服务配置示例。
