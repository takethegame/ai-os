# 服务身份与长寿命授权(实例绑定 token 的运营边界)

> 状态:**已裁定并实现**(2026-11-30):采用 B(重启后按同一回执/封顶重签),审计用 `capability.exercised` + `extensions.reissued_from`,先做单活跃实例。实现:`impl/triggers/reissue.py` + `TriggerRegistry.rebind/retire`;测试 `test_bus_composition.py` 的 `ReissueTests`。触发自 `capability-surface.md` 的开放问题 3:能力 token 的 `audience` 是含不可预测实例 id 的 Agent 名,而触发器是长寿命自动化——服务重启后旧 token 失效。
> 关联:OSAP `standard.md` §4.2(命名)、§4.3(公钥绑定)、§4.5(轮换)、§5.4(绑定校验)、C1-05(轮换策略);本仓库 `triggers.md`(预授权)、`capability-surface.md`(能力面)。

## 1. 问题

- `agent://<app-id>/<agent-name>#<instance-id>`,`<instance-id>` 启动时生成且 MUST 不可预测(§4.2);
- token 的 `audience` 单值绑定接收方,§5.4 在路由前校验;实例 id 变 → token 不再匹配;
- 触发器把"用户同意过的自动化"存成**一个预授权 token 的引用**(`token_id`);OS 服务重启(更新、崩溃恢复)后该 token 失效,自动化停在 `retries_exhausted`,直到用户重新同意。

这不是 bug:实例 id 的不可预测性是防预注册/防冒名的性质。问题是**把"用户的预授权"与"某一次进程实例"绑死了**。

## 2. 约束

1. **fail closed**:拿不到有效 token 时不得执行(现状已满足);
2. **不削弱不可预测性**:不得复用/预测实例 id;
3. **优先零 wire**:能不动物理格式就不动;
4. **可解释**:用户应知道"自动化因服务更新暂停了",而不是静默失败;
5. **多实例**:同一服务多实例时,一次 firing 只需一个实例执行,但 token 只能指向一个 audience。

## 3. 选项

| 选项 | 做法 | 代价 | 判定 |
|---|---|---|---|
| A. 重启后重新同意 | 现状:token 失效 → 触发器终态,用户重新创建 | 最简单;但夜间更新会让"每天 9 点"类自动化静默死亡 | 不可接受为默认 |
| B. **重启后按同一封顶重签** | registry 保留**同意回执引用 + 签发形态**(上限/模板/条件摘要);服务重启时 CA 以同一回执、同一封顶为**新实例**签新 token,registry 原子换绑 `token_id`;旧 token 撤销 | 需要 CA 在启动时可用;重签是本地动作,零 wire;撤销仍按 cap_id 级联 | **推荐** |
| C. 稳定服务 audience | OSAP 修订:允许 `agent://system/<service>`(无实例)作 audience,Bus 解析到当前实例 | 动 §4.2/§5.4 语义 + 新一致性用例;削弱"audience = 具体接收者"的直观 | 备选,留待 B 的运营数据 |
| D. audience 改为能力 URI | token 绑 `cap://os/...` 而非 Agent | 更大的 wire 变更;失去"谁执行"的绑定 | 否决 |

## 4. 推荐:B(重签),其不变量

**预授权 = 同意回执 + 签发形态;token 是它的短暂投影。** 由此:

- registry 的 `token_id` 是"当前投影"的引用,不是授权本身;
- 重签 MUST 逐字段复现原封顶(上限、TTL 剩余、资源、audience 换成新实例),CA 的衰减规则照常;
- 重签 MUST 先撤销旧 cap_id,再签发新 cap_id;审计以 `trigger_id` 串联两代 token;
- 若回执已过期/被撤销 → 不重签,触发器终态(与 A 相同,但只在授权真的失效时);
- 重签失败(CA 不可用)→ 保持暂停并记审计;下一次事件到来时重试,不做无 token 执行。

## 5. 实现落点(已落地)

1. `TriggerRegistry.create` 记录 `consent_receipt_id`(现在只验证不保存——重签需要它);
2. 新增 `rebind(trigger_id, new_token_id)`(原子换绑 + 审计 `capability.attenuated`? 或专用扩展字段;不新增事件类型);
3. 服务启动时由 OS 的 CA 编排重签;registry 不自己签 token(职责分离不变)。

## 6. 多实例(未裁定)

多实例下"重签给哪个实例"取决于 OSAP 的多实例 Bus 提案(0.2 设计)。在它落地前,B 的默认是**单活跃实例**:服务重启 = 新实例,重签;多实例路由不在本提案范围。

## 7. 裁定(2026-11-30)

1. **采用 B** 作为默认策略;A 保留为无 CA 部署的降级(触发器在重启后终态,需重新同意);
2. 重签审计用 **`capability.exercised` + `extensions.reissued_from`/`reissued_to`**——零 wire,不新增事件类型;
3. **先做单活跃实例的 B**;多实例路由等 OSAP 多实例提案(§6)。

实现落点已落地:

- `TriggerRegistry.create` 保存 `consent_receipt_id`(回执引用);
- `TriggerRegistry.rebind(trigger_id, new_token_id)` 原子换绑 + 审计;同 token 幂等,不重复记账;
- `TriggerRegistry.retire(trigger_id, reason)` 终态化(回执失效/父已撤销/token 过期);
- `reissue_for_restart(registry, authority, audience=…, sign=…)` 在 CA 侧编排:逐触发器克隆旧 token → 换 audience/实例、**不延长 `exp`**、保留父链 → 撤销旧 cap → 签发新 cap → 换绑。新 token 挂在**旧 token 的父**上,所以撤销级联不会击中替代者。
