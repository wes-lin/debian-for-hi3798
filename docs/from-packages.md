# 从软件仓库制作 Debian 基础镜像

该流程不读取原始 `rootfs.img`。使用 debootstrap 从有签名的 Debian 归档仓库创建
Debian 12 bookworm / ARM64，复现现有系统的基础配置。软件版本和包数量由归档
仓库及依赖解析决定；不是旧镜像的逐字节复制。

## 主机准备

Ubuntu/WSL：

```sh
sudo apt-get update
sudo apt-get install -y debootstrap qemu-user-static binfmt-support debian-archive-keyring e2fsprogs kmod
cd ~/histb/debian-for-hi3798
bash make-base.sh --check
bash make-base.sh --check-archive
```

ARM64 QEMU binfmt 必须已启用；如检查提示未启用：

```sh
sudo update-binfmts --enable qemu-aarch64
```

配置文件为 `configs/base/bookworm.json`：主机名、软件源、时区、locale 和安装包
列表均由此文件管理。`--plan` 可只查看制作计划。

Ubuntu 自带的 `debian-archive-keyring` 可能早于 bookworm，debootstrap 会报
`Release signed by unknown key (key id F8D2585B8783D481)`。此时下载 bookworm 版本
的 keyring 并用 `--keyring` 指定：

```sh
curl -sSLO https://deb.debian.org/debian/pool/main/d/debian-archive-keyring/debian-archive-keyring_2023.3+deb12u2_all.deb
dpkg-deb -x debian-archive-keyring_2023.3+deb12u2_all.deb /tmp/keyring
sudo bash make-base.sh --keyring /tmp/keyring/usr/share/keyrings/debian-archive-keyring.gpg
```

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

默认生成：

```text
~/histb/artifacts/debian-base/bookworm-arm64.img
~/histb/artifacts/debian-base/bookworm-arm64.json
~/histb/artifacts/debian-base/bookworm-arm64.packages.txt
~/histb/artifacts/debian-base/bookworm-arm64.sha256
```

默认基础 ext4 为 500 MiB；`--size-mib` 可扩大容量。已有输出拒绝覆盖，可通过
`--output` 指定新的文件名。旧版 `rootfs.img` 已删除；现有发布包快照仍可用于回退。
`HISTB_WORK_ROOT` 或 `--work-root` 可调整工作根目录；sudo 可能过滤环境变量，
因此使用 sudo 时建议直接传 `--work-root`。

基础配置包括 root SSH 密码登录、eth0 DHCP、串口登录、bookworm 官方源和
security 源、时区和登录信息。SSH 主机密钥在构建时清除，由首次开机服务重新生成；
machine-id 也在设备上生成。基础镜像尚不包含 SDK 驱动和最终根分区 fstab，
扩容和板级服务由下一步的适配层安装。

## 生成烧录包

基础镜像制作完成后，以普通用户执行：

```sh
cd ~/histb/debian-for-hi3798
HISTB_SDK_ROOT="$HOME/histb/HiSTBLinuxV100R005C00SPC060-6.12" bash build.sh
```

默认读取 SDK 6.12 快照：

```text
out/hi3798mv200_6.12/media-probe/kernel       # 内核构建目录（.config、System.map）
out/hi3798mv200_6.12/final-boardtest/modules  # hi_* 模块快照（15 个）
out/hi3798mv200_6.12/final-boardtest          # hi_kernel.bin 等烧录产物
```

可用 `HISTB_612_KERNEL`、`HISTB_612_MODULES`、`HISTB_612_IMAGES` 指向新的快照。
6.12 内核版本号为 `6.12.0-histb`（`CONFIG_LOCALVERSION="-histb"`），
适配后模块位于镜像的 `/usr/lib/modules/6.12.0-histb/kernel/drivers/histb612/`。
需要旧内核时使用 `bash build.sh --kernel-profile 4.4`，它读取
`out/hi3798mv200/hi3798mv2dmo` 的 4.4 内核构建目录和 `image/emmc_image` 产物。

最终产物位于 `~/histb/artifacts/debian/`，包含 Debian 独立 bootargs、HiTool 分区模板、
`hi_kernel.bin` 和稀疏 rootfs 镜像。新基础镜像使用独立的提取树
`~/histb/build/debian/rootfs-from-base/`。需要自定义的基础镜像路径时：

```sh
bash build.sh --image /绝对路径/新基础镜像.img --tree /绝对路径/单独提取树
```

`bash build.sh` 默认使用生成的基础镜像，`--from-base` 保留为兼容参数。
成功后替换 Debian 烧录包目录；发布时保存独立版本快照。

## 验证边界

`--check` 检查主机依赖，`--check-archive` 实际验证归档签名和软件包解析；
`tests/test_make_base.py` 检查网络、SSH、配置校验和设备身份生成流程，并校验
基础镜像的网络静态文件与 `rootfs/` 覆盖层完全一致（两者共用同一份来源）。
完整制作还会检查 sshd 配置与 ext4 文件系统，并保存软件包版本及镜像 SHA256。
离线镜像完成后，仍需在设备上验证 systemd、SSH、联网和 HDMI（含 6.12 媒体模块加载）。

实现参考：[Debian 官方 debootstrap/异架构安装说明](https://www.debian.org/releases/stable/arm64/apds03.en.html)。
