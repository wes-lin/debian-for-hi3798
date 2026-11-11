# Debian rootfs 的 Hi3798MV200/MV200M 适配

默认直接从 Debian 软件仓库创建基础系统。制作步骤见
[从软件包制作镜像](docs/from-packages.md)：先运行 `sudo bash make-base.sh`，
再运行 `bash build.sh` 生成 SDK 烧录包。

输入为 `~/histb/artifacts/debian-base/bookworm-arm64.img`：Debian 12、ARM64、systemd，
默认容量 500 MiB，由 `make-base.sh` 生成。旧 `rootfs.img` 已删除。
root 密码固定取 `configs/base/bookworm.json` 的 `root_password`（当前为 `debian`），
基础镜像和最终适配镜像都会写入该值；两个阶段都可用 `--root-password-file` 覆盖。
该字段是明文，公开仓库请先改掉。
适配默认使用 SDK 6.12 快照的内核和模块（`--kernel-profile 4.4` 可回退旧内核），
烧写文件系统为 512 MiB，启动后自动扩到剩余 eMMC。

本工程已从 SDK 迁到 `~/histb/debian-for-hi3798`，与 `emuelec-for-hi3798` 平级。
SDK 仅提供已构建的内核、模块、工具和板级镜像；Debian 的脚本和 overlay 在本工程维护。

## 目录组织

- `rootfs/`：默认写入镜像的静态文件，相对路径与镜像内的绝对路径对应。
  例如 `rootfs/etc/removable-media.conf` 安装到 `/etc/removable-media.conf`。
- `extras/`：按需手动部署的工具及说明，不参与默认镜像构建。
- `scripts/`：镜像适配、精简和可选 Wi-Fi 驱动构建脚本。
- `configs/hi3798mv200/`：Debian 自己的 bootargs 和分区模板，来自迁移前的 Debian 发布包。
- `build.sh`：默认生成 512 MiB 精简镜像的入口。
- `README.md`：构建、烧录及上板检查说明，也随烧录包输出。

构建入口仍为 `scripts/adapt_debian_rootfs.py`。脚本遍历 `rootfs/` 安装普通文件，
`usr/local/sbin/`、`usr/sbin/` 和 `etc/update-motd.d/` 下文件权限为 `0755`，其他文件为 `0644`，
目录为 `0755`，不依赖主机检出时的权限。静态树暂不支持符号链接；
服务启用链接统一由构建脚本中的 `links` 定义。
内核模块、模块索引、内核配置、System.map、适配清单及基于原镜像修改的
`fstab` 继续由构建脚本生成，不放入静态树。

## 生成

在本工程执行（主机需要 Python 3、e2fsprogs 和 kmod）：

```bash
HISTB_SDK_ROOT="$HOME/histb/HiSTBLinuxV100R005C00SPC060-6.12" \
HISTB_WORK_ROOT="$HOME/histb" \
bash ./build.sh
```

两项路径默认分别为本工程同级的 `HiSTBLinuxV100R005C00SPC060-6.12` 和本工程父目录。
6.12 默认读取 SDK 完整平台包：
`out/hi3798mv200_6.12/platform/bookworm/media-probe/kernel` 与
`platform/bookworm/kernel-candidate/`（内核、15 个媒体模块、3 个 GPU 模块、
xHCI 等内核模块及 RTL8188FU 固件）。先在 SDK 目录运行：

```bash
make -f Makefile.6.12
```

默认目标和 `kernel612`/`kernel612_fip` 都构建完整平台，版本为 `6.12.0-histb`。
`HISTB_612_KERNEL`、`HISTB_612_MODULES`、`HISTB_612_IMAGES` 可覆盖输入，
但必须提供完整配套产物；缺少 GPU/xHCI/固件会拒绝生成镜像。
需要旧内核时使用 `bash build.sh --kernel-profile 4.4`，它读取 4.4 内核构建目录。
提取树不存在时自动从基础镜像提取，SDK 的 `mkbootargs` 工具路径由脚本设置。

普通用户提取时可能看到 debugfs 的 chown 权限提示。提取目录用于查看和修改，
镜像生成通过复制原始 ext4 再注入适配文件，保留原文件的 UID/GID、权限及链接；
不需要 sudo、挂载或 chroot，也不会执行目标板二进制。
此脚本仅注入下面列出的适配内容，任意手工修改提取目录不会自动打进镜像。
修改驱动启动行为请编辑 `rootfs/` 下对应文件后重新运行适配脚本。

`--slim` 只清理 APT 下载和索引缓存、未使用的语言翻译、普通文档及 man/info
手册。保留中文、英文、C/POSIX，保留 `/usr/lib/locale` 的运行时 locale 数据、
版权/许可证文件及海思适配记录。已安装软件包和服务配置保持不变。
之后使用 apt 安装软件前需先运行 `apt update`；安装或升级软件可能重新生成
缓存、翻译和文档。需要未精简镜像时，直接运行
`python3 scripts/adapt_debian_rootfs.py --size-mib 512`。

输出：

- `$HISTB_WORK_ROOT/build/debian/rootfs-from-base/`：适配后的可查看文件树。
- `$HISTB_WORK_ROOT/build/debian/rootfs-adapted.img`：可用 debugfs 修改的 raw ext4。
- `$HISTB_WORK_ROOT/artifacts/debian/`：独立的 HiTool 烧录包和校验清单。

制作过程校验基础镜像未被修改，SDK 的 `emmc_image` 仅用于提供板级产物。
完整包在校验完成后替换 `artifacts/debian/`，失败时保留上次成功发布的目录。
目录中的 `SHA256SUMS` 可用 `sha256sum -c SHA256SUMS` 校验。

## 6.12 内核与无线

SDK 默认使用 `hi3798mv200-media-wifi.dtb`：包含已验证的 192 MiB
媒体池、Mali-450 节点，以及第三路 INNO USB2 PHY/xHCI。
使用内核 `rtl8xxxu` 驱动 RTL8188FU，不编译旧外置无线驱动。
默认先只启用该端口的 USB2 high-speed，未启用 SuperSpeed/SATA 复用变更。

SDK 打包目录包含：`hi_kernel.bin`、`uImage`、DTB、配置、
`modules/`（媒体）、`gpu/`、`in-tree/`、`firmware/`、源码差异和 SHA256 清单。
默认原生内核模块、媒体和 GPU 模块统一安装到 `/lib/modules/6.12.0-histb/`，
生成 depmod 索引；开机按依赖顺序加载媒体、GPU 和 xHCI。
大体积源码和构建输出继续留在 SDK 中，Debian 工程不依赖 HisiELEC 测试目录。

基础 rootfs 默认安装 `iw`、`wpasupplicant`、`wireless-regdb`、
`firmware-realtek`；额外将固定版本、校验后的 `rtl8188fufw.bin` 及其许可证注入镜像。
Bookworm 自带的 firmware-realtek 不含这个特定文件，因此两者都保留。
旧基础镜像没有无线工具时，适配器会明确报错，需要使用更新后的基础配置重建，
不能只重新执行适配脚本。现有基础文件不被自动覆盖，可另建：

```bash
sudo bash make-base.sh --output "$HOME/histb/artifacts/debian-base/bookworm-arm64-gpu-wifi.img"
bash build.sh --image "$HOME/histb/artifacts/debian-base/bookworm-arm64-gpu-wifi.img"
```

主机须使用有效的 Debian archive keyring，必要时通过 `--keyring` 指定已验证的密钥环。
构建始终校验仓库签名，不使用跳过认证的选项。
默认镜像提供网卡识别、扫描及连接工具，不包含任何私人 SSID/密码，
也不自动连接未知热点。热点凭据应在安装后写入权限为 0600 的 wpa_supplicant 配置。
实际无线接口名称用 `iw dev` 查询；不将测试板 MAC 地址硬编码进通用镜像。

本轮 SDK 默认完整包已成功构建，163 个模块与内核版本一致，
GPU/xHCI DT 节点及固件、整包校验通过。更新后的 Debian 依赖列表已通过
签名验证的软件包解析。当前主机无免密 sudo，尚未重新生成含新增依赖的完整基础镜像；
对旧基础镜像的适配已确认会明确拒绝，而不是输出缺少无线工具的成品。
板上运行验证来自同一驱动实现的 `6.12.0-hisielec-wifi`：识别、扫描、
WPA2 连接、DHCP、无线 DNS/HTTPS、两轮重连及短视频共存通过。
新生成的 `6.12.0-histb` 默认整包尚未刷板，不混写为已上板通过。

## 适配内容

- 4.4 配置按 `modules.order` 把本次 ARM64 内核模块装入
  `/lib/modules/4.4.35_hi3798mv2x/kernel/`；6.12 配置把 SDK 模块快照装入
  `/lib/modules/6.12.0-histb/kernel/drivers/histb612/`。两者都校验 ELF 架构和
  vermagic，并生成 `modules.dep` 等索引。
- `hisilicon-modules.service` 在 udev 启动及根文件系统重挂载后、sysinit 完成前，
  按 SDK 的运行时依赖顺序加载海思驱动。显示链上的必需模块失败时服务报错，
  其余模块失败会记录日志后继续。仅有 ELF 的 depends 列表不足以替代此顺序。
  `current-kernel.conf` 用 `/lib/modules/%v/kernel/drivers/common/hi_media.ko` 或
  `/lib/modules/%v/kernel/drivers/histb612/hi_media.ko` 作为触发条件，
  当前内核两种布局都没有模块时跳过服务。
- Debian 12 使用 usrmerge 布局（`/lib`、`/bin`、`/sbin` 为符号链接），适配脚本
  按 `usr/lib`、`usr/bin`、`usr/sbin` 写入模块与索引。
- 保留 Debian 的 systemd、udev、libc、DHCP 网络和账户设置；不复制 SDK 的
  BusyBox、旧 udev、动态库及系统级调优脚本。
- 网卡固定为 `eth0`：systemd 252 的 predictable naming 会把板载 GMAC 从
  `eth0` 改名为 `end0`，导致 `networking.service` 因找不到 `eth0` 而失败。
  `/etc/systemd/network/10-histb-eth0.link`（`10-` 前缀先于 `99-default.link`）
  显式指定 `Name=eth0`，不依赖 bootargs；`/etc/network/interfaces.d/eth0`
  使用 `allow-hotplug`，设备出现后再由 udev 触发 DHCP，避免启动时网卡
  尚未就绪导致服务报错。这三个网络文件只在 `rootfs/` 维护一份，基础阶段
  `make_base.py` 直接复制，基础镜像与适配镜像不会出现配置漂移。
- tty1 在海思服务运行后显示 HDMI 登录提示；额外启用 ttyAMA0 串口登录。
  HDMI 启用仍依赖配套内核的 fbcon 和 `console=tty0`。
- 添加 framebuffer 的 video 组权限；`/dev` 由内核 devtmpfs 和 Debian udev 管理。
- `/etc/fstab` 明确根分区 `/dev/mmcblk0p7`；启用适配后的首次启动扩容服务。
  实际逻辑只有一份 `/usr/sbin/histb-resize-root`，与 EmuELEC 共用：eMMC 上
  `-(rootfs)` 已让 p7 覆盖设备末尾，只需运行 `resize2fs`；TF 卡/USB 整盘镜像的
  MBR 末分区先由 `histb-mbr-grow` 扩到介质末尾并同步内核（BLKPG），再扩展 ext4。
  成功后记录当前布局，再次启动跳过；介质容量变化后会重新检查。任何工具缺失或
  布局无法识别都只记录日志并退出 0，不会中断启动。原 unit 备份到
  `/usr/share/doc/hisilicon/resize2fs.service.original`。
- 不混入旧的预编译 `fusion.ko`、`tntfs.ko`，也不安装 Docker 程序。
- 在 `/boot/` 保存本次内核配置及 System.map，适配清单保存在
  `/usr/share/doc/hisilicon/adaptation.json`。

## 烧录

用 **debian_image 中的** `emmc_partitions.xml`，配套刷入 `bootargs.bin`、
`hi_kernel.bin`、`rootfs_debian_512M.ext4`。XML 中 rootfs 的 512 MiB 长度用于
烧写小镜像；运行时分区由 bootargs 的 `blkdevparts` 决定：

```text
1M(boot),1M(bootargs),4M(baseparam),4M(pqparam),4M(logo),32M(kernel),-(rootfs)
```

rootfs 从 46 MiB 延伸到 eMMC 末尾，不再单独保留 others 分区。
启动后扩容服务将 512 MiB 文件系统扩到该分区大小，eMMC 路径无需 fdisk 或修改 MBR/GPT。
同一份 rootfs 也可写入 TF 卡/USB 整盘镜像：那里 p2 的 MBR 边界会先扩到介质末尾，
再扩展 ext4。8 GB 设备的实际容量由硬件报告，扣除前 46 MiB 后由根文件系统使用。

此布局会将原 others 区域用于 rootfs，启用前备份其中需要保留的数据。
必须刷入本目录新生成的 `bootargs.bin`；旧的 `512M(rootfs),-(others)` 参数
无法自动扩满 eMMC。

网卡命名由 rootfs 内的 `/etc/systemd/network/10-histb-eth0.link` 固定为 `eth0`，
不依赖 bootargs；网络修复只需刷新 `rootfs_debian_512M.ext4`。若同时替换了
`bootargs.bin`，请确认它仍使用本目录生成的文件，避免回退到旧分区布局。

本适配提供 framebuffer 内核日志和文本登录，不安装桌面或视频播放器。
HDMI 输出模式沿用 fastboot/baseparam 的显示初始化。

## 上板检查

```sh
uname -r
ip -br link
systemctl status networking.service
journalctl -b -u networking.service
systemctl status hisilicon-modules.service
systemctl status resize2fs.service
journalctl -b -u hisilicon-modules.service
lsmod
cat /sys/class/graphics/fb0/name
systemctl status getty@tty1.service serial-getty@ttyAMA0.service
df -h /
cat /proc/cgroups
```

离线检查不能验证实际 HDMI 握手或板载外设，仍需上板启动确认。

镜像中的全零块使用 sparse FILL 显式写零，不使用 DONT_CARE。
海思烧录实现会跳过 DONT_CARE 并保留旧分区内容，不能用它表示文件中的零数据。

Debian 网络：内核关闭 `CONFIG_ANDROID_PARANOID_NETWORK`，取消 Android GID 3003 限制。
默认网关和 DNS 保持原 Debian 配置。
在 SDK 根目录修改内核后执行 `source ./env.sh`、`make linux -j$(nproc)`。
生成的内核位于 `out/hi3798mv200/hi3798mv2dmo/image/emmc_image/hi_kernel.bin`，
此配置修改只需烧入新的内核，无需重新打包 rootfs 或修改 bootargs。
6.12 使用 SDK 的 `Makefile.6.12` 流程，最终快照位于
`out/hi3798mv200_6.12/final-boardtest/`（`hi_kernel.bin`、`uImage`、DTB 和 15 个模块），
内核版本为 `6.12.0-histb`，模块安装到 `/lib/modules/6.12.0-histb/`。

## TF 卡和 USB 存储自动挂载

适配脚本会安装 `removable-media`、配置文件、udev 规则和两个 systemd 服务，
启用 `removable-media-scan.service`。生成新镜像并烧写后生效；
修改模板不会自动更新正在运行的设备。

- 开机补扫已存在的设备；运行中由 udev 的 add/change 事件触发设备实例服务。
- TF 根据 sysfs 的 SD 类型识别，USB 根据 udev 的总线类型识别。系统 eMMC 不匹配。
- 仅挂载存在文件系统的设备，多分区分别挂载；整盘格式也支持，但有分区时跳过整盘。
- 默认目录 `/mnt/media/<文件系统UUID>`，不依赖 mmcblk/sd 编号和插入顺序。
  无 UUID 时使用设备序列号/物理路径与分区号的摘要；UUID 冲突时追加设备摘要。
  无 UUID 的介质在更换接口或缺少序列号时可能改变路径。
- 已有挂载不会重复接管；目的目录非空或为符号链接时拒绝覆盖。
- 各实例通过锁串行执行。挂载失败最多尝试三次，并记录到 journal，不阻塞系统启动。
- 服务绑定设备生命周期；拔出时卸载，设备已经移除且普通卸载失败时才使用延迟卸载。
  写入中直接拔出仍可能损坏数据。正常弹出应先关闭播放器等使用者，再执行
  `systemctl stop removable-media@<设备名>.service`，确认成功后拔出。
- 不自动格式化或修复文件系统。挂载默认读写，并使用 nosuid,nodev,noexec,noatime。

根文件系统只需已有的 Bash、udev 和 util-linux/coreutils，不引入 Python。
FAT32、ext2/3/4 可直接使用。默认基础系统没有 exFAT、NTFS 用户态工具，
要支持这两种格式，应先在 Debian 根系统中安装 `exfat-fuse exfat-utils ntfs-3g`，
并将安装后的根系统作为新的适配输入；适配脚本不会从主机或运行设备复制动态库。
缺少工具时对应卷会报明确错误，其他卷正常挂载。
`adaptation.json` 中记录镜像内是否含有对应挂载工具。

配置 `/etc/removable-media.conf` 可调整根目录、文件系统白名单、只读模式，以及
FAT/exFAT/NTFS 的 UID/GID/umask。此文件由 root 加载，必须仅 root 可写；
ext 系列保留盘内的所有者和权限。修改后需要卸载并重新挂载对应设备。

此适配不会修改播放器数据库或搬动卡内文件。

检查命令：

```bash
lsblk -f
systemctl status removable-media-scan.service
systemctl status 'removable-media@*.service'
journalctl -u 'removable-media@*' -b
findmnt -r | grep /mnt/media/
# 为部署规则前已经插入的设备重新补扫：
systemctl restart removable-media-scan.service
```

### Docker 数据位于 TF 卡时

可选工具和部署说明见 [extras/docker-media/](extras/docker-media/README.md)，不默认写入镜像。

## 登录 Logo 和欢迎信息

- `rootfs/etc/banner.txt`：Debian ASCII 字符 Logo。
- `rootfs/etc/update-motd.d/60-welcome`：以黄色显示 Logo，并输出板卡、CPU、系统版本、
  存储、内存、运行时间、eth0 的 IP/MAC 和温度。
  温度通过 `/usr/local/sbin/hisilicon-temperature` 优先读取 thermal/hwmon，
  兼容 4.4 的 `/proc/msp/pm_cpu`；无可用传感器时显示 N/A。
  6.12 使用 `CONFIG_SENSORS_HI3798MV200` 提供的 `hi3798mv200` hwmon 接口，
  读取 SDK 对应的 MV200 校准值及温度公式，不接管调频或温控策略。

内核信息沿用原始 Debian 的 `/etc/update-motd.d/10-uname`，不在模板中重复维护。
登录时由 Debian 现有的 PAM MOTD 配置调用。适配脚本自动将这些文件写入镜像，
并将 `update-motd.d/` 下的脚本安装为 `0755`。修改后重新生成镜像并烧写，
或手动将文件部署到设备上的相同路径。

这些文件保留现有 rootfs 的内容；设备信息依赖海思 `/proc` 节点、eMMC 布局和 eth0，
不同硬件或接口名称可能需要调整 `60-welcome`。

## RTL8188FTV USB Wi-Fi（可选）

板载 USB ID 为 `0bda:f179` 时，可使用 SDK 自带 RTL8188FU 驱动。
该选项仅支持 4.4 内核配置；6.12 SDK 快照没有对应的驱动编译目标。
在完成前述内核构建和 rootfs 提取后，执行：

```bash
bash ./build.sh --with-rtl8188fu
```

此选项调用 SDK 的 `rtl8188fu.mak`，在临时目录中编译原驱动源码，
使用当前 ARM64 内核构建产物，不修改 SDK 的 Wi-Fi 总开关或原驱动目录。
内核需已构建 `CONFIG_CFG80211=m`。驱动经 ARM64/vermagic 校验后安装到
`/lib/modules/4.4.35_hi3798mv2x/kernel/drivers/net/wireless/rtl8188fu/rtl8188fu.ko`，
与现有模块一起生成依赖和 USB alias 索引，并记录到适配清单。
启动或插入设备时，Debian udev 根据 USB ID 自动加载驱动及 cfg80211 依赖。
省略该选项不会额外安装此驱动。

也可在 SDK 根目录独立编译：

```sh
source ./env.sh
make rtl8188fu -j8
```

模块位于 SDK 的 `out/hi3798mv200/hi3798mv2dmo/obj64/optional/rtl8188fu/rtl8188fu.ko`。
可用 `RTL8188FU_BUILD_DIR=/绝对路径/输出目录` 指定独立目录；编译规则由 SDK 维护。

烧写新镜像后检查：

```sh
lsmod | grep -E 'rtl8188fu|cfg80211'
# 如未自动加载，手动加载并检查日志：
modprobe rtl8188fu
dmesg | tail -n 80
ip link
ip link set wlan0 up
iw dev wlan0 scan
```

接口名以 `ip link` 为准，扫描命令需要设备装有 `iw`。
此步骤仅安装驱动；连接热点和 DHCP 需通过 Debian 的网络配置另行设置。
该驱动已通过 ARM64 编译，仍需设备验证加载、扫描及连接。

## 播放器的系统依赖和 ALSA 输出

基础 Debian 镜像不包含完整播放器插件。安装 qt-player 后需要安装
`gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good
 gstreamer1.0-plugins-bad gstreamer1.0-alsa gstreamer1.0-libav`。
缺少这些运行时插件，即使播放器私有 ELF 依赖检查通过，也可能立即播放失败。

4.4 配置在 SDK 启用 `CFG_HI_SND_ALSA_AO_SUPPORT=y` 时，适配脚本选用单独构建的
`obj64/source/msp/drv/aiao/aiao_v1_1/hi_aiao.ko`，检查其包含 `AO_ALSA_ModInit`，
再沿用原有架构和 vermagic 校验。内核构建目录中较早生成的同名模块可能不包含 ALSA。
6.12 配置直接使用 SDK 模块快照中的 `hi_aiao.ko`，该快照在构建时已启用 ALSA 输出。
启动后 `cat /proc/asound/cards` 应显示 `HISI-AIAO`，仅出现 USB 遥控器录音声卡不足以播放声音。

TF/USB 启动镜像统一使用 p1 FAT32 卷标 `HISTBBOOT`、p2 ext4 卷标 `SYSTEM`。基础及适配后的 ext4 根文件系统也使用 `SYSTEM`；从旧基础镜像适配时会重新设置卷标。
