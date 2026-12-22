# 共同维护与应用发布

共同维护功能使用管理器现有账号认证。开发者经绑定设备所有者授权后，可以在账号页的「共同维护」中使用其已获准的管理器、Framework 或 Online 发布权限。所有正式写入继续由服务端检查当前账号、授权及修订，发布结果以返回的回执为准。

## 管理器发布

1. 从独立分支及已审核源码构建固定 EXE，保留构建回执。输入严格递增的三段版本号、中英更新说明和公开 Git commit。
2. 管理器记录当前正式 revision，校验固定文件的长度和 SHA-256，确认后创建暂存事务、上传、提交。
3. 网络中断后可用暂存编号读取状态或继续。已提交事务的回执可重新读取，已发布 EXE 保持不可变。所有者可从发布历史选择旧版本回退，后续新版本仍须高于历史最高版本。
4. GitHub 镜像由服务端在正式提交之后同步同一 EXE。镜像失败可按正式记录重试。

## 命令行与 Python 接口

登录完成后，开发环境的 `python -m maintenance_cli` 使用同一受 Windows 保护的本机账号会话。查看实际权限及发布状态。

```powershell
python -m maintenance_cli capabilities
python -m maintenance_cli manager-state
python -m maintenance_cli release-status <upload_id>
```

发布固定件前读取实际 revision，将更新说明存为 UTF-8 文本，指定公开 commit。

```powershell
python -m maintenance_cli publish-manager manager.exe 1.4.0 --notes-file notes.md --source-commit <commit> --expected-revision <revision> --yes
```

从上次暂存继续时加 `--upload-id <upload_id>` 并使用对应原始文件、说明及 revision。其余命令请运行 `python -m maintenance_cli --help`，包括共享 Mod 状态、上传、编辑资料和设备所有者权限管理。发布脚本可直接复用 `maintenance_client.MaintenanceClient` 的方法。凭据由正常账号登录管理，命令行无需输入或打印令牌。

## 备用发行源

原 HTTPS 更新清单及 SHA 下载协议保持兼容。配置可信 GitHub 镜像时，从维护者取得确定的公开仓库身份和 Ed25519 公钥，将 `resources/release-trust.json.example` 复制到独立构建配置后通过 `build.py --release-trust <path>` 注入。正式签名私钥与 GitHub 凭据由服务端保管。

主渠道清单可用时，只采用与其版本、文件 SHA-256 和大小一致的镜像资产。主渠道无法取得时，客户端使用预置公开验证密钥校验镜像签名清单，拒绝已观测 revision 回退、旧版本安装及不匹配的资产。下载内容通过既有更新器完整性校验与安装回退事务。

在本地测试中可使用合成签名及仓库身份。当前公开构建默认未配置镜像，不自动连接任何 GitHub 仓库。
