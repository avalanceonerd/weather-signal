# Weather Signal

Weather Signal 是一个面向自托管用户的天气异常提醒项目。它为固定地点保存多个来源的预报，判断降雨、降温和阵风是否值得提醒，并通过 Webhook 把事件送到使用者选择的服务。天气平稳时也会留下当天的判断，方便事后核对漏报和误报。

**首个可运行版本。** 核心与可选 Bark 接收器均可从源码构建。示例使用虚构地点、无需凭证并默认只记录。安装、配置、本地反馈和测试步骤见[快速开始](docs/quickstart.md)。

## 数据怎样流动

```text
天气数据源插件 → 标准化预报或官方公告 → 规则与多源判断 → SQLite 事件队列
                                                        ↓
                                              HTTP POST Webhook
                                                ├─ 自定义接收服务
                                                └─ 可选 Bark 适配器 → Bark
```

例如，三个不同上游中仅一个预报明日有雨时，默认保存分歧并静默；两组支持且达到配置的权重门槛时，生成一次降雨事件。发布机构的官方预警独立处理。使用者可录入实际天气，比较各源在当地的历史表现。

## 从哪里开始

| 目标 | 入口 |
| --- | --- |
| 了解调度、默认阈值、反馈评分和数据保留 | [系统设计](docs/design.md) |
| 添加一个天气来源，或给聊天机器人、手机等编写接收器 | [插件与 Webhook 契约](docs/plugins.md) |
| 查看接收器将收到的字段 | [虚构的事件样例](examples/event.v1.json) |
| 规划 Docker 部署和版本升级 | [镜像与部署约定](docs/container.md) · [Compose 示例](deploy/compose.example.yaml) |

Python 核心和 SQLite 设计为一个容器。使用自有 Webhook 服务时只需核心；选用 Bark 时再启动适配器。提供方凭证、地点和通知地址由各部署自行配置。参与迭代可先在 issue 说明数据源覆盖范围、字段定义、授权方式和可回放的虚构样例。

## 版本与镜像

[GitHub Releases](https://github.com/avalanceonerd/weather-signal/releases) 提供 Linux/amd64 核心镜像和可选 Bark 接收器的压缩归档、校验文件与镜像摘要。下载归档后可运行 docker load -i 文件名，或用 GHCR 按版本拉取：

```sh
docker pull ghcr.io/avalanceonerd/weather-signal:0.1.0
docker pull ghcr.io/avalanceonerd/weather-signal-bark:0.1.0
```

维护者按语义化版本更新 VERSION，在测试通过的提交打相应 vX.Y.Z 标签。发布工作流校验标签、运行测试、构建并发布两个同版本镜像。修订使用新版本号；精确复现使用 Release 中的镜像摘要。
