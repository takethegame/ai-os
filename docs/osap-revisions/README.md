# OSAP 修订提案(A/B/C)——来自 AI OS L1 推理调度

> 状态:**设计提案,待 OSAP 维护者评审**。按 OSAP"设计文档先行"模式:本目录成文 → 评审 → 上游化到 OSAP 仓库 → 参考实现 → 一致性用例 → 规范文字。
> 来源:ai-os `docs/inference-scheduling.md`(M1 细化)与 `docs/memory-subsystem.md` 的依赖;**OSAP 仓库按维护者指示暂不动**,本文档先在本仓库评审。
> 更新时间:2026-11-30

| 编号 | 修订 | 类型 | wire 影响 |
|---|---|---|---|
| [A](A-capability-concurrency-quota.md) | 能力约束词表新增 `max_in_flight`/`max_parallel` | 信封字段(token 约束) | token schema 增两个可选整数;未知约束字段建议 fail closed |
| [B](B-inference-metering-event.md) | 审计事件类型新增 `inference.metered` | 审计事件类型 | KNOWN_TYPES(审计)增一类型;不带 `phase` |
| [C](C-stream-credit-backpressure.md) | 流 credit 背压(`stream.credit`) | 新消息类型 | KNOWN_TYPES 增一类型;反向(消费方→生产方) |

三项均可在**不破坏 0.1 语义**的前提下混合期共存(详见各自的兼容性节)。全部通过 OSAP 既有原语执行,不引入新的信任根或执行通道。
