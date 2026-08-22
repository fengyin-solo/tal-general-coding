#!/usr/bin/env python3
"""基于用户改后的 init.xlsx 重新注入脏数据（保留业务外观）

用法：
    python inject_dirty.py <input.xlsx> <output.xlsx> [--seed 42]

适用场景：用户手工调整了 init.xlsx 的商品/城市/金额等业务外观，但把脏数据维度改没了。
这个脚本会保留用户改后的业务外观，重新注入：重复订单 / 多格式金额 / 多格式时间 / 城市别名 / 状态别名 / 幽灵退款 / 真实对账差异 / 边界情况。
"""
import argparse
import random
import re
from datetime import datetime, timedelta
from openpyxl import load_workbook


CITY_ALIASES = {
    "北京": ["北京市", "beijing", "BJ", "Bei Jing", "Beijing"],
    "上海": ["上海市", "shanghai", "SH", "Shang Hai", "Shanghai"],
    "广州": ["广州市", "guangzhou", "GZ", "Guang Zhou", "Canton"],
    "深圳": ["深圳市", "shenzhen", "SZ", "Shen Zhen", "Shenzhen"],
    "杭州": ["杭州市", "hangzhou", "HZ", "Hang Zhou", "Hangzhou"],
    "成都": ["成都市", "chengdu", "CD", "Cheng Du", "Chengdu"],
    "武汉": ["武汉市", "wuhan", "WH", "Wu Han", "Wuhan"],
    "西安": ["西安市", "xian", "XA", "Xi An", "Xi'an"],
    "南京": ["南京市", "nanjing", "NJ", "Nan Jing", "Nanjing"],
    "重庆": ["重庆市", "chongqing", "CQ", "Chong Qing", "Chongqing"],
    "苏州": ["苏州市", "suzhou", "SZ2", "Su Zhou", "Suzhou"],
    "天津": ["天津市", "tianjin", "TJ", "Tian Jin", "Tianjin"],
    "长沙": ["长沙市", "changsha", "CS", "Chang Sha", "Changsha"],
    "郑州": ["郑州市", "zhengzhou", "ZZ", "Zheng Zhou", "Zhengzhou"],
    "青岛": ["青岛市", "qingdao", "QD", "Qing Dao", "Qingdao"],
    "沈阳": ["沈阳市", "shenyang", "SY", "Shen Yang", "Shenyang"],
    "宁波": ["宁波市", "ningbo", "NB", "Ning Bo", "Ningbo"],
    "昆明": ["昆明市", "kunming", "KM", "Kun Ming", "Kunming"],
    "大连": ["大连市", "dalian", "DL", "Da Lian", "Dalian"],
    "厦门": ["厦门市", "xiamen", "XM", "Xia Men", "Xiamen"],
}

STATUS_ALIASES = {
    "已完成": ["已完结", "COMPLETE", "已完成 ", "Complete", "done"],
    "已取消": ["Cancelled", "cancelled", "CANCEL", "取消"],
    "退款中": ["refunding", "REFUNDING", "退款审核中", "Refund Pending"],
}


def dirty_amount(amount):
    style = random.choices([0, 1, 2, 3, 4, 5, 6, 7], weights=[50, 12, 12, 8, 8, 5, 3, 2])[0]
    if style == 0: return amount
    elif style == 1: return f"{amount:,.2f}"
    elif style == 2: return f"¥{amount:.2f}"
    elif style == 3: return f"{amount:.2f}元"
    elif style == 4: return f" {amount:.2f} "
    elif style == 5: return None
    elif style == 6: return "N/A"
    elif style == 7: return "待定"
    return amount


def dirty_time(dt_str):
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return dt_str
    style = random.choices([0, 1, 2, 3, 4, 5], weights=[50, 15, 10, 8, 10, 7])[0]
    if style == 0: return dt.strftime("%Y-%m-%d %H:%M:%S")
    elif style == 1: return dt.strftime("%Y/%m/%d %H:%M:%S")
    elif style == 2: return dt.strftime("%m-%d-%Y %H:%M")
    elif style == 3:
        s = dt.strftime("%b %d, %Y %H:%M")
        return re.sub(r"\b0+(\d)", r"\1", s)
    elif style == 4: return dt.strftime("%Y.%m.%d %H:%M:%S")
    elif style == 5: return dt.strftime("%Y年%m月%d日 %H:%M")
    return dt_str


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", help="用户改后的 init.xlsx")
    parser.add_argument("output", help="注入脏数据后的输出路径")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--n-dup-orders", type=int, default=30, help="选多少个订单号加重复")
    parser.add_argument("--n-ghost", type=int, default=5, help="幽灵退款数")
    parser.add_argument("--city-dirty-rate", type=float, default=0.30, help="城市脏化概率")
    parser.add_argument("--status-dirty-rate", type=float, default=0.25, help="状态脏化概率")
    parser.add_argument("--amount-dirty-rate", type=float, default=0.50, help="金额脏化概率")
    parser.add_argument("--time-dirty-rate", type=float, default=0.50, help="时间脏化概率")
    args = parser.parse_args()

    random.seed(args.seed)

    wb = load_workbook(args.input)
    ws_main = wb["订单主表"]
    ws_refund = wb["退款流水"]
    ws_recon = wb["支付渠道对账"]

    # 读出现有数据
    main_rows = []
    for row in ws_main.iter_rows(min_row=2, values_only=True):
        if row[0] is None: continue
        main_rows.append(list(row))

    refund_rows = []
    for row in ws_refund.iter_rows(min_row=2, values_only=True):
        if row[0] is None: continue
        refund_rows.append(list(row))

    recon_rows = []
    for row in ws_recon.iter_rows(min_row=2, values_only=True):
        if row[0] is None: continue
        recon_rows.append(list(row))

    print(f"原主表行数: {len(main_rows)}")
    print(f"原退款行数: {len(refund_rows)}")
    print(f"原对账行数: {len(recon_rows)}")

    # Step 1: 字段脏化（保留业务外观，只改格式）
    new_main_rows = []
    for row in main_rows:
        oid, dt_str, city, cat, prod, price, qty, paid, status, pay, update_time = row
        if random.random() < args.city_dirty_rate and city in CITY_ALIASES:
            city = random.choice(CITY_ALIASES[city])
        if random.random() < args.status_dirty_rate and status in STATUS_ALIASES:
            status = random.choice(STATUS_ALIASES[status])
        if random.random() < args.amount_dirty_rate and isinstance(paid, (int, float)):
            paid = dirty_amount(paid)
        if random.random() < args.time_dirty_rate:
            dt_str = dirty_time(dt_str)
        new_main_rows.append([oid, dt_str, city, cat, prod, price, qty, paid, status, pay, update_time])

    # Step 2: 加重复订单
    dup_indices = random.sample(range(len(new_main_rows)), args.n_dup_orders)
    n_duplicates_added = 0
    for idx in dup_indices:
        orig = new_main_rows[idx]
        n_dup = random.choice([1, 1, 2])
        for _ in range(n_dup):
            dup = list(orig)
            try:
                orig_ut = datetime.strptime(orig[10], "%Y-%m-%d %H:%M:%S")
                new_ut = orig_ut + timedelta(hours=random.randint(1, 72))
                dup[10] = new_ut.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
            if random.random() < 0.2:
                std_status = None
                for s, aliases in STATUS_ALIASES.items():
                    if orig[8] == s or orig[8] in aliases:
                        std_status = s
                        break
                if std_status == "已完成":
                    dup[8] = random.choice(["退款中"] + STATUS_ALIASES["退款中"])
            new_main_rows.append(dup)
            n_duplicates_added += 1

    # Step 3: 加边界情况
    edge_cases = [
        ["OD2024058890", "昨天", "广州", "数码电子", "无线耳机", 100.0, 1, 100.0, "已完成", "银行卡", "2024-05-15 10:00:00"],
        ["OD2024058891", "2024-05-15 10:00:00", "亚特兰蒂斯", "数码电子", "无线耳机", 100.0, 1, 100.0, "已完成", "花呗", "2024-05-15 10:00:00"],
        ["OD2024058892", "2024-05-15 10:00:00", "深圳", "数码电子", "无线耳机", 100.0, 1, 100.0, "未知状态", "白条", "2024-05-15 10:00:00"],
    ]
    new_main_rows.extend(edge_cases)
    random.shuffle(new_main_rows)

    # Step 4: 加幽灵退款
    new_refund_rows = list(refund_rows)
    existing_refund_ids = {r[0] for r in new_refund_rows}
    for i in range(args.n_ghost):
        ghost_id = f"OD202405999{i}"
        new_refund_id = f"RF20240599{i:02d}"
        while new_refund_id in existing_refund_ids:
            new_refund_id += "X"
        existing_refund_ids.add(new_refund_id)
        new_refund_rows.append([
            new_refund_id, ghost_id,
            round(random.uniform(50, 500), 2),
            f"2024-05-{random.randint(1, 30):02d} {random.randint(0, 23):02d}:00:00",
            "已退款",
        ])
    random.shuffle(new_refund_rows)

    # Step 5: 修正对账差异
    new_recon_rows = []
    main_amount_map = {}
    for row in main_rows:
        if row[7] is not None and isinstance(row[7], (int, float)):
            main_amount_map[row[0]] = float(row[7])

    for row in recon_rows:
        oid, fin_amt, channel, status = row
        if status == "差异":
            if oid in main_amount_map:
                orig = main_amount_map[oid]
                new_fin = round(orig * random.uniform(0.92, 0.95), 2)
                fin_amt = new_fin
            else:
                fin_amt = round(fin_amt * 0.93, 2) if isinstance(fin_amt, (int, float)) else fin_amt
        new_recon_rows.append([oid, fin_amt, channel, status])

    existing_recon_ids = {r[0] for r in new_recon_rows}
    for ec in edge_cases:
        if ec[0] not in existing_recon_ids:
            new_recon_rows.append([ec[0], 100.0, ec[9], "已对账"])
    random.shuffle(new_recon_rows)

    # 写回 xlsx
    for row in ws_main.iter_rows(min_row=2, max_row=ws_main.max_row):
        for c in row:
            c.value = None
    for i, r in enumerate(new_main_rows):
        for j, v in enumerate(r):
            ws_main.cell(row=i + 2, column=j + 1, value=v)

    for row in ws_refund.iter_rows(min_row=2, max_row=ws_refund.max_row):
        for c in row:
            c.value = None
    for i, r in enumerate(new_refund_rows):
        for j, v in enumerate(r):
            ws_refund.cell(row=i + 2, column=j + 1, value=v)

    for row in ws_recon.iter_rows(min_row=2, max_row=ws_recon.max_row):
        for c in row:
            c.value = None
    for i, r in enumerate(new_recon_rows):
        for j, v in enumerate(r):
            ws_recon.cell(row=i + 2, column=j + 1, value=v)

    wb.save(args.output)

    print(f"\n=== 脏数据注入完成 ===")
    print(f"主表: {len(main_rows)} -> {len(new_main_rows)} 行")
    print(f"  重复订单: +{n_duplicates_added} 条")
    print(f"  边界情况: +{len(edge_cases)} 条")
    print(f"退款流水: {len(refund_rows)} -> {len(new_refund_rows)} 行")
    print(f"  幽灵退款: +{args.n_ghost} 条")
    print(f"对账表: {len(recon_rows)} -> {len(new_recon_rows)} 行")


if __name__ == "__main__":
    main()
