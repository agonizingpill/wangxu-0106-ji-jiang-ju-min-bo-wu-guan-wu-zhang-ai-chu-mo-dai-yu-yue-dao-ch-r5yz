# 迹讲 · 居民博物馆无障碍触摸袋预约到场预估

柳纹居民博物馆有四只可借浮雕触摸袋。窗口到点后纸质取袋凭据常在后台延迟录入，早关账会把有领取的人算未到，清洗不足的袋也曾被留在提醒队列。本服务按场地保存袋号、室内预约、时窗、实际领取与入账的两种时间，等证据期结束后封存到场分类，再据已有成熟日期预测下一窗。只使用合成卡号和不可联系的模拟路由别名。

| 身份 | 工序 |
|---|---|
| admin | 建预约窗，签成熟归因和可导出的提醒名单 |
| operator | 建持卡同意、验袋、预约、储存实际发生凭据，冻结候选提醒 |
| viewer | 看袋库存、公开预约窗、模型回执和成熟账 |

1. 柳纹柜台点齐 RELIEF-01 六件，准备 WILLOW-30000。
2. VISITOR-A 与 C 自选提醒，B 不选；三人分别预约实体袋。
3. 根据同馆成熟工作日算领取分布，核对当班人员安排预案。
4. 冻结 A 和 C 的提醒资格，C 临时撤回后在导出时剔除。
5. 到当日相对时钟 30120，A 确实来到柜台，录证员到 34020 才入账。
6. 时窗期间 C 袋配件不足而持留，B 到延迟期结束仍无领取证据。
7. 36500 封存，得到实际一领、一未到、一经馆方持留排除，再考察预测误差。

## 启动与验证

```sh
python3 -m app demo
python3 -m unittest discover -s tests -q
python3 -m app seed
python3 -m app call kit-inventory --role viewer --body '{"site":"WILLOW-MUSEUM"}'
cp .env.example .env
docker compose up -d --build --wait
```

通过 `POST /session` 使用 `role`、`password` 获取令牌。演示分别为 `admin-demo`、`operator-demo`、`viewer-demo`。 `POST /commands/<command>` 执行业务， `/health` 查健康。 `python3 -m app commands --role admin` 列出可用操作。

Python 3.11.2 标准库与 SQLite 记实体状态、锁与事务。阅读 [实际到场归因](docs/tactile-attribution.md)、[分布与扩容](docs/redemption-math.md)、[提醒凭据](docs/entitlement-flow.md)、[定向提醒增益](docs/targeted-reminders.md)。MIT License。
