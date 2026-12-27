# Debian 12 / Hi3798MV200

从 Debian Bookworm 签名软件仓库制作 ARM64 基础系统，安装海思板级服务和
SDK 公共内核包，再生成 eMMC 分区刷机包与 USB/TF 通用镜像。

## 构建

```sh
bash build.sh --plan
bash build.sh -j 4 --outputs partitions disk
bash build.sh --reuse-sdk --outputs partitions disk
```

入口委托工作区 `scripts/build.py`，自动准备 SDK 和软件包基础系统。
只有基础系统的软件包安装调用 sudo；编译、适配和打包由普通用户执行。
宿主准备及单独制作基础镜像见 [from-packages.md](docs/from-packages.md)，
统一配置见 [工作区构建](https://github.com/wes-lin/histb-workspace/blob/main/docs/build.md)。

基础镜像默认为工作区 `artifacts/debian-base/bookworm-arm64.img`。
`configs/base/bookworm.json` 管理软件源、安装包、主机名、时区及默认账户配置。
自定义最终 root 密码可通过 `--debian-root-password-file` 指定；单独运行基础系统
或适配组件时使用各自的 `--root-password-file`，参数以 `--help` 为准。
当前配置中的开发默认 root 密码为 `debian`。

## 产物

工作区 `artifacts/images/debian/` 输出：

- `partitions/`：完整 eMMC 分区包，按其中 `emmc_partitions.xml` 刷写；
- `debian-mv200.img`：USB 和 TF 共用的整盘镜像；
- `manifest.json`、`SHA256SUMS`：实际容量、内核版本及校验值。

默认根文件系统容量由实际内容加余量推导，不固定为 512 MiB。
整盘镜像为 p1 FAT32 `HISTBBOOT`、p2 ext4 `SYSTEM`，按 UUID 挂载根分区。
首次启动通过公共 `histb-resize-root` 扩展根分区与文件系统到介质剩余容量；
该公共核心同时调用 `histb-system-switch restore`，从内部系统启动时恢复默认
USB → TF → eMMC bootargs 顺序。Android sparse 根镜像不是整盘镜像；零数据使用
显式 FILL，避免烧录后残留旧内容。

与 HisiELEC、EmuELEC 共用 SDK 公共打包器注入的 `/usr/sbin/histb-system-switch`
及两份 64 KiB bootargs 镜像（`/etc/histb-bootargs-auto.bin`、
`/etc/histb-bootargs-force-emmc.bin`）；Debian 适配层不重复安装这些共享文件。

6.12 内核、模块、固件、bootloader、启动参数及 Logo 显存保护来自同一个 SDK
公共包，版本为 `6.12.0-YYYYMMDD`。必须按版本和校验值成套更新，详见
[公共平台](https://github.com/wes-lin/HiSTBLinuxV100R005C00SPC060-6.12/blob/main/docs/common-platform.md)。

## 工程内容

- `scripts/make_base.py`：从软件仓库制作或扩展基础镜像。
- `scripts/adapt_debian_rootfs.py`：适配根文件系统，调用 SDK 打包后端。
- `scripts/slim_debian_data.py`：适配器导入的缓存/文档精简组件。
- `rootfs/`：按目标绝对路径安装的服务和配置模板。
- `extras/`：按需部署的工具，不自动写入镜像。
- `configs/hi3798mv200/`：旧 4.4 组件仍使用的板级模板。

低层组件保留 `--kernel-profile 4.4`；4.4 的内核、模块和启动文件不能与
6.12 公共包混用。正常系统构建使用顶层入口。

## 运行服务

模块加载由 `hisilicon-modules.service` 管理；根文件系统扩容由 `resize2fs.service`
调用 `local-resize2fs.sh`（保留历史入口名），实际执行公共核心
`/usr/sbin/histb-resize-root`，同时负责一次性系统切换的默认 bootargs 恢复。
6.12 RTL8188FU 设备使用公共包中的 `rtl8xxxu.ko` 和匹配固件，
不需要调用旧 4.4 驱动编译目标。

TF/USB 自动挂载由 `removable-media`、udev 规则及 systemd 服务提供：
根据 SD/USB 总线和文件系统识别介质，系统 eMMC 不接管；默认挂载在
`/mnt/media/<UUID>`，多分区分别处理，不自动格式化。
配置在 `/etc/removable-media.conf`，缺少相应文件系统工具时记录失败。
正常移除前先停止使用该卷，再停止对应 `removable-media@<设备名>.service`。

登录信息由 `rootfs/etc/update-motd.d/60-welcome` 提供，显示系统、存储、
网络和温度；板卡型号与启动器内嵌的 DDR reg 表列表由
`rootfs/usr/local/sbin/histb-welcome-info` 读取设备树 model 和 eMMC p1 的
fastboot 头部（默认 reg 位于 0x480，多 reg 列表指针位于 0x2FE0）。温度工具
优先读取 thermal/hwmon。Docker 的可选介质配置见
[extras/docker-media](extras/docker-media/README.md)。

## 校验

```sh
python3 -m unittest discover -s tests -v
# 在目标镜像目录核对：
sha256sum -c SHA256SUMS
```

上板后检查内核版本、模块、失败服务、网络和容量；离线检查不等于上板通过。
构建不会自动写设备。内核或 bootloader 更新需与目标板型、完整备份和恢复方式匹配。
