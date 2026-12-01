# Steam 官方文档与说明

本文把仓库里的结论逐条对到 Steamworks 官方文档。引用以 2026-12-02 抓取的英文 / 中文页面为准；Steam 的文档和客户端行为会更新，关键结论请在自己的 AppID 上复测。

## 1. 文档索引

| 主题 | 官方链接 | 与本仓库的关系 |
|---|---|---|
| Steam 云总览 / Auto-Cloud | <https://partner.steamgames.com/doc/features/cloud> | Auto-Cloud 的同步时机、配额、文件大小限制 |
| ISteamRemoteStorage | <https://partner.steamgames.com/doc/api/ISteamRemoteStorage> | 显式读写的全部 API，含 FileDelete / FileForget |
| FileDelete | <https://partner.steamgames.com/doc/api/ISteamRemoteStorage#FileDelete> | 证明“删除会传播到云端” |
| FileForget | <https://partner.steamgames.com/doc/api/ISteamRemoteStorage#FileForget> | 从云端移除但保留本地，配额不足时的官方建议 |
| FileWrite | <https://partner.steamgames.com/doc/api/ISteamRemoteStorage#FileWrite> | 覆盖语义、100 MB 上限、配额错误 |
| FileReadAsync / FileWriteAsync | <https://partner.steamgames.com/doc/api/ISteamRemoteStorage#FileReadAsync> | 同步 IO 会阻塞，官方建议异步版本 |
| BeginFileWriteBatch / EndFileWriteBatch | <https://partner.steamgames.com/doc/api/ISteamRemoteStorage#BeginFileWriteBatch> | 把多文件写入包装成一次状态变更 |
| 动态云同步 | <https://partner.steamgames.com/doc/features/cloud>（Dynamic Cloud Sync 一节） | Steam Deck 挂起 / 唤醒期间的同步与回调 |
| 动态云同步公告 | <https://steamcommunity.com/groups/steamworks/announcements/detail/3142949576401813670> | 功能意图与接入指南 |
| Steam 客服：Steam 云 | <https://help.steampowered.com/en/faqs/view/68d2-35ab-09a9-7678> | 冲突、日志位置、丢失后基本无法恢复 |

## 2. 官方原话（节选与转述）

### 2.1 Auto-Cloud 的同步方式

> “Steam 自动云是 Steam 云 API 的替代品，无需编写代码或以任何方式修改游戏，应用即可使用 Steam 云。您只需指定出想要保存到云上的文件组。Steam 将在应用程序启动和退出时自动同步文件组。”
>
> “Steam 自动云……虽然上手快速简便，但缺乏 Steam 云 API 提供的灵活性。”
>
> —— Steam 云文档，Steam 自动云一节

> “在每次会话开始前和结束后，Steam 会为用户同步您游戏的 Steam 云文件；……任何在会话期间发生改变的匹配文件都会在会话结束后立即上传至云存储。”
>
> —— Steam 云文档，注意事项和最佳实践

这两段说明了 Auto-Cloud 的模型：**配置的文件组 = 这份存档的全部内容**，客户端在启动 / 退出时同步。它没有“对象”概念，也没有版本号；本地文件组是同步的输入。

### 2.2 删除是一种会同步的状态

> “从本地磁盘中删除一个文件，并将该删除传播到云端。此函数应该只在用户主动删除文件时使用。”
>
> —— ISteamRemoteStorage::FileDelete

这条是 Cloud API 的说明，但它证明了 Steam 的同步模型把“删除”当作一种需要传播的状态。Auto-Cloud 作为“无需改代码的镜像方案”，同样必须把本地缺失传播出去，否则多设备上的删除永远无法收敛。

> **需要说明的是**：公开的 Auto-Cloud 文档没有逐字写出“本地文件缺失 → 删除云端副本”。这个结论来自它的镜像模型和实测（见 [`01-auto-cloud-deletion.md`](01-auto-cloud-deletion.md)）。不同客户端版本的具体表现可能不同，上线前请用自己的 AppID 复测。

### 2.3 云端存档丢失后，官方基本无法恢复

> “Because of the automated nature of cloud synchronization, Steam Support has a limited ability to address issues with the cloud. If any saves or other data have been lost, it is not likely that we will be able to recover them.”
>
> “Steam Support can provide further clarification on how the Cloud system works, but they cannot recover lost saves or assist in resolving cloud conflicts.”
>
> —— Steam Support, Steam Cloud

这直接说明：**不能把“联系客服找回”当作存档策略的一部分**。可恢复性必须在游戏侧实现。

### 2.4 删除 / 遗忘接口的语义

> “将文件从远程存储删除，但保留在本地磁盘上，且仍能从 API 访问。”
>
> “当您的云空间不够时，您可以使用此函数，使对 FileWrite 的调用继续进行，而无需用户删除文件。”
>
> —— ISteamRemoteStorage::FileForget

- `FileDelete`：删本地 + 传播删除到云端；
- `FileForget`：从云端移除，但保留本地，文件仍可从 API 访问；
- 两者都不适合“玩家进度档”的日常写入路径。本方案不使用它们。

### 2.5 写入、覆盖与配额

> “创建一个新文件，将字节写入文件，再关闭文件。目标文件若已存在，将被覆盖。”
>
> —— ISteamRemoteStorage::FileWrite

> “100MB：调用 ISteamRemoteStorage::FileWrite 或 ISteamRemoteStorage::FileWriteStreamWriteChunk 的大小上限。”
>
> “256MB：可能会造成所选择的存储终结点对用户的位置而言并非最佳，对上传/下载性能带来消极影响。”
>
> —— Steam 云文档，文件大小限制

> “要设置 Steam 云，您必须在……设置『每个用户的字节配额』与『每个用户的文件数量配额』选项。此配额按用户、按游戏在每款启用云的游戏上强制执行。”
>
> —— Steam 云文档，初始设置

对本方案的影响：

- 单次 `FileWrite` 有 100 MB 上限；存档应远小于这个值；
- 配额按“用户 × 游戏”计算，快照 / 备份必须有保留上限；
- `FileWrite` 是覆盖语义，不能靠它保留历史；历史要靠多槽位 / 快照实现。

### 2.6 同步 IO 会阻塞

> “这是一个同步调用，因此将阻止您调用磁盘 IO 的线程，也将阻止 SteamAPI，这可能导致您应用程序中的其他线程受阻。……我们建议使用此 API 的异步版本，即 FileReadAsync。”
>
> —— ISteamRemoteStorage::FileRead

> “我们建议使用此 API 的异步版本，即 FileWriteAsync。”
>
> —— ISteamRemoteStorage::FileWrite

存档写入如果发生在主线程，应优先使用异步版本，或把同步调用放到后台线程；否则云盘繁忙时会出现卡顿。

### 2.7 把多文件写入包装成一次状态变更

> “和 EndFileWriteBatch 一起使用来包装一组本地文件写入/删除，这些写入/删除应被视为单个状态更改的一部分。……这些函数会提示 Steam，而 Steam 会帮助其管理应用的云文件。使用这些函数并非必须，不过使用它们会更加可靠。”
>
> —— ISteamRemoteStorage::BeginFileWriteBatch

A/B 双槽写入、槽位 + 索引更新这类操作，应该用 `BeginFileWriteBatch` / `EndFileWriteBatch` 包起来，让 Steam 把它们视为一次状态变更，而不是中间态。

### 2.8 动态云同步（Steam Deck）

> “Steam 云现支持动态同步——在应用程序会话期间，Steam 云上出现的更改可以下载至本地电脑。目前的典型用例是 Steam Deck 上挂起的游戏会话。……当唤醒 Steam Deck 设备时，Steam 就会将更改同步至该设备，并向应用程序发送本地文件已更新的通知。”
>
> —— Steam 云文档，动态云同步

> “请注意，不管应用程序是使用 ISteamRemoteStorage API 还是自动云来管理文件，都可使用此功能。”
>
> —— 同上

需要处理：

- `RemoteStorageLocalFileChange_t` 回调；
- `GetLocalFileChangeCount` / `GetLocalFileChange` 枚举变化（更新和删除）；
- `BeginFileWriteBatch` / `EndFileWriteBatch`，让挂起期间的同步更可靠。

对本方案的影响：运行中云端可能被其他设备更新；不能假设“内存里的存档永远是最新的”。动态同步场景下，启动 / 唤醒时要重新读副本并按修订号仲裁。

## 3. 官方文档与方案的对应关系

| 方案中的做法 | 官方依据 |
|---|---|
| 进度档不用 Auto-Cloud | Auto-Cloud 是“文件组镜像”，缺乏 API 的灵活性；删除会作为同步状态传播 |
| 不调用 FileDelete / FileForget | FileDelete 会传播删除；FileForget 会让云端停止跟踪 |
| 多槽位 + 快照 | FileWrite 是覆盖语义，单文件没有历史；官方建议拆分文件、控制大小 |
| 修订号仲裁 | 官方没有内置冲突版本号；冲突窗口只按时间让玩家选，不能自动判断内容新旧 |
| 异步 / 批量写入 | FileRead / FileWrite 同步会阻塞；Begin/EndFileWriteBatch 更可靠 |
| 不依赖客服找回 | Steam Support 明确表示基本无法恢复丢失的云存档 |
| 动态同步回调 | Steam Deck 挂起 / 唤醒会改变本地文件，需要处理 LocalFileChange |

## 4. 官方没有提供的能力

- **云端历史 / 版本回滚**：官方 API 没有“列出历史版本”或“恢复到某个修订”的接口；
- **冲突内容的自动合并**：客户端只提供冲突窗口让玩家按时间选；
- **误删恢复**：客服明确表示基本无法恢复；
- **“这次缺失是意外的”信号**：Auto-Cloud 没有这个 API，游戏也无法在客户端同步前拦截。

这些空白正是本仓库用“多副本 + 修订号 + 只增数据 + 恢复入口”补上的部分。

## 5. 引用格式

文档中的链接统一指向 Steamworks 官方文档（英文 canonical 路径；中文页面在 URL 后加 `?l=schinese`）。抓取日期：2026-12-02。
