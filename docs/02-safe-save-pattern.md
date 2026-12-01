# 方案：显式副本 + 修订号 + 只增合并

目标：**任何单点删除、崩溃、损坏、旧设备覆盖，都不能让玩家永久失去进度。**

前提：关闭进度档的 Auto-Cloud，改用 `ISteamRemoteStorage`（或等价的自有云存储）由游戏显式读写。云端只在游戏主动写入时变化。

本文依赖的官方 API 语义（`FileWrite` 覆盖、100 MB 上限、配额、异步与批量写入、动态云同步回调）及原文引用见 [`04-official-references.md`](04-official-references.md)。

## 1. 文件布局

```text
本地（user:// 或 AppData）
├── saves/
│   ├── slot_a.dat              # A 槽
│   ├── slot_b.dat              # B 槽
│   ├── slot_a.<unix>.bak       # 覆盖 A 前的滚动备份
│   ├── slot_b.<unix>.bak
│   └── legacy.dat              # 旧版单文件，只读兼容
云端（Remote Storage，按用户隔离）
├── saves/v1/slot_a.dat
├── saves/v1/slot_b.dat
└── saves/v1/snap/<0-6>.dat     # 环形快照，最多 7 份，不删除
```

要点：

- **本地和云端使用同名槽位**，方便镜像和回填；
- 备份只在本地，不占云端配额；
- 快照按“星期几”或固定序号环形覆盖，永不无限增长；
- 旧版文件只读，不参与写入轮换，下一次写入自然升级格式。

## 2. 信封格式

每个文件都不是裸数据，而是带头的信封：

```text
MAGIC\n
schema=3\n
revision=42\n
device=<本机标识>\n
\n
<payload>
```

- `schema`：载荷格式版本，用于拒绝未来版本；
- `revision`：单调递增的修订号，用于仲裁；
- `device`：写入设备，用于诊断（不参与胜负）；
- 载荷可以是 JSON / MessagePack / 加密后的二进制；信封头必须能**在不解密载荷的情况下**读出来，这样坏档也能拿到修订号、参与“保留证据”。

## 3. 四种文件状态

| 状态 | 判定 | 处理 |
|---|---|---|
| `MISSING` | 文件不存在 | 不参与候选；如果所有副本都缺失且没有任何文件，按新档处理 |
| `OK` | 信封可解析，载荷可解码 | 参与仲裁与合并 |
| `CORRUPT` | 文件存在，但信封或载荷解不开 | 不参与候选，但保留文件作为证据；记录告警 |
| `NEWER` | 信封可解析，且 revision 高于调用方内存中的 revision | 读取时优先；写入时拒绝旧数据覆盖 |

`NEWER` 不是磁盘上的持久状态，而是“相对调用方”的比较结果。它解决的是：旧设备 / 旧快照 / 迟到的写请求，不能覆盖更新的进度。

## 4. 读：启动即合并

```text
read(merge):
  candidates = []
  broken = 0

  for backend in [local, cloud(if available)]:
    for slot in [A, B]:
      entry = read_slot(backend, slot)
      match entry.state:
        OK:       candidates.append(entry)
        CORRUPT:  broken += 1
        MISSING:  pass

  if candidates is empty:
    if broken > 0:
      locked = true          # 有文件但全坏：只读，绝不初始化新档
      return CORRUPT
    return MISSING           # 真·没有存档：新档

  chosen = max(candidates, key=revision)
  merged = chosen.data
  for entry in candidates:
    merged = merge(merged, entry.data)   # 只增 + 墓碑

  if chosen.from_cloud:
    write_local_backfill(merged, chosen.revision)  # 云端更新，回填本地

  if broken > 0:
    warn("有一份副本损坏，已用另一份继续")

  return OK(merged, chosen.revision)
```

设计理由：

- **任何一份能解开就用它**：A/B 双槽的意义就是允许单点损坏；
- **全坏才锁**：全坏说明文件在，但内容不可信，此时初始化新档会覆盖唯一证据；
- **云端参与候选**：删掉本地文件不会删云端，云端副本可以自动回填；
- **合并而不是整份覆盖**：多设备场景下，两份都可能有对方没有的内容，按业务规则合并（见第 6 节）。

## 5. 写：永不覆盖唯一好副本

```text
write(data, local_revision):
  if locked: refuse
  if local backend not ready: refuse

  scan = scan_envelopes(local)          # 只读信封头，不解密
  valid = [slot for slot in scan if slot.state == OK]

  if valid is empty and any_slot_file_exists:
    locked = true                       # 两张都在但都解不开：保留证据
    refuse

  disk_max = max(valid.revision)
  if disk_max > local_revision:
    refuse                              # 磁盘更新：旧数据不能覆盖

  target = pick_target(scan)
    # 规则：永远写「较旧 / 缺失」的那张；
    # 只有一张有效时写另一张；绝不覆盖唯一好副本。

  backup(target, keep=8, min_interval=300s)   # 覆盖前滚动备份
  next_revision = max(disk_max, local_revision) + 1

  payload = data + {revision: next_revision}
  sealed = envelope(payload, revision=next_revision)
  atomic_write(local, target, sealed)         # 临时文件 → 改名
  verify = read_slot(local, target)           # 回读校验
  if verify not OK or verify.revision != next_revision:
    refuse                                    # 另一张槽位仍然完整

  mirror_to_cloud(target, sealed)             # 云端不可用则跳过，下次再补
  return next_revision
```

关键细节：

- **原子写**：先写同目录临时文件，再原子改名；Windows 不允许改名覆盖时，先确认临时文件完整，再删除目标并改名；
- **回读校验**：写完立刻读回，校验信封和修订号；失败只损失这一次写入；
- **只覆盖一张**：两次写入之间总有一张完整的槽位；
- **备份不受限流影响**：玩家显式恢复时，备份最小间隔设为 0；
- **云端失败不回滚本地**：本地成功即成功，云端下次补推。

## 6. 只增数据 + 墓碑

如果存档是“资产集合”（角色、道具、成就、抽奖记录），不要整份覆盖，而是：

```json
{
  "revision": 42,
  "items": {
    "pet:cat": 1,
    "item:hat": 1,
    "item:ball": 2
  },
  "tombstones": {
    "item:ball": 43
  }
}
```

合并规则：

- 集合取并集；
- 同名 item 取“较新 / 较大”的值（按业务定义）；
- 墓碑取并集，且墓碑优先：**已删除的内容不会被旧设备带回来**；
- 合并后的 revision = max(两边 revision) + 1。

`merge_tombstone_demo.py` 演示了两台设备的合并结果。

## 7. 恢复入口

恢复不是“把备份复制回去”这么简单，必须走受控路径：

```text
restore(source_bytes, source_revision):
  floor = max(所有本地/云端信封 revision, source_revision)
  target = pick_target(scan)
  backup(target, keep=8, min_interval=0)    # 强制备份当前槽
  next_revision = floor + 1
  sealed = envelope(source_payload, next_revision)
  atomic_write(local, target, sealed)
  verify(sealed)
  locked = false
  mirror_to_cloud(target, sealed, force=true)
```

- **修订号必须越过所有信封头**，否则恢复出来的旧档会被云端/其他设备的更高修订号压回去；
- **只覆盖一张槽位**，另一张保留为证据；
- **恢复前强制备份**，恢复本身也可以被再次恢复；
- 恢复后提示玩家退出重开，不做热重载（避免运行中的旧内存再次写回）。

恢复列表只暴露“玩家能理解的东西”：时间 + 来源（本地备份 / 云端快照）+ 状态。不要把所有槽位都列出来让玩家选。

## 8. 状态机

```mermaid
stateDiagram-v2
    [*] --> Loading
    Loading --> Normal: 找到至少一份 OK
    Loading --> Locked: 有文件但全部 CORRUPT
    Loading --> NewGame: 所有副本 MISSING
    Normal --> Normal: 写入成功（A/B 轮换）
    Normal --> Locked: 运行时发现全坏 / 版本过高
    Locked --> Restored: 玩家选择副本并恢复成功
    Restored --> Locked: 等待重启（本会话只读）
    Restored --> [*]: 退出重开
```

## 9. 故障矩阵

| 事件 | Auto-Cloud | 本方案 |
|---|---|---|
| 写入中崩溃 | 可能半截文件 | 原子写 + A/B + 回读校验，另一张完整 |
| 删除本地全部文件 | 云端被删 | 云端两槽 + 快照仍在，启动回填 |
| 一张槽位损坏 | 无副本 | 另一张胜出 |
| 两张槽位都损坏 | 无副本 | 进入只读，恢复入口可用 |
| 旧设备晚到写入 | 覆盖新档 | 修订号门禁拒绝 |
| 云端离线 | 依赖客户端 | 本地照常玩，联网后补推 |
| 玩家误删备份 | 无备份 | 云端快照兜底 |
| 云配额满 | 同步失败 | 快照环形轮转；写入失败只损失一次 |

## 10. 不变量清单（实现时逐条对照）

- [ ] 进度档不使用 Auto-Cloud；
- [ ] 代码里没有任何删除存档文件的调用（开发者重置除外）；
- [ ] 每次写入只覆盖一张槽位，且覆盖前有备份；
- [ ] 写入前比较修订号，磁盘更新则放弃；
- [ ] 写入后回读校验；
- [ ] 读取时本地和云端都参与，任意一份 OK 就能用；
- [ ] 两张槽位都存在但都解不开时，进入只读而不是新档；
- [ ] 恢复时修订号越过所有信封头，并强制备份；
- [ ] 快照 / 备份有保留上限，不会无限增长；
- [ ] 逻辑删除用墓碑，不删文件。

## 11. 实现边界

- **加密**：示例只做摘要校验；生产环境应加密载荷，信封头保持可读（至少 revision 可读），否则坏档无法参与诊断和仲裁。
- **配额**：快照和备份要算容量；云端只放必要副本，历史备份优先放本地。
- **多平台**：Windows 的“改名覆盖”语义与 macOS/Linux 不同，原子写要按平台处理。
- **路径安全**：恢复列表里的文件名必须校验 `get_file() == name`，防止路径穿越。
- **旧版迁移**：见 [`03-migration-checklist.md`](03-migration-checklist.md)。
