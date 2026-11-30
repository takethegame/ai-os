# OSAP 修订提案(A/B/C)——来自 AI OS L1 推理调度

> 状态:**设计提案,待 OSAP 维护者评审**。按 OSAP"设计文档先行"模式:本目录成文 → 评审 → 上游化到 OSAP 仓库 → 参考实现 → 一致性用例 → 规范文字。
> 来源:ai-os `docs/inference-scheduling.md`(M1 细化)与 `docs/memory-subsystem.md` 的依赖;**OSAP 仓库按维护者指示暂不动**,本文档先在本仓库评审。
> 更新时间:2026-11-30

| 编号 | 修订 | 类型 | wire 影响 |
|---|---|---|---|
| [A](A-capability-concurrency-quota.md) | 能力约束词表新增 `max_in_flight`/`max_parallel` | 信封字段(token 约束) | **✅ 已上游化**(2026-11-30,OSAP commit `b61ea2c`):schema 白名单 fail closed、衰减单调 + 父未声明即拒绝、C3-13(77 例 73 pass);`impl/scheduler/admission.py` 即其接收方强制点 |
| [B](B-inference-metering-event.md) | 审计事件类型新增 `inference.metered` | 审计事件类型 | **✅ 已上游化**(2026-11-30,OSAP commit `eaace5c`):schema 类型 + MUST 字段、§10.5 规范化(中英)、示例链 ×2、C7-09/C7-10(76 例 72 pass)、报告重发 `osap-reference-2026-11-30.json`;字段 `consent_ref` 上游化时复用既有 `consent_receipt_id` |
| [C](C-stream-credit-backpressure.md) | 流 credit 背压(`stream.credit`) | 新消息类型 | **⏸ 延后**(维护者裁定:压测相关,现阶段不压测)——提案保留,进入压测/大规模流场景时再评审 |

三项均可在**不破坏 0.1 语义**的前提下混合期共存(详见各自的兼容性节)。全部通过 OSAP 既有原语执行,不引入新的信任根或执行通道。
