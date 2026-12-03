# OS 服务的能力面(能力 URI 契约)

> 状态:设计契约(2026-11-30)。回答一个问题:**AI OS 的每一层服务,经 OSAP 暴露成什么?** 这是各层实现与 OSAP 授权原语之间的唯一边界——零 wire 变更的依据。
> 关联:`architecture.md`(分层)、`adr/0004-protocol-vs-content.md`(试金石)、`memory-subsystem.md` §2、OSAP `standard.md` §5(能力)、§5.7(风险分级)、§10.5(审计)。

## 0. 三条规则

1. **服务即能力**:任何 OS 服务对 Agent 的暴露面都是一个能力族(`cap://os/<service>/<resource>`);不经能力路径的访问不存在——不是"默认拒绝",是"没有别的路"。
2. **调用即信封**:每次调用是一个 OSAP `request`(或 `delegate`),`auth` 携带能力 token;Bus 做 §5.4 派发前绑定校验,服务侧做有状态校验(撤销、次数、同意、有效期)。**不新增消息类型、不新增事件类型**。
3. **审计用既有动作**:服务调用记 `capability.exercised`,`target` 用服务的本地键(`mem://…`、`obj://…`、`trigger://…`),细节进 `extensions`。OSAP 的事件词表不因 OS 层而扩张——这是 ADR-0004 的"协议不因实现变胖"。

## 1. 能力面

风险等级沿用 OSAP §5.7(L0 公开读 / L1 个人读 / L2 本地写 / L3 外部副作用 / L4 高影响)。**子系统可以更严**(PCS 只能提升不能降低)。

| 服务 | 能力 URI | actions | 风险 | resources | 同意 | 审计 target |
|---|---|---|---|---|---|---|
| 推理调度 | `cap://os/inference/route` | `invoke` | L2 | `model:<tier>` | 任务级(首次) | `inference.metered`(既有) |
| 记忆 · 写 | `cap://os/memory/remember` | `write` | L2 | `mem://<subject>/<scope>/*` | 子系统策略:偏好每次、其余首次 | `capability.exercised` → `mem://…` |
| 记忆 · 读 | `cap://os/memory/recall` | `read` | L1 | `mem://<subject>/*` | 任务级 | `capability.exercised` → `mem://…` |
| 记忆 · 运行画像 | `cap://os/memory/profile` | `read` | L1 | `mem://<subject>/{scheduling,capability}/*` | 任务级 + 可整体关闭 | `capability.exercised` |
| 记忆 · 观察 | `cap://os/memory/observe` | `write` | L2 | 自己的运行结果 | 无(系统服务/App 自报) | `capability.exercised` |
| 产物 · 存/取 | `cap://os/artifacts` | `put`/`get` | L1–L2 | `obj://sha256:*` | 任务级 | `capability.exercised` → `obj://…` |
| 产物 · 共享 | `cap://os/artifacts/share` | `publish` | L3 | `obj://sha256:*` | 每次 | `capability.exercised` + `egress.*` |
| 触发器 · 注册 | `cap://os/triggers` | `create` | L2 | `trigger://<subject>/*` | 每次(绑定预授权 token) | `capability.exercised` |
| 分发 · 安装/更新 | `cap://os/distribution` | `install`/`update` | L3 | `app://<bundle-id>` | 每次 | `capability.exercised` |

说明:

- **内置服务的 audience**:用 OSAP §4.4 的保留命名空间 `agent://system/<service>#<instance>`;第三方 App MUST NOT 注册(参考实现 `identity.is_reserved`,C1-02)。`cap://os/...` 不是系统所有权,而是**注册表管理的核心域接口名**(OSAP §4.4/§14.2、`namespace-governance.md`):第三方 MAY 在签名清单中声明实现,由注册表绑定;名称不属于实现者。这正是记忆“存储多元”的模型——多个 provider 提供同一 `cap://os/memory/...` 接口,绑定谁由注册表的 `selector` seam 决定(参考实现默认 first-match 仅为占位;生产 MUST 可解释、可覆盖)。
- **用户直接动作不经能力路径**:用户在 Shell 里 `forget`/`reset`/`export` 是主体的动作,不是 Agent 的调用——经 OSAP ConsentFlow 的用户侧原语,不签发给 Agent 的能力。Agent 代用户发起时必须持有对应用户授权。
- **用户权利有实现落点**:`impl/artifacts/rights.py` 的 `ArtifactRights` 只接受 PCS 签名的同意回执(`user` = 主体、`decision` = grant、`actions` 覆盖操作、`resources` 含 `artifacts:<subject>`、`audience` = 服务),并校验 `constraints.expires_at` 与 `max_uses`;没有能力 token 的入口。
- **触发器执行不单列风险**:firing 的风险 = 它携带的预授权 token 的动作风险;registry 不放大它。
- **画像读排序**:`profile` 参与发现排序时 MUST 可解释、可整体关闭、可清除(ADR-0004);关闭后退回纯结构化排序。

## 2. 与参考实现的关系

- 已 wire:`cap://os/triggers`(firing 经 Bus)、`cap://os/memory` 的 `remember`/`recall`/`profile`/`observe`、`cap://os/artifacts` 的 `put`/`get`、`cap://os/inference/route`(记账经 `inference.metered` 审计链)——见 `impl/tests/test_bus_composition.py`;服务侧复核有效期与主体归属(`observe` 只能自报,跨 Agent 投毒被拒);
- 用户权利:产物 `forget`/`erase`/`export` 经 ConsentFlow 的 PCS 回执门(`impl/artifacts/rights.py`),不是 Agent 能力——见 `impl/tests/test_artifact_rights.py`;
- 分发:`cap://os/distribution` 的 install/update/uninstall 由 `impl/distribution/installer.py` 实现——安装时重新验签、app 身份匹配、更新单调,每次都是 L3 用户回执;审计 `capability.exercised` → `app://…`——见 `impl/tests/test_installer.py`;
- 未实现:`cap://os/artifacts/share`(L3 egress)——wire 化随该能力的正式化推进;
- **能力面是契约不是实现**:第三方记忆提供者、第三方产物后端、第三方 Shell 走同一组能力 URI 与同一组审计动作;这正是 ADR-0004 的"参考实现零特权"。

## 3. 已解决与开放问题

已解决:

1. ~~`cap://os/*` 是否需要在 OSAP 侧注册为保留命名空间~~ → **已裁定(offer/bind)**:OSAP §4.4 的四类前缀按性质分两种规则——`agent://system/`、`ctx://os/`、`event://os/` 系统专用(`identity.is_reserved` 覆盖,第三方注册/发布被拒);`cap://os/...` 是注册表管理的核心域接口名,第三方 MAY offer、注册表 bind(见 OSAP `namespace-governance.md`);
2. ~~内置服务的命名与公钥轮换~~ → audience 用 `agent://system/<service>#<instance>`;公钥绑定 OS 密钥库,轮换按 §4.5(宽限期策略是 C1-05 的部署决策)。

开放:

3. ~~实例绑定的 token 与长寿命自动化的矛盾~~ → **已裁定(option B,见 [`service-identity.md`](service-identity.md))**:预授权 = 回执 + 封顶形态,服务重启时 CA 按同一形态为新实例重签,registry 原子换绑;token 不延长 `exp`。单活跃实例先行,多实例等 OSAP 提案;
4. 跨设备时能力 URI 是否携带设备段(依赖 OSAP 跨设备提案);
5. ~~产物 `forget`/`export` 是用户动作还是 Agent 能力~~ → **用户权利**:经 ConsentFlow 回执门(`ArtifactRights`),不签发给 Agent 的能力;参考实现 + 测试已落地。
