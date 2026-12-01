# 插件与 Webhook 契约 v1（设计稿）

## 输入：天气数据源插件

计划由受信任的 Python 适配器实现统一接口。插件有稳定的 provider_id、接口版本和能力集合。配置显式启用插件并引用只读凭证文件。主流程只依赖以下操作和标准记录。

| 操作 | 输入 | 输出 |
| --- | --- | --- |
| describe | 插件配置 | 能力、上游组、覆盖范围、所需配置、署名及许可链接 |
| fetch | 地点、能力、目标时间窗、截止时间 | ForecastBatch 或 AlertBatch；能力不支持、限流、凭证无效和临时失败分别返回 |
| normalize（插件内部） | 提供方响应 | 稳定地点 ID、来源、上游组、获取与有效时间、可用的源更新时间、标准变量、单位、空间尺度、缺失和署名 |

公告记录额外提供发布机构、公告 ID、替代 ID 列表、事件类型、原等级、消息性质和可用的生效/结束时间。插件维护自己的字段映射；核心集中管理预算、调度、快照与规则。新插件用虚构 fixture 验证经纬顺序、单位、时区、缺失值、重复批次和异常响应。

## 输出：通用 Webhook

核心对每个启用的订阅地址 HTTP POST 一个 JSON 事件，Content-Type 为 application/json。事件携带 schema_version、event_id、location_id、event_type、severity、status、valid_from、expires_at、sources、title 和 body。时间为带时区的 RFC 3339 字符串。同一事件的重试复用 event_id，升级、解除使用新 event_id 并沿用 episode_id。示例见 [event.v1.json](../examples/event.v1.json)。

按订阅独立记录结果。2xx 表示接收器受理；超时、429、5xx 在有效期内重试，遵守 Retry-After。其他永久性错误标记待处理。每轮先核对事件是否过期或已被取代。回执丢失可能重复投递，接收方应持久去重。跨主机使用 HTTPS，可按订阅配置从文件加载的 Authorization 令牌。日志只记事件 ID、订阅代号、耗时和结果码。

## 可选接收器：Bark

Bark 适配器作为独立 Webhook 接收服务，接收 POST /events。Compose 中可通过内部服务名连接，无需在宿主机发布端口。设备密钥仅挂载给适配器。启用、停用或换成其他接收器均只改订阅配置。

适配器验证事件及订阅令牌，检查有效期，将通用重要度映射为 Bark 参数，再以 JSON POST /push。首次投递须等 Bark HTTP 成功且业务 code=200 后，保存 event_id 成功记录并回 2xx；重复的成功事件直接返回成功。临时下游错误回 503，永久配置错误回 4xx。进程在下游受理后、成功落盘前中断仍可能重复；可在受支持的 Bark 版本上复用 event_id 作为通知 id。核心的天气过期时间与 Bark 手机端归档 ttl 分别管理。

默认映射为 info → passive、notice → active、urgent → timeSensitive。critical 默认按 urgent 发送，部署者显式启用并在设备授权后才使用重要警告。官方预警的原始等级保留在正文中，映射由当地灾种定义配置。[Bark 教程](https://github.com/Finb/Bark/blob/master/docs/tutorial.md) · [Bark 参数](https://github.com/Finb/Bark/blob/master/docs/params.md)
