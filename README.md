# AI OS — 能力栈设计与协议接口

> **一句话**:为 AI 操作系统设计完整能力栈与各层协议接口;跨 App Agent 的信任、授权与协作层由姊妹项目 [OSAP](https://github.com/takethegame/open-system-agent-protocol)(Open System Agent Protocol)承担,本仓库设计其上的其余各层。
> **状态**:设计 + 参考实现并行——六层全部落地(M2 五片 + M3 组合验证 + 触发器实现,175 条单元测试);各层完整提案与 ADR 待维护者评审;文档先行、评审后实现的模式不变。
> **语言**:中文为主;后续随文档成熟补充 `*.en.md` 平行翻译(与 OSAP 同规)。
> 许可:Apache-2.0;提交须 DCO 1.1 签署(`git commit -s`)。

---

## 为什么是"设计"而不是"产品"

一个 AI OS = **内核(信任 + 调度)+ 硬件抽象(能力适配)+ Shell(同意界面)+ 生态(分发)**。本仓库不做发行版、不与 OS 厂商竞争完整产品;它做的是:

1. **把各层的能力与接口设计清楚**——威胁模型 → wire 接口(能零变更就零变更)→ 参考实现 → 一致性用例;
2. **复用 OSAP 作为信任/IPC 层**,上层(调度、记忆、触发)作为 OSAP 之上的系统服务,其安全接口用 OSAP 原语(能力、同意、审计)定义;
3. 为任何想要实现 AI OS 的团队(厂商、新创、开源)提供可采纳的设计基线。

## 文档表

| 文档 | 内容 | 状态 |
|---|---|---|
| [`docs/architecture.md`](docs/architecture.md) | AI OS 能力栈总设计:传统 OS → AI OS 映射、四个深层判断(含协议方 vs 内容方试金石)、与 OSAP 的关系 | 基线 |
| [`docs/inference-scheduling.md`](docs/inference-scheduling.md) | 推理调度(完整提案,M1 ✅):模型路由、token 预算、**并发控制模型**、基线能力契约、抢占与恢复 | 待评审(依赖的 OSAP 修订 B 已上游化) |
| [`impl/`](impl/README.md) | L1 调度器 + L2 记忆基底/L3 画像 + 产物存储引擎(含用户权利回执门)+ Shell + 分发渠道/安装器 + **触发器注册表**(受限条件求值/模板只替换/重试封顶/熔断/级联截断/记账进 OSAP 链;重启重签);175 条单元测试 | M2 ✅ + M3 ✅ + M3.5–M3.9 ✅ + M4.1 ✅ |
| [`docs/memory-subsystem.md`](docs/memory-subsystem.md) | 记忆四层模型(完整提案):四层裁定 + 已实现要点 + **DPIA**(§6:数据清单/推断风险/用户权利) | 待评审 |
| [`docs/triggers.md`](docs/triggers.md) | 触发器/自动化(完整提案):预授权 = 签发时封顶的能力 token、条件是数据的受限合取、只替换不求值的模板、失效收敛(重试封顶/熔断/级联截断) | 待评审 |
| [`docs/capability-surface.md`](docs/capability-surface.md) | OS 服务的能力面契约:每层暴露成哪个 `cap://os/...` 能力、风险等级、资源、同意、审计 target——零 wire 变更的唯一边界 | 设计契约 |
| [`docs/service-identity.md`](docs/service-identity.md) | 服务身份与长寿命授权:实例绑定 token 与触发器的矛盾;**已裁定 option B**——重启后按同一回执/封顶重签(实现 + 测试) | 已实现 |
| [`docs/osap-revisions/`](docs/osap-revisions/) | OSAP 修订提案 A/B/C:并发额度词表(**✅ `b61ea2c`**)、`inference.metered` 记账事件(**✅ `eaace5c`**)、流 credit 背压(⏸ 压测阶段) | A/B 已上游化;C 延后 |
| [`docs/adr/`](docs/adr/) | 架构决策记录(记忆范围、基线模型、记忆分层、协议方 vs 内容方试金石) | 持续 |
| [`docs/shell-spec.md`](docs/shell-spec.md) | Shell 呈现规范(M4):四条呈现承诺的可验证契约(V1–V5 机检),第三方 Shell 同等有效 | 设计提案 |
| [`docs/distribution.md`](docs/distribution.md) | 分发设计(M4):渠道多元、签名 fail closed、迁移自由;防锁定 | 设计提案 |

## 设计规范(与 OSAP 同规)

1. **设计文档先行**:先写 `docs/*.md`(威胁模型、wire 形状、诚实边界),评审后再实现;
2. **零变更偏好**:能复用 OSAP 既有 wire format(`osap.*`/v1 信封、能力 token、同意回执、审计事件)的层,绝不新增 wire;
3. **威胁模型必备**:每份设计文档必须包含增量的威胁模型与如实声明的残余风险;
4. **隐私**:涉及个人数据的新子系统(记忆、调度记账)必须附 DPIA 式隐私评估;
5. **中文为主**、中英平行翻译冲突时中文 prevail(随 OSAP 惯例);
6. Apache-2.0、DCO 1.1 签署。

## 快速上手

前置:OSAP 0.2 参考实现检出为兄弟目录 `../open-system-agent-protocol`(CI 已自动处理;或 `OSAP_IMPL` 指向其 `impl/`)。

```bash
git clone https://github.com/takethegame/ai-os.git
git clone https://github.com/takethegame/open-system-agent-protocol.git   # 宿主
cd ai-os && python3 -m unittest discover -s impl/tests -t impl -v
```

**读的顺序**:① 本 README;② `docs/architecture.md`(分层 + 四个判断 + 试金石);③ `docs/adr/`(五个已定决策);④ 按兴趣读各层提案(`inference-scheduling` 最完整);⑤ `impl/`(参考实现,每模块头部对应文档条款)。

## 与 OSAP 的关系(简)

| 层 | 归属 |
|---|---|
| IPC + 信任 + 授权 + 审计 | **OSAP**(已实现:Bus、能力 token、同意回执、Audit Ledger) |
| 能力注册表联邦 | **OSAP**(RFS、`describe`、语义发现) |
| 推理调度、记忆、产物存储、Shell、分发、触发器 | **本仓库**(作为 OSAP 之上的系统服务设计) |
| 多用户主体、跨设备联邦、多实例 | OSAP 设计提案(见其 `docs/`),本仓库引用不重复 |

详见 [`docs/architecture.md`](docs/architecture.md) §4。

## 参与方式

设计评审请开 issue 并引用具体章节;参考实现待首个立项(见 roadmap)。
