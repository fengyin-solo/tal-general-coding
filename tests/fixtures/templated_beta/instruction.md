# 恢复冷链温度回传重建程序

区域冷库的温度回传记录在一次批次落盘中断后需要重新整理。当前入口会把错误修订或不合法的回传串写入产物，也没有在失败时保护上一版结果。请检查现场数据与 `/app/rebuild_coldchain.py`，恢复能够重复运行的冷链回传重建能力。

固定运行方式：

```bash
python3 /app/rebuild_coldchain.py --root /data
```

`--root` 指向现场目录，日常批次会使用不同的绝对路径。输入由固定 seed `44817` 的仿真生成器产生，不代表真实冷库或货主；生成说明位于 `/data/DATA_SOURCE.txt`。程序只能使用 Python 3.13 标准库，不得改写输入文件。

## 输入契约

```text
config.json:
  exact keys: max_transit_minutes, max_chill_minutes, min_gap_minutes, through_batch
  types: nonnegative JSON integers; booleans are not integers
  range: through_batch >= 1
```

## 输出契约

同一输入和相同起始状态连续运行两次必须成功，产物逐字节一致。
被拒绝的记录不更新该冷库的上一段已接收回传。
