# 迁移与验收清单

从 Auto-Cloud 迁移到显式 Remote Storage，最容易踩的坑不是代码，而是**两套路径重叠**：旧的 Auto-Cloud 规则还在盯着存档目录，新代码把文件写到同一个目录，客户端仍然会把“本地缺失”同步成删除。

## 1. 先隔离路径

```text
旧（Auto-Cloud 规则）:  saves/
新（显式 Remote Storage）: saves_v2/  或  vault/
```

- 新目录**不要**落在旧 Auto-Cloud 的路径规则里；
- 旧目录先保留，不要删；
- 确认新目录没有被任何 Auto-Cloud 规则覆盖，再开始写入。

迁移顺序：

1. 发布带新代码的版本，新代码写 `saves_v2/`，旧目录只读；
2. 启动时如果新槽位都不存在、旧目录有文件，读取旧档 → 写入新槽位（revision = 1）；
3. 旧目录保留至少一个版本周期，确认没有回滚需求后再清理；
4. 最后在 Steamworks 后台关闭旧 Auto-Cloud 规则（或把它指向缓存目录）。

## 2. 引擎接入

### Steamworks 原生 API

```cpp
// 读：先问大小，再读
uint32 size = SteamRemoteStorage()->GetFileSize("saves_v2/v1/slot_a.dat");
std::vector<uint8_t> buf(size);
int32 read = SteamRemoteStorage()->FileRead("saves_v2/v1/slot_a.dat", buf.data(), size);

// 写：只有这一步会改变云端
SteamRemoteStorage()->FileWrite("saves_v2/v1/slot_a.dat", data.data(), data.size());

// 存在性
bool exists = SteamRemoteStorage()->FileExists("saves_v2/v1/slot_a.dat");
```

**不要调用**：

- `FileDelete`：会真的删除云端文件；
- `FileForget`：会让云端停止跟踪该文件，等价于放弃这份副本。

逻辑删除请写进数据（墓碑），不要落到文件系统。

### Godot（GodotSteam）

不同 GodotSteam 版本的 `fileRead` 返回值可能是 `PackedByteArray` 或带 `buf` 的字典，以所用版本文档为准。思路一致：

```gdscript
func read_remote(path: String) -> PackedByteArray:
    if not Steam.fileExists(path):
        return PackedByteArray()
    var size := Steam.getFileSize(path)
    if size <= 0:
        return PackedByteArray()
    # 按版本取返回值
    return Steam.fileRead(path, size)

func write_remote(path: String, bytes: PackedByteArray) -> bool:
    return Steam.fileWrite(path, bytes, bytes.size())
```

### Unity（Steamworks.NET）

```csharp
byte[] Read(string path) {
    if (!SteamRemoteStorage.FileExists(path)) return null;
    int size = SteamRemoteStorage.GetFileSize(path);
    var buf = new byte[size];
    int read = SteamRemoteStorage.FileRead(path, buf, size);
    return read == size ? buf : null;
}

bool Write(string path, byte[] data) =>
    SteamRemoteStorage.FileWrite(path, data, data.Length);
```

## 3. 写入顺序

每次保存：

1. 备份目标槽位（覆盖前）；
2. 写本地临时文件 → 原子改名；
3. 回读校验信封与修订号；
4. 写云端同名槽位；
5. 云端失败不回滚本地，下次启动/退出补推。

启动：

1. 读本地 A/B + 云端 A/B；
2. 任意 OK 就取最高修订并合并；
3. 选中的是云端副本时，回填本地；
4. 全坏进入只读，绝不初始化新档。

## 4. 验收用例

在测试 AppID / 测试账号上逐条执行：

- [ ] 正常写入 → 退出 → 重启，数据一致；
- [ ] 写入过程中强杀（`kill -9` / 任务管理器结束进程），重启后至少一张槽位可读；
- [ ] 删除本地整个新目录（含备份），重启后从云端回填；
- [ ] 手动损坏 A 槽，重启后用 B 槽；
- [ ] 手动损坏 A/B 两槽，重启进入只读，恢复入口可用；
- [ ] 用旧备份恢复，恢复后修订号高于本地和云端所有信封；
- [ ] 旧设备 / 旧快照尝试写入，被修订号门禁拒绝；
- [ ] 断网启动 + 本地有档：正常玩，联网后云端补推；
- [ ] 断网启动 + 本地无档 + 云端有历史：不要初始化新档（只读 / 等待 / 明确提示）；
- [ ] 连续玩多天，快照数量有上限，不无限增长；
- [ ] 关闭 Auto-Cloud 后，本地删除文件不会再影响云端。

## 5. 回滚方案

- 新代码写新目录，旧目录不动；回滚时旧版本仍能读旧目录；
- 新目录的格式带 `schema`，旧版本看到更高 schema 应拒绝写入而不是清空；
- 保留旧 Auto-Cloud 规则一段时间，但确保它**不覆盖新目录**。

## 6. 上线前检查

- [ ] 代码里搜索 `FileDelete` / `FileForget` / `remove` / `unlink`，确认没有存档删除路径；
- [ ] 确认新目录不在 Auto-Cloud 规则内；
- [ ] 确认备份 / 快照有保留上限；
- [ ] 确认恢复入口有二次确认与“恢复前备份”；
- [ ] 确认诊断包不包含明文密钥；
- [ ] 确认崩溃上报能带上传修订号与副本状态（不带上明文存档）。

迁移中涉及的具体 API 语义与官方原文见 [`04-official-references.md`](04-official-references.md)。
