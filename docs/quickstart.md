# 运行首版

需要 Docker Compose，或本机 Python 3.11+ 与 IANA 时区数据。Linux 容器使用系统时区数据库；在缺少时区数据库的 Windows Python 环境安装 tzdata。命令在仓库根目录执行。

```sh
mkdir -p deploy/config deploy/secrets/core deploy/secrets/bark
cp examples/core.toml deploy/config/core.toml
docker compose -f deploy/compose.example.yaml build core
docker compose -f deploy/compose.example.yaml run --rm core check
docker compose -f deploy/compose.example.yaml up -d core
```

示例为赤道上的虚构地点，启用 GFS、ICON（Open-Meteo）和 MET Norway Locationforecast 三组。短时变化每小时按有效组的三分之二判断，至少两组，缺字段弃权；保留 trend_provider 的旧配置沿用单源短时规则。MET 数据按 CC BY 4.0 署名 Meteorologisk institutt。[数据说明](https://api.met.no/doc/locationforecast/datamodel)dry_run 默认为 true，正常查询和落库，保持通知静默。部署时修改只读配置中的经纬度（WGS84）、IANA 时区和稳定地点 ID，重启容器。每个实例管理一个地点。使用 Open-Meteo 前核对其个人非商业免费条件。

## 选择来源

支持 met_norway、open_meteo、qweather_daily、qweather_alert、qweather_minute 和 caiyun_daily。配置见 examples/core.toml。和风使用账户 API Host 和 API Key 文件；分钟降雨和预警分别设置 interval_seconds = 900。彩云使用 daily_only = true，仅在明日评估时查询，一次失败后可在当小时内补查一次。每个来源可设置 monthly_limit，计数含失败请求，共用账户时应分配各源额度并给其他应用留量。彩云需在该 provider 配置内另填经核对的 longitude 和 latitude（中国大陆按所用 API 的坐标要求），并指定 key_file。已知共享上游的来源填写相同 group。

## 启用通知

先开启一个订阅。自有 Webhook 使用 [[webhooks]] 配置 id、url 和可选 token_file。跨主机使用 HTTPS。启用 Bark 时，把同一个随机订阅令牌分别放进 deploy/secrets/core/webhook_token 和 deploy/secrets/bark/webhook_token，将设备 key 放进 deploy/secrets/bark/bark_device_key。容器用户 UID 65532 需要有只读权限。取消示例中 phone 订阅的注释，改 dry_run = false，然后执行：

```sh
docker compose -f deploy/compose.example.yaml --profile bark up -d --build
```

启动与配置检查不会主动发送测试消息。事件交给订阅者后按渠道独立重试；启用通知前的试运行事件仅供复盘。部署者只需配置实际采用的插件。

## 查看判断和录入实况

```sh
docker compose -f deploy/compose.example.yaml exec core python -m weather_signal inspect 2030-01-02
docker compose -f deploy/compose.example.yaml exec core python -m weather_signal feedback 2030-01-02 rain
```

日期为地点的当地目标日。确认全天无雨可使用 dry-all-day。只有部分时段无雨时先保留未知。相同反馈重复录入不重复计分，更正会保留变更历史，后续评估重新计算权重。inspect 返回 null 表示没有当日预测记录。数据库在 core-data 卷，备份应使用 SQLite 在线备份或先停止服务。

## 开发与测试

```sh
python -m unittest discover -s tests -v
python -m weather_signal --config examples/core.toml check
python -m weather_signal --config examples/core.toml --db ./local.sqlite once
```

单元与集成测试使用模拟预报和临时 SQLite，不需要账户。once 使用配置中的真实天气 API。规则初值写在 weather_signal/rules.py 和 engine.py；当前版本可通过配置调整采集频率、来源组、预算、地点和评估时点。已实现的 CLI 接收结构化实况；自然语言对话导入由调用方接入。可从源码构建，或从 GitHub Releases 下载版本化镜像归档。
