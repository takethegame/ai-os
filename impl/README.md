# 参考实现:`impl/scheduler/`(M2 第 1 片)

> L1 推理调度的参考实现——**宿主为 OSAP 0.2 参考实现**(`docs/inference-scheduling.md` §5)。设计文档是权威;本 README 只讲结构与运行。
> 状态:记账侧完整(修订 B 已上游化);并发额度是**修订 A 的本地模拟**(词表上游化前用本地策略参数);流背压不在范围(修订 C 延后)。

## 结构

```
impl/
  scheduler/
    _host.py       OSAP 宿主导入引导(OSAP_IMPL 环境变量或兄弟目录)
    routing.py     ADR-0002 阶梯(base → local → cloud)+ ADR-0004 中立(可解释、同档同权)
    budget.py      预算:执行前检查(RATE_LIMIT)+ 事后 inference.metered 记账(OSAP 审计链)+ 派生聚合(可重建)
    admission.py   修订 A 的本地模拟:max_in_flight / max_parallel(接收方执行前强制)
    waits.py       跨任务等待边 DAG 检测(成环 POLICY_DENIED)
    scheduler.py   组装:注册(优先级沿树继承)→ 提交 → 加权公平派发(3:2:1)→ suspend/resume
  artifacts/     产物存储引擎(architecture.md L3 的引擎层;授权/引用归 OSAP)
    _host.py       OSAP 宿主导入引导(同上)
    store.py       `ArtifactStore`:`obj://sha256:<digest>` 内容寻址(与 OSAP ContextFabric 句柄直接互通)、去重(blob 跨主体共享、记录按主体分区)、版本链、subject 配额(执行前 `RATE_LIMIT`)、LRU 缓存、forget(tombstone)/erase(可携带硬担保,共享 blob 撑到最后一个引用者)、export;后端 seam 可注入(存储多元)
    rights.py      `ArtifactRights`:用户数据权利门——forget/erase/export 只接受 PCS 同意回执(主体/动作/资源/服务 + 过期/次数),能力 token 没有入口;审计 `capability.exercised`
  memory/        L2 记忆基底 + L3 能力画像(ADR-0003 四层模型的 L2/L3,见下)
    _host.py       OSAP 宿主导入引导(与 scheduler/_host.py 同规;impl/ 不是包)
    store.py       `MemoryStore`:remember(同意门 fail closed)/recall(主体分区、过滤先于排序、查询向量用完即弃)/forget(tombstone + 派生向量删除)/export(可携带担保)
    profiles.py    `CapabilityMemory`:L3 能力画像(实测成功率/延迟 EWMA、离群抑制、按主体分区、用户可清除)
  shell/         同意呈现 + 任务面板 + 通知中心(architecture.md §2.3 的"信任锚点";纯呈现层)
    consent.py     `ConsentShell`:render 完整渲染决策要素(风险/动作/资源/摘要/预览/TTL/过期)+ 拒绝永可选 + 无预选;decide 只是把人的选择递给 OSAP ConsentFlow(grant/PCS 签名/审计),**零协议外特权**——伪造回执验不过
    dashboard.py   `TaskDashboard`(按主体分区的任务/进度)+ `NotificationCenter`(经 OSAP EventBroker:订阅授权/at-most-once 是 broker 的保证)
  distribution/  分发渠道(roadmap #5;ADR-0004:渠道多元)
    channel.py     `Channel`:manifest 按 OSAP schema + 签名验证 fail closed(`AUTH_DENIED`)、更新检查(数字感知版本比较)、撤销(pull + journal)、目录导出(防锁定)
    installer.py   `Installer`:install/update/uninstall——安装时重新验签 + app 身份匹配 + 更新单调;每次 L3 用户回执;审计 `capability.exercised` → `app://…`
  triggers/      触发器注册表(docs/triggers.md 完整提案的实现)
    _host.py       OSAP 宿主导入引导(同上)
    conditions.py  受限条件子集:九算符合取、≤8 条款/2 KiB、无函数无递归无算术;缺失字段=不匹配,永不 raise
    templates.py   模板只替换标量(`{{field.path}}`);未解析占位符=触发失败(终态),不静默空串
    registry.py    `TriggerRegistry`:创建=同意 fail closed + 预授权 token 绑定;firing 至多一次(trigger+event 幂等键)、每次进 OSAP 审计链(`trigger.fired`/`exhausted`);重试封顶 3 + `exhausted` 终态、连续失败 5 熔断自停、**级联深度 1**(firing 的产物事件禁止再入判定);撤销级联到 token;按主体分区
  tests/          175 条单元测试(含 M3 组合验证 + 经 Bus 切片:test_bus_composition.py)
```

## 运行

前置:OSAP 参考实现检出为本仓库的兄弟目录 `../open-system-agent-protocol`(或 `OSAP_IMPL` 指向其 `impl/`)。

```bash
python3 -m unittest discover -s impl/tests -t impl
```

## 设计落点(与文档的对应)

| 文档条款 | 实现 |
|---|---|
| §4.1 并发额度即授权 | `admission.InFlight`(`POLICY_DENIED`,`constraint` 指明哪条额度) |
| §4.2 单写者 | 聚合只在 `Budget`(派生);权威在审计链;无锁 |
| §4.3 等待 DAG | `waits.WaitGraph`(建边时环检测) |
| §4.4 背压 | 消息层 `RATE_LIMIT` 复用;流层延后;任务级 = `suspend`/`resume`(调度器内部,无 wire) |
| §4.5 优先级继承 + 防饿死 | `register_task(parent=...)` 继承根档位;派发 3:2:1 加权轮转 |
| §6 记账/聚合 | `budget.Budget`(事件进 OSAP 审计链;聚合可 `rebuild`) |
| §7 路由 | `routing.ModelRouter`(阶梯、固定/禁止/禁云策略、降级不静默出境) |
| ADR-0004 中立 | 同档按质量排序、id 升序平局;用户自装模型同权;决策带 `reason` |

## 诚实边界:进程内 seam(整体↔局部对齐注记)

触发执行与记忆读写已升级为**经 OSAP 信封的能力路径**(`impl/tests/test_bus_composition.py`,M3.5/M3.6):firing 构造 `request` 信封、携带预授权 token,先过 Bus 的 §5.4 无状态绑定闸门(`subject`/`audience`/`task`),再由接收方复核有效期与同意——绑定失配在**派发前**被拒,重试循环也产生不了副作用;`cap://os/memory` 的 `remember`/`recall` 走同一闸门并记 `capability.exercised`(target = `mem://` 本地键,链可验证),过期 token 由服务侧拒绝(闸门是无状态的,有效性归接收方)。能力 URI/风险/审计契约见 `docs/capability-surface.md`;服务重启后的重签(option B)见 `impl/triggers/reissue.py`。产物 `put`/`get`、`profile`/`observe` 也走同一闸门(`observe` 只能自报,跨 Agent 投毒被拒;配额拒绝发生在服务侧);产物 `forget`/`export`(用户动作)与 `share`(egress,未实现)仍是进程内;策略点/AI8 的部署接线仍是 MUST、尚未在参考实现中演示。

已知实现缺口(设计有、实现暂无):预算聚合的**周/全局**档(现有:任务 + 日);`max_in_flight` 按 token 计数(等价于按发送方,见 admission.py 粒度注记)。

## M3 组合验证(impl/tests/test_composition.py)

五层闭环:同意(Shell 渲染→人允许→PCS 回执)→ 调度步进(记账进 OSAP 审计链)→ 产物(obj:// 句柄)→ 分页沉淀(suspend → episode 记忆,首次同意)→ resume 完成 → recall 找回沉淀上下文;预算与链重放一致;**用户擦除(forget + erase)后数据消亡、授权链仍完整可验证**——审计是记录不是内容。三层纪律在组合下依然成立(同意门/无暗门选项/主体分区)。

## Shell 的呈现承诺(§2.3 + ADR-0004)

Shell 是呈现层不是信任根:四条可测试的承诺——(1) 决策要素全部渲染;(2) 拒绝永远可选(即使请求方没给);(3) 无预选项,未渲染的选项不可选(无暗门);(4) 授权只能经 OSAP 流产生(PCS 签名),Shell 无法凭空造回执。第三方 Shell 实现同样承诺即同等有效。

## 产物层的 ADR-0004 裁定

产物引擎回答试金石:OS 拥有的是**协议**(`obj://` 命名 + `refs` 授权,在 OSAP)——本引擎是**参考实现**(后端 seam 可注入,零特权),内容归用户(主体分区 + 配额 + export/erase)。引用计数/tombstone/硬删除拒绝语义在 OSAP ContextFabric,引擎的 forget/erase 与其一致。

## L2/L3 的范围裁定(ADR-0003)

`memory/` 只做两件事:**L2 基底**(协议统一的一个可替换提供者,零特权;用户资产可导出可删除)与 **L3 运行画像**(OS 自己的知识:能力画像;调度画像在 `scheduler.Budget`)。用户内容记忆的**提供者**是生态位——本 store 是参考实现,不垄断。

## 非目标(本片)

- 真实模型推理(executor 是注入的回调——任何推理栈都可接);
- 持久化(Budget 的聚合在内存,重建靠 `rebuild()`;OSAP 侧 ledger 支持 JsonStore 落盘);
- 跨进程调度(多实例提案的范围)。
