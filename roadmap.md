# 建设顺序与里程碑

> 状态:基线。中文为主。顺序与理由见 `docs/architecture.md` §3。
> 更新时间:2026-11-30

---

## 建设顺序

依赖自下而上;每项走"设计文档 → 评审 → 参考实现 → 一致性验证"的模式(与 OSAP 同规)。

| # | 层 | 交付物 | 依赖 | 状态 |
|---|---|---|---|---|
| 1 | L1 推理调度 | **完整提案已完成**:`inference-scheduling.md` M1 细化——并发控制模型(五类对象)、wire 零变更核对(仅 2 项 OSAP 修订:并发额度词表 + 记账事件形状)、基线能力契约、抢占/恢复、完整威胁模型;**自带基线模型已裁定(ADR-0002)**:OS 内置小型本地模型为资源 0 | 维护者评审;OSAP 修订提案 A/B/C(先文档后实现);`impl/scheduler/` | 完整提案 → 待评审 |
| 2 | L2 记忆子系统 | **完整提案 + 实现**:`memory-subsystem.md` M1 细化(五条开放问题全裁定 + **DPIA §6**)+ `impl/memory/`(L2 基底 + L3 画像,24 条测试)+ `mem://` 已进 OSAP URI 表(`c7ee2bc`) | 维护者评审(§6 DPIA 的残余声明是关键点) | 完整提案 + 实现 → 待评审 |
| 3 | L3 产物存储 | **✅ `impl/artifacts/`**(2026-11-30):`obj://sha256` 内容寻址(与 OSAP ContextFabric 互通)、blob 去重不泄漏、版本链、subject 配额、LRU 缓存、forget/erase/export;协议归 OSAP,引擎是可换参考实现 | 存储后端的真实实现(文件/S3 形态) | M2 第 3 片 |
| 4 | L7 Shell | **✅ `impl/shell/`**(2026-11-30):ConsentShell(四条呈现承诺:完整渲染/拒绝永可选/无预选/零协议外特权)、TaskDashboard(主体分区)、NotificationCenter(走 EventBroker);呈现规范见 [`shell-spec.md`](docs/shell-spec.md)(V1–V5 契约) | 第三方 Shell 的呈现竞争 | M2 第 4 片 + M4 |
| 5 | L8 分发 | **✅ `impl/distribution/`**(2026-11-30):`Channel`(publish 签名 fail closed、数字感知更新检查、pull 撤销 + journal、**目录导出防锁定**;渠道多元互不共享状态);设计见 [`distribution.md`](docs/distribution.md) | 技能市场的真实渠道运营 | M2 第 5 片 + M4 |
| 6 | 触发器 | **✅ 实现**:`impl/triggers/`(2026-11-30)——条件求值器(受限子集)/模板填充器/`TriggerRegistry`(同意 fail closed + token 绑定、至多一次 firing、重试封顶/熔断/级联截断、`trigger.fired`/`exhausted` 记账进 OSAP 链——事件类型已在 OSAP `b9a2a58` 落地);28 条新测试(含 TTL 终态) | 维护者评审 | 完整提案 + 实现 |`triggers.md` M1 细化——预授权 = 签发时封顶的能力 token(修订 A 词表)、条件 = 数据的受限合取(无求值面)、模板只替换不求值 + 填充后完整重校验、失效收敛(重试封顶/exhausted 终态/熔断/级联截断);wire 仅 1 项小修订(`trigger.*` 审计事件,随实现立项) | 维护者评审 → `impl/triggers/` 参考实现 | 完整提案 → 待评审 |

> **立项纪律(ADR-0004)**:每个服务立项时 MUST 先过试金石——本层 OS 拥有的是**协议、参考实现,还是内容**?内容可携带、参考实现零特权、竞争中立。#3 产物存储 / #4 Shell / #5 分发立项时预防性应用(产物 `obj://` 存储多元、同意呈现可竞争、渠道多元)。

## 里程碑

- **M0 设计基线(本提交)**:架构总设计 + 三份骨架 + 本路线;
- **M1 首个立项(✅ 2026-11-30,已完成)**:选定 #1 推理调度,细化为完整设计——并发控制模型(五类对象:推理/状态/等待/背压/优先级继承)、wire 零变更核对(仅 2 项 OSAP 修订:并发额度词表、记账事件形状)、基线能力契约、抢占/恢复、完整威胁模型;待评审后进入参考实现;
- **M2 首个参考实现(▶ 第 1–2 片已落地,2026-11-30)**:第 2 片 = `impl/memory/`——L2 记忆基底(remember 同意门 fail closed、recall 主体分区/过滤先于排序/查询向量不留存、forget tombstone + 派生向量删除、export 可携带)+ L3 能力画像(EWMA/离群抑制/可清除);第 3 片 = `impl/artifacts/`——`obj://sha256` 内容寻址、blob 去重(跨主体共享/记录分区)、版本链、subject 配额(执行前 `RATE_LIMIT`)、LRU 缓存、forget/erase 与 OSAP ContextFabric 语义一致、export 可携带;后端 seam 注入(存储多元);第 4 片 = `impl/shell/`(同意呈现层:完整渲染/拒绝永可选/无预选/零协议外特权——决策只经 OSAP ConsentFlow 产生 PCS 签名回执;任务面板按主体分区;通知中心走 EventBroker)+ 16 条新测试;第 5 片 = `impl/distribution/`(见上表)#5;13 条新测试(累计 106);宿主为 OSAP 0.2 参考实现;零 wire 变更原则验证(能在"只装 OSAP + 该层"的单设备上工作);`impl/scheduler/`——路由(ADR-0002 阶梯 + ADR-0004 中立)、预算记账(经 OSAP `inference.metered` 审计链 + 派生聚合可重建)、并发额度(修订 A 本地模拟)、等待 DAG、加权公平派发(3:2:1,批处理保底)、suspend/resume;38 条单元测试 + CI(拉取 OSAP 宿主跑测试);宿主为 OSAP 0.2 参考实现;零 wire 变更原则验证(能在"只装 OSAP + 该层"的单设备上工作);**前置:OSAP 修订 A/B 均已上游化**(✅ A `b61ea2c` 并发额度词表——admission.py 即其接收方强制点;✅ B `eaace5c` 记账事件);C 流 credit 延后至压测阶段(维护者裁定);
- **M3 栈组合(✅ 2026-11-30)**:`impl/tests/test_composition.py` 五层闭环——同意(Shell 渲染→人允许→PCS 回执)→ 调度步进(记账进 OSAP 审计链)→ 产物(obj://)→ 分页沉淀(suspend → episode 记忆,首次同意)→ resume 完成 → recall 找回;预算 = 链重放一致;**擦除后数据消亡、授权链幸存**;组合下各层纪律仍成立(同意门/无暗门选项/主体分区);
- **M3.5 经 Bus 的组合切片(✅ 2026-11-30)**:`impl/tests/test_bus_composition.py`——触发器 firing 构造 OSAP `request`(auth = 预授权 token)→ Bus §5.4 绑定闸门(OSAP 侧新增 `auth_checker` 钩子,`subject`/`audience`/`task` 失配在派发前拒绝)→ 接收方复核有效期;三例:正常上链(firing + 审计链验证)、绑定失配**零副作用**(重试也不产生)、`max_uses` 经 wire 封顶。当时产物与 `profile`/`observe` 仍为进程内,后由 M3.8 上 wire;
- **M3.6 记忆能力上 wire(✅ 2026-11-30)**:`cap://os/memory` 的 `remember`/`recall` 走同一 Bus 闸门(能力面契约见 [`docs/capability-surface.md`](docs/capability-surface.md));两例:读写全链、**过期 token 由服务侧拒绝**(闸门无状态、有效性归接收方,§5 执行点二分);
- **M3.7 重启重签(✅ 2026-11-30,option B)**:[`docs/service-identity.md`](docs/service-identity.md) 裁定并实现——预授权 = 回执 + 封顶形态;`reissue_for_restart`(CA 侧)为新实例克隆/重签(不延长 `exp`、保留父链,撤销级联不击中替代者),`TriggerRegistry.rebind/retire` 原子换绑/终态化 + `capability.exercised` 审计;5 条测试(含回执失效、幂等、窗口不延长);
- **M3.8 产物与画像上 wire(✅ 2026-11-30)**:`cap://os/artifacts` 的 `put`/`get`(内容寻址往返;配额拒绝在服务侧,Bus 照常路由)与 `cap://os/memory` 的 `profile`/`observe`(只能自报——跨 Agent 投毒经 wire 被拒;画像读主体分区);4 条测试;
- **M3.9 产物用户权利(✅ 2026-11-30)**:`forget`/`erase`/`export` 是主体权利,经 ConsentFlow 的 PCS 回执门(`impl/artifacts/rights.py` 的 `ArtifactRights`),不是 Agent 能力;回执绑定主体/动作/资源/服务,并校验过期与次数;审计 `capability.exercised`;顺带修共享 blob 下分区记录被覆盖的 bug(记录按 `(subject, uri)` 键);12 条新测试;
- **M4 生态层(✅ 2026-11-30)**:[`docs/shell-spec.md`](docs/shell-spec.md)(四条呈现承诺 → V1–V5 可机检契约,第三方 Shell 同等有效)+ [`docs/distribution.md`](docs/distribution.md)(渠道多元、迁移自由、渠道不得有协议外特权);均由参考实现反哺,OSAP 零 wire 变更。
- **M4.1 分发安装/更新(✅ 2026-12-03)**:`impl/distribution/installer.py` 的 `Installer`——渠道回答“发布了什么”、安装器回答“设备上装了什么”;安装时重新验签 + app 身份匹配 + 更新单调(恶意渠道喂旧版也拒);install/update/uninstall 是 L3 用户动作,只接受 PCS 回执(动作/资源/服务/过期/次数);审计 `capability.exercised` → `app://…`;15 条测试;

## 刻意延后

- ~~产物存储引擎的具体实现选型~~ → **已裁定(ADR-0005)**:嵌入式 + 后端 seam;独立服务待多实例落地后重开;
- 跨设备记忆/任务同步——依赖 OSAP 跨设备提案成熟;
- 云侧模型联邦——本地优先边界外,不排除但非近期;
- 与 OS 厂商集成(XPC/Binder 绑定)——依赖厂商兴趣(OSAP 开放问题 9 同源)。
