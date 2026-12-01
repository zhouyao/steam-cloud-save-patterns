# Python 例子

只依赖 Python 3.10+ 标准库，不需要 Steam 客户端，也不会访问真实存档。

```bash
python3 auto_cloud_loss.py
python3 safe_store_demo.py
python3 merge_tombstone_demo.py
```

- `auto_cloud_loss.py`：最小 Auto-Cloud 模型，按时间线复现两条丢失路径。脚本会用断言确认 v1 在本地和云端同时消失。
- `safe_store_demo.py`：A/B 槽、信封修订号、启动回填、备份恢复、只读保护。模拟“强杀 + 删光本地”“单槽损坏”“全坏”“旧设备写入”，全部断言通过。
- `merge_tombstone_demo.py`：两台设备的只增数据如何用墓碑合并，旧快照不会复活已删除内容。

运行后会在 `demo_output/` 下生成模拟目录，方便对照每一步的本地/云端文件状态；这个目录已被 `.gitignore` 忽略，可以随时删除。

这些脚本是**教学模型**：没有加密、没有真实 Steam API、没有并发和多线程。生产实现请参考 [`docs/02-safe-save-pattern.md`](../../docs/02-safe-save-pattern.md) 和 [`docs/03-migration-checklist.md`](../../docs/03-migration-checklist.md)。
