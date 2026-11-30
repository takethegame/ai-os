# OSAP 修订提案 A:能力并发额度(`max_in_flight` / `max_parallel`)

> 状态:设计提案,待 OSAP 维护者评审;上游化路径见本目录 [README](README.md)。
> 来源:ai-os `docs/inference-scheduling.md` §4.1("并发额度即授权")。
> 更新时间:2026-11-30

---

## 1. 动机

能力 token 已约束"能用多少"(`max_uses`)、"花多少"(`budget`)、"传多远"(`depth`)、"给谁"(`audience`),但没有约束"**同时用多少**"。一个持有长时限 token 的调用方可以瞬间打满接收方的全部处理容量——这在 Agent 生态里是放大攻击面(无意或恶意),也是 ai-os 推理调度(L1)把并发额度做成**签发时授权**的前提:调度器的准入必须尊重签发时确定的并发上限,而不是运行时商量。

## 2. 现行文本(OSAP `standard.md`)

- §5 约束词表:`task_id`、`audience`、`subject`、`depth`、`max_uses`、`budget`、同意回执绑定、衰减/有效期;
- 衰减规则:`max_uses` ≤ 父 `max_uses`;
- 执行点二分(§5):**无状态可判定条件**(`audience`、`subject`、`task_id`、`depth`)Bus MUST 拒绝路由;**有状态条件**(撤销、`max_uses`、同意回执、预算)由接收方在执行前拒绝。

## 3. 提议文本(草案)

新增两个可选整数约束:

- `max_in_flight`:该 token 的**同一发送方在同一 `task_id` 下**的最大同时在途请求数;`≥ 1`;
- `max_parallel`:该 token 的**跨发送方跨任务**总并行执行上限;`≥ 1`;`max_parallel` ≥ `max_in_flight`(同 token)。

规则:

1. **执行点归属**:两者都是有状态条件(需要计数状态)——按 §5 的既有二分,**接收方在执行前强制**,Bus 不路由时判定。与撤销/预算同一执行点,不新增信任假设;
2. **衰减单调**:委派/衰减时 `max_in_flight(子) ≤ max_in_flight(父)`、`max_parallel(子) ≤ max_parallel(父)`——与 `max_uses ≤ 父` 同款;父未声明时,子 MUST NOT 声明比父已知上限更宽的值——父未声明任何并发上限时,子声明即视为衰减失败(`capability.attenuation_denied`);
3. **在途计数是运行时状态**:接收方按 token id 维护在途计数,请求完成(回执/失败/超时)即释放;**计数 MUST NOT 持久化**——在途本义是瞬态,重启清零是正确语义而非缺陷(与 `max_uses` 未计数是两个问题,不混淆);
4. **未知约束字段 fail closed**:验证方遇到**不认识的约束字段**时 MUST 拒绝(`POLICY_DENIED`,details 标注字段名)。理由:忽略一个限制性约束 = 打开签发方明确关上的门;拒绝是混合版本下的安全侧(签发方不应向不支持的部署签发带新约束的 token——签发前经 describe/welcome 的能力发现,与 P1 密钥发现同构);
5. 与 `RATE_LIMIT`(§7.11)的关系:并发额度是**每 token 的授权语义**,`RATE_LIMIT` 是 **Bus 的容量保护**——两层独立,前者超限回 `POLICY_DENIED`(授权类),后者回 `RATE_LIMIT`(容量类),错误码不混用。

## 4. wire 影响

- token 约束对象增两个可选整数字段;签名覆盖(约束在签名范围内,与既有约束同);
- 无新消息类型;无新错误码(`POLICY_DENIED` 复用,details 区分)。

## 5. 兼容性与混合版本

- 旧 token(无新字段)行为完全不变;
- 新 token 遇旧验证方:按规则 4 fail closed 拒绝——签发方应先确认接收方支持(经 `describe` 的能力 schema 或 welcome 特性位,实现细节留给部署);
- 与 P1 正交:约束字段在 token 里,token 在 P1 下处于加密内层,不受影响。

## 6. 一致性影响

实现期新增用例(先改本文档后改用例):并发超限拒绝(`POLICY_DENIED`)、请求完成释放额度、衰减单调(子 ≤ 父)、父未声明时子声明被拒、未知约束字段 fail closed、与 `RATE_LIMIT` 的错误码区分。

## 7. 开放问题

1. `max_parallel` 是否需要"接收方全局"维度(跨 token 的总并行)——倾向不做(接收方已有配额层管全局);
2. 超限响应携带 `retry_after` 的取值来源(接收方估计)——细节实现期定;
3. 与 `max_uses` 计数的实现协同( limitation #2 的落账义务是否同批解决)。
