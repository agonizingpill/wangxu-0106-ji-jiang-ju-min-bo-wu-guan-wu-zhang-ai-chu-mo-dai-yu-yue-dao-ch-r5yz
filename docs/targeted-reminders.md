# 定向提醒增益

每窗提醒名额有限。服务只在已同意提醒、卡仍有效且实体袋可借的预约里挑选，并把分层、抽签对照和名额占用放在同一事务里一次落定。

## 分层与增益依据

候选按「同馆、同日型（workday/weekend）、本卡未到史」分层。未到次数只取**已关账**成熟账里 `missed` 的预约；馆方持留或观众撤回的个案被排除，不计入未到史。未到史分为三带：`zero`（0 次）、`one`（1 次）、`many`（2 次及以上）。

增益只使用已封存（`sealed`）的抽签对照账：历史批次里被实际联系的成员计 treatment，保留的不联系对照计 control，分别汇总实际领取率，增益为 treatment 领取率减 control 领取率。证据按以下阈值判定：

| evidence_basis | 条件 | 处置 |
|---|---|---|
| `positive_uplift` | 两组各 ≥3、合计 ≥8，且增益严格为正 | 进入定向优先顺位 |
| `no_uplift` | 样本充足但增益 ≤0 | 只做抽签 |
| `insufficient_control` | 对照组不足 3 | 只做抽签 |
| `insufficient_stratum` | 治疗组不足 3 或合计不足 8，或无历史 | 只做抽签 |

缺组的类别不会被猜成有效，一律退回确定性抽签（`sha256(campaign:booking)` 排序，可复算）。

## 名额与抽签对照

每个分层先按 `reserve_fraction`（大于 0、不超过 0.5）抽出成员保留为 `control`，单层只剩一人时无法保留对照。剩余成员里，正增益分层的 treatment 按增益降序、再按抽签序排成优先队列；其余成员按抽签序接在队尾。队列前 `slots` 个占用提醒名额（`selected`），对照成员永不占提醒名额，超出名额者记为 `unselected`。

## 重叠窗与并发

一张卡若已在与目标窗时间重叠的活动批次中处于 `selected`、`suppressed` 或 `control`，新批次会拒绝该卡并在 `excluded_bookings` 里给出原因和已有批次号；非重叠窗不受影响。分组、分层和占名额在单条 `BEGIN IMMEDIATE` 事务内完成，并发建批只有一个成功，失败方重试不会重复占名额。带 `Idempotency-Key` 的重试返回同一结果且不产生重复成员行。

## 撤回同意与关账评估

`stop-target-reminder` 把选中成员置为 `suppressed` 并记录 `opted_out`，推荐顺位随即剔除该成员、停止发单，但成员保留原 `assignment`（treatment/lottery/control）。窗口关账后 `evaluate-target-campaign` 按**原组**对比实际领取率：treatment 与 lottery 合并为 contacted 组，control 单列，撤回成员仍计入分母并单独计数。批次评估后置为 `closed`，不可重复评估。

## 接口

| 命令 | 角色 | 说明 |
|---|---|---|
| `build-target-campaign` | admin/operator | 建批、分层、留对照、占名额，一次事务落定 |
| `stop-target-reminder` | admin/operator | 撤回同意，停发但保留原组 |
| `evaluate-target-campaign` | admin/operator | 关账后按原组比实际领取率 |
| `target-campaign-plan` | 全部 | 推荐顺位与增益依据；viewer 不含路由别名 |
| `target-uplift-evidence` | 全部 | 实时汇总已关账账的分层增益与样本量 |

建批须在开窗前至少十分钟。`target-campaign-plan` 的 `ranking` 给出 `priority_rank`、`assignment`、`evidence_basis`、`estimated_uplift`；staff 另见 `routing_alias` 与 `deliver_now`。
