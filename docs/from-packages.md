# 从软件仓库制作 Debian 基础镜像

该流程不读取原始 `rootfs.img`。使用 debootstrap 从有签名的 Debian 归档仓库创建
Debian 12 bookworm / ARM64，复现现有系统的基础配置。软件版本和包数量由归档
仓库及依赖解析决定；不是旧镜像的逐字节复制。

## 主机准备

Ubuntu/WSL：

```sh
sudo apt-get update
sudo apt-get install -y debootstrap qemu-user-static binfmt-support debian-archive-keyring e2fsprogs kmod
cd <workspace>/debian-for-hi3798
bash make-base.sh --check
bash make-base.sh --check-archive
```

ARM64 QEMU binfmt 必须已启用；如检查提示未启用：

```sh
sudo update-binfmts --enable qemu-aarch64
```

配置文件为 `configs/base/bookworm.json`：主机名、软件源、时区、locale 和安装包
列表均由此文件管理。`--plan` 可只查看制作计划。

若宿主 keyring 太旧导致签名验证失败，先更新宿主的 Debian archive keyring，
或为 `make-base.sh --keyring /绝对路径/keyring.gpg` 指定有效文件。
统一构建可通过 `HISIELEC_DEBIAN_KEYRING` 设置同一文件，不关闭签名验证。

## 生成基础镜像

```sh
sudo bash make-base.sh
```

root 密码来源优先级：`--root-password-file /绝对路径/密码文件` >
`configs/base/bookworm.json` 的 `root_password`（当前固定为 `debian`）> 交互输入。
适配阶段（`build.sh`）会用 `debugfs` 把 `/etc/shadow` 的 root 哈希再写一次，
因此**最终烧录镜像**的密码以适配时读取的值为准：默认取同一份配置，
也可给 `build.sh` 传 `--root-password-file` 覆盖。
仓库配置里的固定密码便于直接复现同一固件，但属于**明文公开**，只适合内网或开发板；
对外发布请改用 `--root-password-file`（密码文件放仓库外）或改用 SSH 公钥登录。
无论来源如何，密码都不会写入日志、软件包清单、`--plan` 输出和构建元数据。
需要 root 是因为 debootstrap、chroot 和文件 UID/GID 必须正确设置。

默认生成（以工作区根目录为 `HISTB_WORK_ROOT`）：

```text
artifacts/debian-base/bookworm-arm64.img
artifacts/debian-base/bookworm-arm64.json
artifacts/debian-base/bookworm-arm64.packages.txt
artifacts/debian-base/bookworm-arm64.sha256
```

默认基础 ext4 为 500 MiB（`--size-mib` 默认 500，最小 500）；`--size-mib` 可扩大容量。
已有输出拒绝覆盖，可通过 `--output` 指定新的文件名，或用 `--replace` 在成功后覆盖。
`HISTB_WORK_ROOT` 或 `--work-root` 可调整工作根目录；sudo 可能过滤环境变量，
因此使用 sudo 时建议直接传 `--work-root`。

基础配置包括 root SSH 密码登录、eth0 DHCP、串口登录、bookworm 官方源和
security 源、时区和登录信息。SSH 主机密钥在构建时清除，由首次开机服务重新生成；
machine-id 也在设备上生成。基础镜像尚不包含 SDK 驱动和最终根分区 fstab，
扩容和板级服务由下一步的适配层安装。

## 生成烧录包

基础镜像制作完成后，以普通用户执行：

```sh
cd <workspace>/debian-for-hi3798
HISTB_SDK_ROOT="<workspace>/HiSTBLinuxV100R005C00SPC060-6.12" bash build.sh
```

当前使用 SDK 公共包：

```text
out/hi3798mv200_6.12/platform/bookworm/kernel-candidate/
```

公共包包含日期版本内核、模块、固件、bootloader 和启动参数。
最终输出在工作区 `artifacts/images/debian/`，包括 `partitions/` 与
`debian-mv200.img`；分区包同时携带 `bootargs.bin`、`bootargs-force-emmc.bin`
及对应 bootargs 文本；实际容量、版本和校验值见产物清单。
`/usr/sbin/histb-resize-root`、`/usr/sbin/histb-system-switch` 与两份
`/etc/histb-bootargs-*.bin` 由 SDK 公共打包器注入，不需要在 Debian 适配层重复安装。
配置、复用和自定义路径见 [工作区构建](https://github.com/wes-lin/histb-workspace/blob/main/docs/build.md)。

自定义原始 rootfs 时，直接使用 `python3 scripts/adapt_debian_rootfs.py --help`
查看组件参数；这些低层参数不直接传给统一 `build.sh`。

## 验证边界

`--check` 检查主机依赖，`--check-archive` 实际验证归档签名和软件包解析；
`tests/test_make_base.py` 检查网络、SSH、配置校验和设备身份生成流程，并校验
基础镜像的网络静态文件与 `rootfs/` 覆盖层完全一致（两者共用同一份来源）。
完整制作还会检查 sshd 配置与 ext4 文件系统，并保存软件包版本及镜像 SHA256。
离线镜像完成后，仍需在设备上验证 systemd、SSH、联网和 HDMI（含 6.12 媒体模块加载）。

实现参考：[Debian 官方 debootstrap/异架构安装说明](https://www.debian.org/releases/stable/arm64/apds03.en.html)。
