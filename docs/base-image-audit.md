# 原始 Debian 镜像只读检查

> 历史记录：本文检查的是迁移前的 Debian 9 (stretch) 原始镜像。当前工程默认
> 制作 Debian 12 (bookworm) 基础镜像，见 `docs/from-packages.md`。

检查对象为原始 `rootfs.img`，不是后来注入 SDK 模块和 overlay 的镜像。
原文件已按要求删除；删除前保存了 `docs/original-packages.txt` 软件包版本清单。
SHA256：`bd33b5136e98cdc12a50c7d4a655a60a3c1f5d31007d01e346da60cb069dc5bb`。

2026-10-28 用 debugfs 只读检查确认：

- 系统为 Debian 9 stretch；软件包数据库记录 198 个已安装软件包，包含 systemd、udev、OpenSSH、ifupdown、ISC DHCP client、wget、nano 和 vim-tiny。
- `/etc/hostname` 为 `hi3798mv200`，`/etc/hosts` 添加了对应主机名。
- root 已设置密码，登录 shell 为 bash；检查过程不输出密码哈希。
- OpenSSH 设置 `PermitRootLogin yes`；`ssh.service` 已启用。
- 软件源指向 `archive.debian.org/debian` 的 stretch 和 `archive.debian.org/debian-security` 的 stretch/updates；组件为 main、contrib、non-free。
- `/etc/apt/apt.conf.d/99archive` 设置 `Acquire::Check-Valid-Until "false";`。
- `/etc/network/interfaces.d/eth0` 设置 `auto eth0` 和 DHCP。
- 自定义 `resize2fs.service` 和 `/usr/sbin/local-resize2fs.sh` 已存在并启用；这份原脚本包含针对非 eMMC 磁盘重建分区的逻辑。当前适配工程会用自己的受限扩容实现替换它。
- `/etc/update-motd.d/60-welcome` 已有板型、内存、IP、MAC 和海思温度显示，引用 `/proc/msp/pm_cpu`。
- `/etc/fstab` 尚无根分区条目。
- 存在 `/var/log/bootstrap.log`，内容包含软件包解包和安装记录；没有保留完整的镜像制作脚本，不能仅凭这些文件确定当时的全部制作命令。

结论：这是带少量板级配置的 Debian 基础系统，除主机名、账户、SSH 和软件源外，还包含 DHCP、首次扩容及登录信息显示。以后从软件仓库重建时，要复现这些配置，并继续应用本工程现有的 SDK 适配层。
