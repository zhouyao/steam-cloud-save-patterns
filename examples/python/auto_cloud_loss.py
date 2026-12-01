#!/usr/bin/env python3
"""复现 Steam Auto-Cloud 的两条存档丢失路径。

这不是 Steam 的源码，而是一个只保留关键语义的最小模型：

  * 配置的根目录里，本地文件是“真相”；
  * 同步时本地有、云端没有（或不同）→ 上传；
  * 本地没有、云端有 → 判定为“玩家删除”，删除云端；
  * 没有历史、没有墓碑、没有撤销。

运行：python3 examples/python/auto_cloud_loss.py
"""

from __future__ import annotations

import shutil
from pathlib import Path


V1 = "progress=1\ncoins=10\n"
V2 = "progress=2\ncoins=0\n"
BASE = Path(__file__).resolve().parent / "demo_output" / "auto_cloud"


class AutoCloud:
    """最小 Auto-Cloud 模型：本地目录 + 云端目录，同步时以本地为准。"""

    def __init__(self, root: Path) -> None:
        self.local = root / "local"
        self.cloud = root / "cloud"
        self.local.mkdir(parents=True, exist_ok=True)
        self.cloud.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _files(root: Path) -> set[Path]:
        return {p.relative_to(root) for p in root.rglob("*") if p.is_file()}

    def save(self, name: str, text: str) -> None:
        path = self.local / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def delete_local(self, name: str) -> None:
        (self.local / name).unlink(missing_ok=True)

    def sync(self) -> list[str]:
        """关键：本地缺失的文件会在云端被删除。"""
        actions: list[str] = []
        local_files = self._files(self.local)
        cloud_files = self._files(self.cloud)
        for rel in sorted(local_files | cloud_files):
            src = self.local / rel
            dst = self.cloud / rel
            if src.exists():
                if not dst.exists() or dst.read_bytes() != src.read_bytes():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    actions.append(f"上传 {rel}")
            else:
                dst.unlink(missing_ok=True)
                actions.append(f"删除云端 {rel}")
        return actions

    def state(self, label: str) -> None:
        def dump(root: Path) -> str:
            files = sorted(self._files(root))
            if not files:
                return "（空）"
            return ", ".join(
                f"{p}={ (root / p).read_text(encoding='utf-8').strip().replace(chr(10), ' | ') }"
                for p in files
            )

        print(f"  [{label}]")
        print(f"    本地: {dump(self.local)}")
        print(f"    云端: {dump(self.cloud)}")


def reset(name: str) -> Path:
    root = BASE / name
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    return root


def scenario_1() -> None:
    print("\n=== 路径 1：崩溃 → 删除本地 → 再启动 ===")
    cloud = AutoCloud(reset("crash_then_delete"))

    cloud.save("save.json", V1)
    cloud.sync()
    cloud.state("正常退出后：本地 v1，云端 v1")

    # 游戏崩溃：没有退出写回，本地和云端都还是 v1。
    cloud.state("游戏崩溃（什么都没发生）")

    # 玩家删除本地存档。
    cloud.delete_local("save.json")
    cloud.state("玩家删除本地 save.json：云端 v1 还在")

    # 再次启动：Steam 客户端在游戏读取之前同步。
    actions = cloud.sync()
    print(f"  启动同步动作: {actions}")
    cloud.state("启动同步之后：云端 v1 已被删除")

    # 游戏看到本地和云端都没有存档，初始化新档。
    cloud.save("save.json", V2)
    cloud.sync()
    cloud.state("新档 v2 上传后")

    assert not (cloud.cloud / "save.json").exists() or (cloud.cloud / "save.json").read_text() == V2
    assert V1 not in (cloud.cloud / "save.json").read_text()
    print("  结论：v1 在本地和云端都已不存在，永久丢失。")


def scenario_2() -> None:
    print("\n=== 路径 2：运行期间删除 → 进程没有写回 ===")
    cloud = AutoCloud(reset("kill_while_running"))

    cloud.save("save.json", V1)
    cloud.sync()
    cloud.state("启动后：本地 v1，云端 v1")

    # 游戏运行中，玩家删除本地存档。
    cloud.delete_local("save.json")
    cloud.state("运行中删除本地：进程还没写回")

    # 强杀 / 崩溃：没有退出钩子，本地保持缺失。
    cloud.state("进程被强杀（没有写回）")

    actions = cloud.sync()
    print(f"  下次启动同步动作: {actions}")
    cloud.state("启动同步之后：与路径 1 相同")

    cloud.save("save.json", V2)
    cloud.sync()
    cloud.state("新档 v2 上传后")

    assert (cloud.cloud / "save.json").read_text() == V2
    print("  结论：与路径 1 相同，v1 永久丢失。")


def scenario_3() -> None:
    print("\n=== 附加：同目录里的 .bak 也救不了 ===")
    cloud = AutoCloud(reset("bak_inside_root"))

    cloud.save("save.json", V1)
    cloud.save("save.json.bak", V1)
    cloud.sync()
    cloud.state("正常退出：主档和 .bak 都在")

    cloud.delete_local("save.json")
    cloud.delete_local("save.json.bak")
    actions = cloud.sync()
    print(f"  启动同步动作: {actions}")
    cloud.state("启动同步之后：主档和 .bak 都被删")

    assert not (cloud.cloud / "save.json").exists()
    assert not (cloud.cloud / "save.json.bak").exists()
    print("  结论：只要 .bak 还在 Auto-Cloud 的路径规则里，它就会跟着主档一起被删。")


def main() -> None:
    print("Auto-Cloud 丢失路径复现（最小模型）")
    print(f"输出目录: {BASE}")
    scenario_1()
    scenario_2()
    scenario_3()
    print("\n全部断言通过：两条路径都会导致原档在云端和本地同时消失。")


if __name__ == "__main__":
    main()
