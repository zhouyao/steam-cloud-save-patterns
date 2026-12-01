#!/usr/bin/env python3
"""同一组灾难事件，在“A/B 槽 + 修订号 + 多副本”下的结果。

模型：

  * 本地 A/B 两张槽位，覆盖前滚动备份；
  * 云端 A/B 两张同名槽位（模拟 ISteamRemoteStorage，只有游戏写入才变化）；
  * 每个文件带信封：magic + sha256 + JSON（schema/revision/device/data）；
  * 读取：本地 + 云端全部参与，任意一份 OK 就用最高修订，合并后回填本地；
  * 写入：只写较旧/缺失的那张，覆盖前备份，回读校验，再镜像云端；
  * 全坏：进入只读，绝不初始化空白新档；
  * 恢复：修订号越过所有信封头，强制备份，恢复后解除只读。

运行：python3 examples/python/safe_store_demo.py
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path


MAGIC = b"SAFE-SAVE/1\n"
BASE = Path(__file__).resolve().parent / "demo_output" / "safe_store"


# ---------------------------------------------------------------- 信封

def build_envelope(data: dict, revision: int, device: str) -> bytes:
    body = json.dumps(
        {"schema": 1, "revision": revision, "device": device, "data": data},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    digest = hashlib.sha256(body).hexdigest().encode()
    return MAGIC + digest + b"\n" + body


def parse_envelope(raw: bytes) -> dict | None:
    if not raw or not raw.startswith(MAGIC):
        return None
    digest, sep, body = raw[len(MAGIC):].partition(b"\n")
    if not sep or hashlib.sha256(body).hexdigest().encode() != digest:
        return None
    try:
        obj = json.loads(body)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "revision" not in obj or "data" not in obj:
        return None
    return obj


# ---------------------------------------------------------------- 后端

class DirBackend:
    """一个目录就是一个后端；云端后端在生产里换成 ISteamRemoteStorage。"""

    def __init__(self, root: Path, label: str) -> None:
        self.root = Path(root)
        self.label = label

    def available(self) -> bool:
        return True

    def path(self, name: str) -> Path:
        return self.root / name

    def read(self, name: str) -> bytes:
        path = self.path(name)
        return path.read_bytes() if path.is_file() else b""

    def write(self, name: str, raw: bytes) -> bool:
        path = self.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(raw)
        tmp.replace(path)  # 原子改名
        return True

    def timestamp(self, name: str) -> float:
        path = self.path(name)
        return path.stat().st_mtime if path.is_file() else 0.0


class LocalBackend(DirBackend):
    def __init__(self, root: Path) -> None:
        super().__init__(root, "local")
        self.backup_dir = self.root / "backup"

    def backup(self, name: str) -> Path | None:
        raw = self.read(name)
        if not raw:
            return None
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        target = self.backup_dir / f"{Path(name).stem}.{time.time_ns()}.bak"
        target.write_bytes(raw)
        return target

    def backups(self) -> list[Path]:
        if not self.backup_dir.is_dir():
            return []
        return sorted(self.backup_dir.glob("*.bak"), key=lambda p: p.stat().st_mtime)


# ---------------------------------------------------------------- 存储

def merge_payload(left: dict, right: dict) -> dict:
    """只增 + 墓碑：集合取并集，墓碑优先。"""
    items = dict(left.get("items", {}))
    for key, value in right.get("items", {}).items():
        if isinstance(value, int) and isinstance(items.get(key), int):
            items[key] = max(items[key], value)
        else:
            items[key] = value
    tombstones = dict(left.get("tombstones", {}))
    tombstones.update(right.get("tombstones", {}))
    for key in tombstones:
        items.pop(key, None)
    return {
        "items": items,
        "tombstones": tombstones,
        "coins": max(int(left.get("coins", 0)), int(right.get("coins", 0))),
    }


class SlotStore:
    SLOTS = ("slot_a.dat", "slot_b.dat")

    def __init__(self, local: LocalBackend, cloud: DirBackend, device: str = "demo-device") -> None:
        self.local = local
        self.cloud = cloud
        self.device = device
        self.locked = False

    # ------------------------------------------------------------ 读

    def scan(self, include_cloud: bool = True) -> list[dict]:
        rows: list[dict] = []
        backends = [self.local]
        if include_cloud and self.cloud.available():
            backends.append(self.cloud)
        for backend in backends:
            for name in self.SLOTS:
                raw = backend.read(name)
                env = parse_envelope(raw)
                rows.append({
                    "source": backend.label,
                    "name": name,
                    "state": "MISSING" if not raw else ("OK" if env else "CORRUPT"),
                    "revision": int(env["revision"]) if env else 0,
                    "raw": raw,
                    "time": backend.timestamp(name),
                })
        return rows

    def read(self) -> dict:
        rows = self.scan()
        candidates = [row for row in rows if row["state"] == "OK"]
        broken = sum(1 for row in rows if row["state"] == "CORRUPT")

        if not candidates:
            self.locked = broken > 0
            return {
                "status": "CORRUPT" if self.locked else "MISSING",
                "data": None,
                "revision": 0,
                "broken": broken,
            }

        best = max(candidates, key=lambda row: row["revision"])
        merged = dict(parse_envelope(best["raw"])["data"])
        for row in candidates:
            if row is best:
                continue
            merged = merge_payload(merged, parse_envelope(row["raw"])["data"])

        if best["source"] == "cloud":
            self.local.write(best["name"], best["raw"])  # 云端更新：回填本地

        self.locked = False
        return {
            "status": "OK",
            "data": merged,
            "revision": best["revision"],
            "from": best["source"],
            "broken": broken,
        }

    # ------------------------------------------------------------ 写

    def _pick_target(self) -> str:
        local_rows = self.scan(include_cloud=False)
        valid = [row for row in local_rows if row["state"] == "OK"]
        if not valid:
            return self.SLOTS[0]
        if len(valid) == 1:
            names = {row["name"] for row in valid}
            return next(name for name in self.SLOTS if name not in names)
        left, right = valid
        if left["revision"] != right["revision"]:
            return left["name"] if left["revision"] < right["revision"] else right["name"]
        return left["name"] if left["time"] <= right["time"] else right["name"]

    def write(self, data: dict, local_revision: int) -> int | None:
        if self.locked:
            print("    写入被拒绝：当前处于只读保护")
            return None

        rows = self.scan()
        valid = [row for row in rows if row["state"] == "OK"]
        any_file = any(row["state"] != "MISSING" for row in rows)

        if not valid and any_file:
            self.locked = True
            print("    写入被拒绝：有副本但全部解不开，进入只读保护")
            return None

        disk_max = max((row["revision"] for row in valid), default=-1)
        if disk_max > local_revision:
            print(f"    写入被拒绝：磁盘修订 {disk_max} 高于调用方 {local_revision}")
            return None

        target = self._pick_target()
        next_revision = max(disk_max, local_revision) + 1
        sealed = build_envelope(data, next_revision, self.device)

        self.local.backup(target)  # 覆盖前备份
        if not self.local.write(target, sealed):
            return None

        verify = parse_envelope(self.local.read(target))
        if not verify or verify["revision"] != next_revision:
            print("    回读校验失败：另一张槽位仍然完整")
            return None

        if self.cloud.available():
            self.cloud.write(target, sealed)  # 云端失败不影响本地成功
        return next_revision

    # ------------------------------------------------------------ 恢复

    def restore(self, raw: bytes, source_revision: int) -> int | None:
        env = parse_envelope(raw)
        if not env:
            return None
        floor = max(
            [source_revision]
            + [row["revision"] for row in self.scan() if row["state"] == "OK"]
        )
        target = self._pick_target()
        self.local.backup(target)  # 恢复前也强制备份
        next_revision = floor + 1
        sealed = build_envelope(env["data"], next_revision, self.device)
        if not self.local.write(target, sealed):
            return None
        verify = parse_envelope(self.local.read(target))
        if not verify or verify["revision"] != next_revision:
            return None
        self.locked = False
        if self.cloud.available():
            self.cloud.write(target, sealed)
        return next_revision

    def restore_latest_backup(self) -> int | None:
        for path in reversed(self.local.backups()):
            env = parse_envelope(path.read_bytes())
            if env:
                return self.restore(path.read_bytes(), int(env["revision"]))
        return None


# ---------------------------------------------------------------- 场景

def reset(name: str) -> Path:
    root = BASE / name
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    return root


def make_store(name: str) -> SlotStore:
    root = reset(name)
    return SlotStore(LocalBackend(root / "local"), DirBackend(root / "cloud", "cloud"))


def dump(store: SlotStore, label: str) -> None:
    print(f"  [{label}] locked={store.locked}")
    for row in store.scan():
        print(f"    {row['source']:5s} {row['name']:12s} {row['state']:8s} rev={row['revision']}")


def main() -> None:
    print("安全存档模式演示")
    print(f"输出目录: {BASE}")

    # 1. 正常写入 + 云端镜像
    print("\n=== 1. 正常写入：A/B 轮换 + 云端镜像 ===")
    store = make_store("normal")
    rev = store.write({"coins": 1, "items": {"hat": 1}, "tombstones": {}}, 0)
    rev2 = store.write({"coins": 2, "items": {"hat": 1, "ball": 1}, "tombstones": {}}, rev)
    print(f"  写入修订: {rev} -> {rev2}")
    dump(store, "写入后")
    loaded = store.read()
    print(f"  读取: status={loaded['status']} rev={loaded['revision']} data={loaded['data']}")
    assert loaded["status"] == "OK" and loaded["data"]["coins"] == 2

    # 2. 强杀 + 删光本地（含备份）
    print("\n=== 2. 进程被强杀 → 删光本地目录（含备份）→ 再启动 ===")
    shutil.rmtree(store.local.root)
    print("  已删除本地整个目录；云端未动")
    loaded = store.read()
    print(f"  读取: status={loaded['status']} rev={loaded['revision']} from={loaded.get('from')}")
    assert loaded["status"] == "OK" and loaded["data"]["coins"] == 2
    assert store.local.read("slot_a.dat") or store.local.read("slot_b.dat"), "云端副本应回填本地"
    print("  结论：本地全丢，仍从云端副本恢复，并回填本地。")

    # 3. 单槽损坏
    print("\n=== 3. 本地 A 槽损坏：B 槽胜出 ===")
    store.local.write("slot_a.dat", b"garbage")
    loaded = store.read()
    print(f"  读取: status={loaded['status']} rev={loaded['revision']} broken={loaded['broken']}")
    assert loaded["status"] == "OK" and loaded["data"]["coins"] == 2
    print("  结论：A 坏不影响读取，B 继续提供完整数据。")

    # 4. 双槽全坏 → 只读 → 从备份恢复
    print("\n=== 4. 本地与云端 A/B 全坏：只读，随后从本地备份恢复 ===")
    rev3 = store.write({"coins": 3, "items": {"hat": 1, "ball": 1}, "tombstones": {}}, 2)
    print(f"  再写一次，制造可用的滚动备份: rev={rev3}")
    store.local.backup("slot_a.dat")  # 手动留一份有效备份
    for backend in (store.local, store.cloud):
        for name in store.SLOTS:
            backend.write(name, b"broken")
    loaded = store.read()
    dump(store, "全坏后读取")
    print(f"  读取: status={loaded['status']} locked={store.locked}")
    assert loaded["status"] == "CORRUPT" and store.locked
    refused = store.write({"coins": 99, "items": {}, "tombstones": {}}, rev3 or 0)
    assert refused is None
    restored = store.restore_latest_backup()
    print(f"  从最新备份恢复: rev={restored}")
    loaded = store.read()
    print(f"  恢复后读取: status={loaded['status']} rev={loaded['revision']}")
    assert restored is not None and loaded["status"] == "OK" and not store.locked
    print("  结论：全坏不会初始化新档；恢复后修订号越过所有信封头。")

    # 5. 旧设备写入被拒绝
    print("\n=== 5. 旧设备/旧快照尝试写入：修订号门禁拒绝 ===")
    stale = store.write({"coins": 0, "items": {}, "tombstones": {}}, (restored or 1) - 1)
    print(f"  旧 revision 写入结果: {stale}")
    assert stale is None
    print("  结论：旧数据不会覆盖新进度。")

    print("\n全部断言通过。")


if __name__ == "__main__":
    main()
