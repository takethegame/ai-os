# OSAP 修订提案 B:推理记账审计事件(`inference.metered`)

> 状态:**已上游化**(2026-11-30,OSAP commit `eaace5c`——C7-09/C7-10、schema、§10.5 中英规范化)。上游化时的字段裁定:`consent_ref` 改用既有字段 `consent_receipt_id`(同一语义,不增词表)。
> 来源:ai-os `docs/inference-scheduling.md` §5/§6(wire 零变更核对、预算与记账)。
> 更新时间:2026-11-30

---

## 1. 动机

"没有记账就没有预算。"OSAP 任务树有 `budget` 声明,审计账本有完整的事件类型族——但**推理消费本身没有事件类型**:一次任务花了多少 token、用了哪个模型、多贵、多久,无处落账。ai-os 推理调度(L1)的预算检查(执行前强制)与聚合记账(派生、可重建)都需要这个事件作为权威数据源。

## 2. 现行文本(OSAP `standard.md` §10.5)

- 审计事件类型表(28 种):从 `agent.registered` 到 `error`,覆盖注册/能力/发现/任务/上下文/同意/副作用/出口——**无推理/消费类事件**;
- `phase` 规则:`phase` 只用于 `effect.*` 事件(`effect.intent` 带 `phase=intent`,`effect.executed` 带 `phase=outcome`),其他事件 MUST NOT 带 `phase`;
- AI8:不可逆副作用执行前 MUST 写 `effect.intent`。

## 3. 提议文本(草案)

### 3.1 新事件类型 `inference.metered`

每次模型推理完成后,由**执行推理的一方**(持有模型访问的 Agent/服务)写一条:

```json
{
  "type": "inference.metered",
  "trace_id": "…", "task_id": "…",
  "data": {
    "model": "base/local/<model-id 或匿名档位>",
    "tokens_in": 1234, "tokens_out": 567,
    "duration_ms": 890,
    "cost": { "unit": "…", "amount": "…" },
    "consent_ref": "…"
  }
}
```

- `model`、`tokens_in`、`tokens_out`、`duration_ms` MUST;`cost` MAY(单位与费率是部署配置,不是协议对象);云端路由时 `consent_ref` MUST 链接放行的同意回执;
- **MUST NOT 带 `phase`**(与 `effect.*` 的规则正交,phase 规则文字不变);
- **MUST NOT 包含提示词、响应内容或任何 payload 衍生文本**——只有计数。这一条使记账事件天然兼容 P1(内层加密消息的消费照样可记账:记账方是执行方自己)与脱敏规则;
- 事件按用户进 per-user 审计分区(既有语义自动适用)。

### 3.2 与 AI8 的关系(不冲突)

推理本身不是副作用;**记账事件是事后记录**。副作用防线不变:推理结果要产生外部作用,仍走 `effect.intent`(执行前)→ `effect.executed` 的既有链条。预算的**检查**是执行前的另一个强制点(调度器侧,用聚合余额),与记账(事后落账)是两个动作——检查在先,落账在后,闭环成立。

### 3.3 聚合是派生数据

日/周/全局的预算聚合**不进审计链**——审计是逐事件权威,聚合是派生数据(存 OS 记忆 L3 `scheduling` scope,ai-os ADR-0001/0003),可从链重放重建。审计链保持"只追加、单写者、无聚合节点"的简单性。

### 3.4 备选方案(已考虑并否决)

在既有事件(如 `capability.exercised`)上加通用 `cost` 字段:少一个类型,但把消费语义混进授权事件、且非推理类调用也会带噪音字段。独立类型可过滤、可独立演进,形状干净。

## 4. wire 影响

- 审计事件类型表(§10.5)增一类型;KNOWN_TYPES(审计侧)同步;
- 无新信封类型,无新错误码。

## 5. 兼容性

- 旧验证方对未知审计事件类型:审计验证按事件类型表校验——**未知类型的处理需要明确**:建议与修订 A 同款 fail closed(链验证拒绝未知类型,避免"写了但不校验"的旁路);混合期由部署统一升级审计读写两端(审计是单写者本地服务,无跨版本互操作问题——比 token 场景简单);
- P1/脱敏:事件只有计数,天然兼容。

## 6. 一致性影响

实现期新增用例:`inference.metered` 链接入与验证、缺字段拒绝、带 payload 内容拒绝(脱敏断言)、`phase` 携带拒绝、云端路由缺 `consent_ref` 拒绝、从链重放重建聚合与直接聚合一致。

## 7. 开放问题

1. `cost` 的单位/精度是否需要建议(微支付/配额对账是生态位,协议不定义费率);
2. 流式推理的记账时机(每 chunk 还是按流 close 聚合)——倾向 close 聚合一条(与流 credit 提案 C 交互);
3. 事件是否需要 `request_id` 链接具体的 `message.id`(细粒度对账)——倾向 MUST(代价小)。
