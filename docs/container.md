# 容器镜像与发布设计

当前提交仅发布设计资料。首版计划使用 src/weather_signal/ 放核心程序和 providers，接收器单独放在 adapters/bark/。根目录 Dockerfile 构建核心，Bark 适配器独立构建；tests/fixtures/ 存放虚构输入。运行示例统一放 deploy/，协议样例放 examples/。

核心使用固定版本 Python slim，内含 SQLite 和 IANA 时区数据。进程以非 root 身份运行，配置只读，SQLite 使用可写持久卷 /data。单实例启动时取得卷内进程锁；健康检查读取调度心跳。配置支持计算并记录的试运行模式。程序与真实地点、数据库、API 凭证分别交付。

[Compose 草案](../deploy/compose.example.yaml) 描述核心与可选 Bark 接收器。镜像变量待首版发布后填入。运行配置由部署者放在本地 config/，凭证放在 secrets/。启用 bark profile 时，核心的订阅地址可配置为 http://bark:8080/events；适配器在内部网络监听 8080。示例中核心没有 Bark 设备密钥。天气源密钥按所启用插件单独挂载。

首版流水线计划先跑插件契约、事件回放与 SQLite 恢复测试，再构建 linux/amd64 镜像。语义版本标签发布到 GHCR，并记录源码提交、架构及镜像摘要；生产优先按摘要拉取。支持其他架构前逐一验证。首次构建后公布下载体积、展开体积和实际运行内存。

升级前在线备份 SQLite 或停机一致性备份，并记录上一版镜像和数据库版本。迁移失败时配套恢复数据库及镜像。日志轮换建议每份 10 MiB、最多三份。
