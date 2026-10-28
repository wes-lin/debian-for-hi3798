# 从软件仓库制作 Debian 基础镜像

该流程不读取原始 `rootfs.img`。使用 debootstrap 从有签名的 Debian 归档仓库创建
Debian 9 stretch / ARM64，复现现有 4.4 系统的基础配置。软件版本和包数量由归档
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

配置文件为 `configs/base/stretch.json`：主机名、软件源、时区、locale 和安装包
列表均由此文件管理。`--plan` 可只查看制作计划。

## 生成基础镜像

```sh
sudo bash make-base.sh
```

脚本交互询问 root 密码。自动化环境可用 `--root-password-file /绝对路径/密码文件`
传入单行密码；密码不写入日志、软件包清单和构建元数据。密码文件由调用者保管。
需要 root 是因为 debootstrap、chroot 和文件 UID/GID 必须正确设置。

默认生成：

```text
~/histb/artifacts/debian-base/stretch-arm64.img
~/histb/artifacts/debian-base/stretch-arm64.json
~/histb/artifacts/debian-base/stretch-arm64.packages.txt
~/histb/artifacts/debian-base/stretch-arm64.sha256
```

默认基础 ext4 为 500 MiB；`--size-mib` 可扩大容量。已有输出拒绝覆盖，可通过
`--output` 指定新的文件名。旧版 `rootfs.img` 已删除；现有发布包快照仍可用于回退。
`HISTB_WORK_ROOT` 或 `--work-root` 可调整工作根目录；sudo 可能过滤环境变量，
因此使用 sudo 时建议直接传 `--work-root`。

基础配置包括 root SSH 密码登录、eth0 DHCP、串口登录、stretch 归档源、时区和
登录信息。SSH 主机密钥在构建时清除，由首次开机服务重新生成；machine-id 也
在设备上生成。基础镜像尚不包含 SDK 驱动和最终根分区 fstab，扩容和板级服务
由下一步的适配层安装。

## 生成 4.4 烧录包

基础镜像制作完成后，以普通用户执行：

```sh
cd ~/histb/debian-for-hi3798
bash build.sh
```

或在 SDK 根目录使用统一入口：

```sh
python3 scripts/manage-44-images.py build debian
python3 scripts/manage-44-images.py verify debian
```

最终产物位于 `~/histb/artifacts/debian/`，沿用现有 4.4 模块、板级 overlay、
Debian 独立 bootargs 和 HiTool 分区模板。新基础镜像使用独立的提取树
`~/histb/build/debian/rootfs-from-base/`。需要自定义的基础镜像路径时：

```sh
bash build.sh --image /绝对路径/新基础镜像.img --tree /绝对路径/单独提取树
```

`bash build.sh` 默认使用生成的基础镜像，`--from-base` 保留为兼容参数。
成功后更新 Debian 烧录包目录；发布时使用统一管理脚本的 `snapshot` 保存独立版本。

## 验证边界

`--check` 检查主机依赖，`--check-archive` 实际验证归档签名和软件包解析；
`tests/test_make_base.py` 检查网络、SSH、配置校验和设备身份生成流程。完整制作
还会检查 sshd 配置与 ext4 文件系统，并保存软件包版本及镜像 SHA256。
离线镜像完成后，仍需在设备上验证 systemd、SSH、联网和 HDMI。

实现参考：[Debian 官方 debootstrap/异架构安装说明](https://www.debian.org/releases/stable/arm64/apds03.en.html)。
