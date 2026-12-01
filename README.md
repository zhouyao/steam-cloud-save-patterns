# steam-cloud-save-patterns

Steam Cloud 存档安全模式：解释 **Steam Auto-Cloud 为什么会在“本地文件消失”时删掉云端存档**，并给出一套不依赖删除、可恢复、可验收的替代方案。

> **结论**
>
> Auto-Cloud 把配置的本地目录当作“真相”。本地文件缺失时，客户端会把它理解为“玩家要删除”，并把删除同步到云端和其他设备。同步发生在 Steam 客户端进程里，游戏侧没有回调、没有否决权，也没有历史版本可以回滚。
>
> 存档应改用 **ISteamRemoteStorage 显式读写**：只有游戏主动写入时云端才变化；再配合 **多副本、修订号、只增数据 + 墓碑、启动合并、恢复入口**，才能同时挡住误删、崩溃和多设备覆盖。

---

## 两条丢失路径

### 路径 1：崩溃 → 删除本地 → 再启动

```text
本地 save.json = v1          云端 save.json = v1
        │
        ├─ 游戏崩溃（没有退出写回）
        ├─ 玩家删除本地 save.json
        └─ 再次启动
              └─ Auto-Cloud 同步：本地缺失 → 删除云端 save.json
                    └─ 游戏初始化新档 v2 → 同步上传
                          └─ v1 在本地和云端都不存在了
```

### 路径 2：运行期间删除 → 进程没有写回

```text
本地 save.json = v1          云端 save.json = v1
        │
        ├─ 游戏运行中，玩家删除本地 save.json
        ├─ 进程被强杀 / 崩溃（没有机会写回）
        └─ 下次启动
              └─ 与路径 1 相同：云端被删 → 新档上传 → 原档永久丢失
```

这两条都不是游戏代码的 bug，而是 Auto-Cloud 的既定同步语义：

- 它必须把“本地删除”传播出去，否则玩家在多台设备上永远删不掉存档；
- 它无法区分“玩家主动删除”和“崩溃后文件缺失 / 玩家误删 / 清理工具删除”；
- 它没有墓碑、没有版本号、没有撤销，也没有“这次缺失是意外的”这个信号；
- 同步在游戏进程之外执行，游戏无法在删除发生前拦截。

复现步骤、同步时序和日志位置见 [`docs/01-auto-cloud-deletion.md`](docs/01-auto-cloud-deletion.md)。

---

## Steam 官方文档怎么说

- **Auto-Cloud 的定位**：无需改代码，指定文件组后在应用启动 / 退出时自动同步；官方同时说明它“缺乏 Steam 云 API 提供的灵活性”。
- **删除是一种同步状态**：`ISteamRemoteStorage::FileDelete` 的官方说明是“从本地磁盘中删除一个文件，并将该删除传播到云端”。Auto-Cloud 作为文件组镜像，同样要把本地缺失传播出去，否则多设备上的删除永远无法收敛。
- **公开文档没有逐字写“本地缺失 = 删除云端”**：这是镜像模型的隐含语义，也是本仓库两条路径的实测结论；上线前请用自己的 AppID 复测。
- **官方不提供找回**：Steam 客服明确表示，云存档丢失后“基本无法恢复”，冲突只能由玩家按时间选择。
- **官方提供了正确的工具**：`ISteamRemoteStorage` 的读写 / 异步读写、`BeginFileWriteBatch` / `EndFileWriteBatch`、动态云同步回调；但没有历史版本、自动合并、误删恢复。

完整引用、原文和文档链接见 [`docs/04-official-references.md`](docs/04-official-references.md)。

---

## 解决思路

不用“目录镜像”存进度，改成“游戏主动写副本”：

| | Auto-Cloud | 显式 Remote Storage |
|---|---|---|
| 同步单位 | 配置的目录 / 文件集合 | 游戏发起的一次次文件读写 |
| 本地文件缺失 | 视为删除，删云端 | 云端保持不变 |
| 冲突处理 | 本地覆盖 | 修订号仲裁，旧数据不覆盖新数据 |
| 历史版本 | 无 | A/B 槽 + 滚动备份 + 云端快照 |
| 崩溃 / 强杀 | 依赖客户端下次同步 | 原子写 + 回读校验 + 多副本 |
| 误删恢复 | 基本没有 | 启动自动回填 + 手动恢复入口 |

### 六条不变量

1. **不删除**
   应用不调用任何删除接口。逻辑删除写进数据里（墓碑 / 删除标记），物理文件只新增或覆盖。

2. **多副本**
   至少 A/B 两个槽位；覆盖前滚动备份；云端保留环形快照。任何一个副本损坏或丢失，都能从另一个恢复。

3. **修订号**
   每个文件带信封头（magic / schema / revision / device）。读取取最高有效修订；写入前比较，磁盘或云端更新就放弃写入。

4. **启动即合并**
   启动时同时看本地两槽、云端两槽、备份和快照；文件分四态处理：`MISSING` / `OK` / `CORRUPT` / `NEWER`。任意一份能解开就用它；全都解不开进入只读恢复，绝不初始化空白新档。

5. **只增数据 + 墓碑**
   业务数据按集合并集合并，删除只用墓碑表达；墓碑与数据一起参与合并，旧设备无法把已删除的内容“复活”。

6. **可恢复**
   恢复入口列出可用的历史副本（本地备份 / 云端快照），恢复前强制备份当前槽，恢复后要求重启；同时提供诊断包，便于售后定位。

完整算法、状态机和边界条件见 [`docs/02-safe-save-pattern.md`](docs/02-safe-save-pattern.md)。

---

## 例子

仓库里的 Python 例子只依赖标准库，直接运行即可：

```bash
python3 examples/python/auto_cloud_loss.py   # 复现两条 Auto-Cloud 丢失路径
python3 examples/python/safe_store_demo.py   # 同一组事件，安全模式不丢档
python3 examples/python/merge_tombstone_demo.py  # 只增数据 + 墓碑的合并
```

- `auto_cloud_loss.py`：用最小模型模拟 Auto-Cloud 的“本地缺失 → 删除云端”，按时间线打印每一步的本地/云端状态，并用断言证明 v1 永久丢失。
- `safe_store_demo.py`：A/B 槽、信封修订号、启动合并、备份、只读保护。模拟同样的“删光本地文件”“单槽损坏”“双槽损坏”“旧设备写入”，展示恢复结果。
- `merge_tombstone_demo.py`：两台设备的只增数据如何用墓碑合并，避免旧快照把删除内容带回来。

引擎接入（Steamworks `ISteamRemoteStorage`）与迁移检查清单：
[`docs/03-migration-checklist.md`](docs/03-migration-checklist.md)。

---

## 仓库结构

```text
.
├── README.md
├── docs/
│   ├── 01-auto-cloud-deletion.md      # 问题：Auto-Cloud 的删除语义与两条丢失路径
│   ├── 02-safe-save-pattern.md        # 方案：不变量、读写算法、恢复与状态机
│   ├── 03-migration-checklist.md      # 从 Auto-Cloud 迁移与验收清单
│   └── 04-official-references.md      # Steam 官方文档原文、链接与逐条对照
├── examples/
│   └── python/
│       ├── auto_cloud_loss.py
│       ├── safe_store_demo.py
│       └── merge_tombstone_demo.py
└── LICENSE
```

---

## 适用范围与边界

- 这套模式解决的是“**存档文件被误删 / 崩溃 / 多设备覆盖**”，不解决玩家主动清空进度、作弊改档、磁盘损坏等所有问题；它把“可恢复”做成默认能力。
- 云端副本来自游戏主动写入；如果游戏从未成功写入过，云端也不会有副本。首次运行、离线运行要有本地兜底。
- 生产环境应给存档加密封 / 校验（示例为了可读性只用 JSON + 摘要），并把密钥放在客户端之外或做混淆；加密不能替代多副本。
- Steam 的配额（文件数 / 总容量）、单文件上限和客户端版本行为以 Steamworks 文档与实测为准；快照需要环形轮转，不能无限增长。
- Auto-Cloud 仍适合缓存、日志、可重建的配置；不适合唯一的进度档。

## 参考资料

- [Steam Cloud（Steamworks 文档）](https://partner.steamgames.com/doc/features/cloud)
- [ISteamRemoteStorage 接口](https://partner.steamgames.com/doc/api/ISteamRemoteStorage)
- [FileDelete](https://partner.steamgames.com/doc/api/ISteamRemoteStorage#FileDelete) / [FileForget](https://partner.steamgames.com/doc/api/ISteamRemoteStorage#FileForget) / [FileWrite](https://partner.steamgames.com/doc/api/ISteamRemoteStorage#FileWrite)
- [BeginFileWriteBatch / EndFileWriteBatch](https://partner.steamgames.com/doc/api/ISteamRemoteStorage#BeginFileWriteBatch)
- [Steam 客服：Steam 云（冲突、日志、丢失恢复）](https://help.steampowered.com/en/faqs/view/68d2-35ab-09a9-7678)
- [动态云同步公告](https://steamcommunity.com/groups/steamworks/announcements/detail/3142949576401813670)

## License

MIT，见 [`LICENSE`](LICENSE)。
