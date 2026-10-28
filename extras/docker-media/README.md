# Docker 数据位于 TF 卡时


`configure-docker-media` 是本目录中的可选部署工具，不包含在 Debian 镜像中。
仅在设备安装 Docker 且需要将数据放在 TF 卡时，手动上传到
`/usr/local/sbin/configure-docker-media` 并设置可执行权限。
部署已有 Docker 时，先停止使用旧路径的容器、Docker 服务和 socket，再将原 TF 卡挂载到
`/mnt/media/<UUID>`，确认原 `docker` 数据目录存在，然后执行：

```bash
/usr/local/sbin/configure-docker-media configure <TF文件系统UUID>
```

该命令要求 Docker 已停止、卷为 ext4，且 `/var/lib/docker` 原本就是软链接。
它保留卡内数据，更新软链接，生成 UUID 对应的原生 `.mount` 单元和 Docker drop-in。
Docker 通过 BindsTo/After 严格依赖此挂载，并在启动前检查 UUID 和数据链接。
卡缺失或挂载失败时不会退回根盘上的空目录；挂载停止时 Docker 也会停止。
原生挂载单元使用 exec 权限，以支持 Docker overlay 存储，普通媒体卷仍默认 noexec。

`/etc/removable-media.mounts` 记录 `UUID 挂载单元名`，热插拔脚本对此 UUID 委托给
指定挂载单元，避免双重挂载；挂载单元也会请求启动 Docker。没有映射的 TF/U 盘
仍走通用自动挂载流程。不要在开机补扫中直接执行容器重建。

配置工具不会修改容器配置。容器的数据绑定和 Compose 项目目录应使用对应的
UUID 路径，并保留原镜像、网络、端口、环境变量和重启策略。
使用 `configure-docker-media` 生成与实际 UUID 匹配的 drop-in。
