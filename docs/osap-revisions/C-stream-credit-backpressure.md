# OSAP 修订提案 C:流 credit 背压(`stream.credit`)

> 状态:设计提案,待 OSAP 维护者评审;上游化路径见本目录 [README](README.md)。
> 来源:ai-os `docs/inference-scheduling.md` §4.4(背压三层)——OSAP 侧唯一缺口;ai-os L1 的任务级背压(抢占)依赖流的有序暂停。
> 更新时间:2026-11-30

---

## 1. 动机

§7.5 的流是**无背压的单向流**:生产方按 `seq` 连发 `stream.chunk`,消费方只能被动接收——快生产方淹没慢消费方,且没有协议化的暂停语义。OSAP 的立场是"背压显式化"(`RATE_LIMIT` 是标准错误码,不静默丢),流是这条立场上唯一还缺的一层。ai-os 的推理调度把流用于长输出(token 流),生产方是模型——**天然的高速生产者**,没有背压的流会把内存压力变成 DoS。

## 2. 现行文本(OSAP `standard.md` §7.5)

- `stream.open` 携带 `stream_id`、`schema`、`total_estimate`(可选);
- `stream.chunk` 携带 `stream_id`、`seq`、`data` 或 `ref`;
- `stream.close` 携带 `stream_id`、`status`、`summary`;
- 方向:**单向**(生产方 → 消费方);无任何反向消息;生产方无流控状态,消费方无授权语义。

## 3. 提议文本(草案)

### 3.1 新消息类型 `stream.credit`(消费方 → 生产方)

```json
{
  "osap": "0.1", "type": "stream.credit", "id": "msg_…",
  "from": "<消费方 agent>", "to": { "agent": "<生产方 agent>" },
  "body": {
    "schema": "osap.stream.credit/v1",
    "data": {
      "stream_id": "…",
      "granted_bytes": 1048576,
      "ts": "…"
    }
  }
}
```

- `granted_bytes` 是**累计字节水位**(cumulative watermark):"本流至今已授权你发送的字节总数"。累计而非增量——乱序/重复到达时按 `max()` 应用,**幂等**,与流的 seq 去重哲学一致;
- 消费方按自身消化速率补发 credit;生产方维护发送窗口:已发未授权字节 < 水位才可继续发,**否则 MUST 暂停**(不发 chunk、不 close——暂停是可恢复状态);
- 字节而非分片计数:`total_estimate` 已是字节口径;分片大小不均,字节窗口对变长 chunk 更鲁棒。

### 3.2 opt-in 与兼容

- **不发 credit = 无界流**(0.1 行为完全保留):消费方实现可以不实现 credit,生产行为不变;
- 生产方**可选**支持:不支持的生产方收到 `stream.credit` 直接忽略(未知类型处理见 §5)——但支持的生产方 MUST 尊重窗口;
- `stream.open` 的 `total_estimate` 获得新含义(可选):生产方可把它同时作为"预计不超过"的窗口上界声明——消费方据此预授权首个窗口。

### 3.3 与既有语义的交互

| 既有机制 | 交互 |
|---|---|
| `seq` 去重/排序/缺口列表 | 不变——credit 管发送权,seq 管顺序性,正交 |
| `stream.close` | 不变——close 后未用完的 credit 作废 |
| 消费方停滞/死亡 | 诚实边界:协议层**不做活性探测**——停滞表现为 credit 停发,生产方靠传输层(连接关闭/超时)解除阻塞;超时后生产方 MAY close(status 带原因) |
| `RATE_LIMIT`(§7.11) | 正交——credit 是流内字节的授权,配额是连接层容量 |
| P1 | `stream.credit` 是普通信封,type 进 KNOWN_TYPES 后,P1 的内层/外层归类按既有规则(流消息默认外层,与 `stream.*` 一致) |

### 3.4 代价(如实)

- 生产方首次持有**发送状态机**(窗口计数)——此前生产方是 fire-and-forget;这是流控的固有代价,不是设计缺陷;
- 消费方要多处理一种入站消息——实现量小(水位 `max()` 应用是幂等单行)。

## 4. wire 影响

- 新消息类型 `stream.credit`(schema `osap.stream.credit/v1`),进 KNOWN_TYPES 与 §7 消息类型表;
- 方向:反向(消费方 → 生产方)——OSAP 消息本就双向(请求/结果),这不破坏"流是单向数据"的语义:credit 是**控制消息**,不是流数据。

## 5. 兼容性与未知类型

- 未知消息类型的处理必须明确(与修订 A/B 同款问题):建议 **`stream.*` 家族内未知类型对生产方 MUST 忽略**(credit 是优化,忽略即回到 0.1 无界行为——fail open 在这里是**安全**的,因为 credit 不承载授权语义,只承载流速协调;与 A 的约束字段 fail closed 形成对照:**授权相关 fail closed,协调相关 fail open**——这条判例值得进 §7 的总则);
- 混合期:旧消费方不发 credit → 无界;新消费方对旧生产方发 credit → 被忽略或 `SCHEMA_INVALID`(按生产方的类型表),结果都是无界——退化为 0.1,可接受。

## 6. 一致性影响

实现期新增用例:窗口耗尽暂停、水位 `max()` 幂等应用、credit 与 seq 去重正交、close 后 credit 作废、未知 stream 类型忽略、消费者停滞时生产方超时 close。

## 7. 开放问题

1. 初始窗口:消费方第一笔 credit 之前的默认行为(0 = 等 credit,还是 `total_estimate` 即预授权)——倾向前者(显式);
2. credit 的频率建议(每消费 N 字节补一发,避免 credit 风暴)——实现建议,不强升 MUST;
3. 是否需要 `stream.credit` 的拒绝路径(生产方不支持时显式回错 vs 静默忽略)——按 §5 倾向忽略,减一类错误码。
