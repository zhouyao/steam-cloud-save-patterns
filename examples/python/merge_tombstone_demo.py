#!/usr/bin/env python3
"""只增数据 + 墓碑：两台设备如何合并且不“复活”已删除内容。

规则：
  * items 取并集，同名取较大值（按业务定义）；
  * tombstones 取并集；
  * 墓碑优先：只要墓碑里有这个 key，item 就不进入结果；
  * 合并后的 revision = max(两边) + 1。

运行：python3 examples/python/merge_tombstone_demo.py
"""

from __future__ import annotations

import json


def merge(left: dict, right: dict) -> dict:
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
        "revision": max(int(left.get("revision", 0)), int(right.get("revision", 0))) + 1,
        "items": items,
        "tombstones": tombstones,
    }


def show(label: str, state: dict) -> None:
    print(f"{label}:")
    print("  " + json.dumps(state, ensure_ascii=False, sort_keys=True))


def main() -> None:
    # 设备 A：有帽子、球，没有删除记录
    device_a = {
        "revision": 3,
        "items": {"hat": 1, "ball": 1},
        "tombstones": {},
    }
    # 设备 B：多了宝石，删掉了球（墓碑）
    device_b = {
        "revision": 4,
        "items": {"hat": 1, "ball": 2, "gem": 1},
        "tombstones": {"ball": 5},
    }

    show("设备 A", device_a)
    show("设备 B", device_b)

    merged = merge(device_a, device_b)
    show("合并结果", merged)
    assert merged["revision"] == 5
    assert "ball" not in merged["items"], "墓碑应阻止球被复活"
    assert merged["items"] == {"hat": 1, "gem": 1}

    # 旧设备 A 再次用旧快照写入：球仍然不能复活
    stale = merge(merged, device_a)
    show("旧设备 A 再次合并", stale)
    assert "ball" not in stale["items"]

    print("\n全部断言通过：删除由墓碑表达，旧快照无法复活已删除内容。")


if __name__ == "__main__":
    main()
