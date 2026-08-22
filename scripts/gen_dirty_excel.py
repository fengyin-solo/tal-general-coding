#!/usr/bin/env python3
"""生成含脏数据的 init.xlsx（多源合并场景用）

用法：
    python gen_dirty_excel.py <output_path> [--seed 42] [--n-orders 250]

包含 3 个 sheet：
- 订单主表（含重复订单 / 多格式金额 / 多格式时间 / 城市别名 / 状态别名 / 边界情况）
- 退款流水（含幽灵退款）
- 支付渠道对账（含真实差异）
"""
import argparse
import random
from datetime import datetime, timedelta
from openpyxl import Workbook


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", help="输出 xlsx 路径")
    parser.add_argument("--seed", type=int, default=42, help="随机种子")
    parser.add_argument("--n-orders", type=int, default=250, help="唯一订单数")
    parser.add_argument("--n-dup", type=int, default=30, help="重复订单数")
    parser.add_argument("--n-ghost", type=int, default=5, help="幽灵退款数")
    parser.add_argument("--n-recon-diff", type=int, default=3, help="对账差异数")
    args = parser.parse_args()

    random.seed(args.seed)

    CATEGORIES = ["数码电子", "服装鞋包", "食品饮料", "家居家装", "美妆个护", "母婴用品", "图书音像", "运动户外"]
    PRODUCTS = {
        "数码电子": ["无线耳机", "机械键盘", "移动硬盘", "智能手表", "蓝牙音箱"],
        "服装鞋包": ["连帽卫衣", "牛仔裤", "运动鞋", "帆布包", "羽绒服"],
        "食品饮料": ["坚果礼盒", "咖啡豆", "茶叶礼盒", "巧克力", "果干"],
        "家居家装": ["台灯", "收纳箱", "四件套", "香薰蜡烛", "置物架"],
        "美妆个护": ["精华液", "口红", "洗面奶", "面膜", "防晒霜"],
        "母婴用品": ["纸尿裤", "婴儿湿巾", "奶瓶", "儿童玩具", "辅食"],
        "图书音像": ["小说", "教辅书", "漫画", "有声书", "杂志"],
        "运动户外": ["瑜伽垫", "哑铃", "帐篷", "跑步鞋", "骑行头盔"],
    }
    CITY_ALIASES = {
        "北京": ["北京", "北京市", "beijing", "BJ", "Bei Jing", "Beijing"],
        "上海": ["上海", "上海市", "shanghai", "SH", "Shang Hai", "Shanghai"],
        "广州": ["广州", "广州市", "guangzhou", "GZ", "Guang Zhou", "Canton"],
        "深圳": ["深圳", "深圳市", "shenzhen", "SZ", "Shen Zhen", "Shenzhen"],
        "杭州": ["杭州", "杭州市", "hangzhou", "HZ", "Hang Zhou", "Hangzhou"],
        "成都": ["成都", "成都市", "chengdu", "CD", "Cheng Du", "Chengdu"],
        "武汉": ["武汉", "武汉市", "wuhan", "WH", "Wu Han", "Wuhan"],
        "西安": ["西安", "西安市", "xian", "XA", "Xi An", "Xi'an"],
        "南京": ["南京", "南京市", "nanjing", "NJ", "Nan Jing", "Nanjing"],
        "重庆": ["重庆", "重庆市", "chongqing", "CQ", "Chong Qing", "Chongqing"],
        "苏州": ["苏州", "苏州市", "suzhou", "SZ2", "Su Zhou", "Suzhou"],
        "天津": ["天津", "天津市", "tianjin", "TJ", "Tian Jin", "Tianjin"],
        "长沙": ["长沙", "长沙市", "changsha", "CS", "Chang Sha", "Changsha"],
        "郑州": ["郑州", "郑州市", "zhengzhou", "ZZ", "Zheng Zhou", "Zhengzhou"],
        "青岛": ["青岛", "青岛市", "qingdao", "QD", "Qing Dao", "Qingdao"],
        "沈阳": ["沈阳", "沈阳市", "shenyang", "SY", "Shen Yang", "Shenyang"],
        "宁波": ["宁波", "宁波市", "ningbo", "NB", "Ning Bo", "Ningbo"],
        "昆明": ["昆明", "昆明市", "kunming", "KM", "Kun Ming", "Kunming"],
        "大连": ["大连", "大连市", "dalian", "DL", "Da Lian", "Dalian"],
        "厦门": ["厦门", "厦门市", "xiamen", "XM", "Xia Men", "Xiamen"],
    }
    STANDARD_CITIES = list(CITY_ALIASES.keys())
    PAY_METHODS = ["微信支付", "支付宝", "银行卡", "花呗", "白条"]
    STATUS_MAP = {
        "已完成": ["已完成", "已完结", "COMPLETE", "已完成 ", "Complete", "done", "完成"],
        "已取消": ["已取消", "Cancelled", "cancelled", "CANCEL", "取消"],
        "退款中": ["退款中", "refunding", "REFUNDING", "退款审核中", "Refund Pending"],
    }

    def dirty_time(dt, style):
        if style == 0: return dt.strftime("%Y-%m-%d %H:%M:%S")
        elif style == 1: return dt.strftime("%Y/%m/%d %H:%M:%S")
        elif style == 2: return dt.strftime("%m-%d-%Y %H:%M")
        elif style == 3:
            s = dt.strftime("%b %d, %Y %H:%M")
            return s.replace(" 0", " ")
        elif style == 4: return dt.strftime("%Y.%m.%d %H:%M:%S")
        elif style == 5: return dt.strftime("%Y年%m月%d日 %H:%M")
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    def dirty_amount(amount, style):
        if style == 0: return round(amount, 2)
        elif style == 1: return f"{amount:,.2f}"
        elif style == 2: return f"¥{amount:.2f}"
        elif style == 3: return f"{amount:.2f}元"
        elif style == 4: return f" {amount:.2f} "
        elif style == 5: return None
        return round(amount, 2)

    base_date = datetime(2024, 5, 1)

    # 生成唯一订单
    unique_orders = []
    for i in range(args.n_orders):
        order_id = f"OD{2024050000 + i}"
        dt = base_date + timedelta(
            days=random.randint(0, 29),
            hours=random.randint(0, 23),
            minutes=random.randint(0, 59),
            seconds=random.randint(0, 59),
        )
        std_city = random.choices(
            STANDARD_CITIES,
            weights=[12, 12, 8, 10, 9, 7, 6, 5, 5, 5, 4, 3, 3, 3, 2, 2, 2, 2, 1, 1],
        )[0]
        city = random.choice(CITY_ALIASES[std_city])
        cat = random.choice(CATEGORIES)
        prod = random.choice(PRODUCTS[cat])
        price = round(random.uniform(9.9, 999.0), 2)
        qty = random.randint(1, 5)
        paid_clean = round(price * qty * random.uniform(0.95, 1.05), 2)
        r = random.random()
        if r < 0.80: std_status = "已完成"
        elif r < 0.88: std_status = "已取消"
        else: std_status = "退款中"
        status = random.choice(STATUS_MAP[std_status])
        pay = random.choice(PAY_METHODS)
        update_time = dt + timedelta(hours=random.randint(0, 48))
        unique_orders.append({
            "order_id": order_id, "dt": dt, "city": city, "std_city": std_city,
            "cat": cat, "prod": prod, "price": price, "qty": qty,
            "paid_clean": paid_clean, "std_status": std_status, "status": status,
            "pay": pay, "update_time": update_time,
        })

    # 重复订单
    duplicates = []
    dup_indices = random.sample(range(len(unique_orders)), args.n_dup)
    for idx in dup_indices:
        orig = unique_orders[idx]
        n_dup = random.choice([1, 1, 2])
        for _ in range(n_dup):
            dup = orig.copy()
            dup["update_time"] = orig["update_time"] + timedelta(hours=random.randint(1, 72))
            if random.random() < 0.2 and orig["std_status"] == "已完成":
                dup["std_status"] = "退款中"
                dup["status"] = random.choice(STATUS_MAP["退款中"])
            duplicates.append(dup)

    all_orders = unique_orders + duplicates
    random.shuffle(all_orders)

    # 边界情况
    edge_cases = [
        {"order_id": "OD2024058888", "dt": base_date, "city": "北京", "std_city": "北京",
         "cat": "数码电子", "prod": "测试", "price": 100, "qty": 1, "paid_clean": None,
         "std_status": "已完成", "status": "已完成", "pay": "微信支付",
         "update_time": base_date, "_amt_override": "N/A"},
        {"order_id": "OD2024058889", "dt": base_date, "city": "上海", "std_city": "上海",
         "cat": "数码电子", "prod": "测试", "price": 100, "qty": 1, "paid_clean": None,
         "std_status": "已完成", "status": "已完成", "pay": "支付宝",
         "update_time": base_date, "_amt_override": "待定"},
        {"order_id": "OD2024058890", "dt": base_date, "city": "广州", "std_city": "广州",
         "cat": "数码电子", "prod": "测试", "price": 100, "qty": 1, "paid_clean": 100.0,
         "std_status": "已完成", "status": "已完成", "pay": "银行卡",
         "update_time": base_date, "_time_override": "昨天"},
        {"order_id": "OD2024058891", "dt": base_date, "city": "亚特兰蒂斯", "std_city": None,
         "cat": "数码电子", "prod": "测试", "price": 100, "qty": 1, "paid_clean": 100.0,
         "std_status": "已完成", "status": "已完成", "pay": "花呗", "update_time": base_date},
        {"order_id": "OD2024058892", "dt": base_date, "city": "深圳", "std_city": "深圳",
         "cat": "数码电子", "prod": "测试", "price": 100, "qty": 1, "paid_clean": 100.0,
         "std_status": None, "status": "未知状态", "pay": "白条", "update_time": base_date},
    ]
    all_orders.extend(edge_cases)
    random.shuffle(all_orders)

    # 退款流水
    refunding_orders = [o for o in unique_orders if o["std_status"] == "退款中"]
    refunds = []
    refund_id_counter = 1
    for o in refunding_orders:
        refund_amount = round(o["paid_clean"] * random.uniform(0.5, 1.0), 2)
        refund_status = random.choices(["已退款", "审核中"], weights=[0.8, 0.2])[0]
        refunds.append({
            "refund_id": f"RF{2024050000 + refund_id_counter}",
            "order_id": o["order_id"],
            "refund_amount": refund_amount,
            "refund_time": o["update_time"] + timedelta(hours=random.randint(1, 48)),
            "refund_status": refund_status,
        })
        refund_id_counter += 1
    for i in range(args.n_ghost):
        ghost_id = f"OD{2024059990 + i}"
        refunds.append({
            "refund_id": f"RF{2024050000 + refund_id_counter}",
            "order_id": ghost_id,
            "refund_amount": round(random.uniform(50, 500), 2),
            "refund_time": base_date + timedelta(days=random.randint(0, 29), hours=random.randint(0, 23)),
            "refund_status": "已退款",
        })
        refund_id_counter += 1
    random.shuffle(refunds)

    # 支付渠道对账
    reconciliations = []
    mismatch_ids = random.sample(range(len(unique_orders)), args.n_recon_diff)
    for idx, o in enumerate(unique_orders):
        if idx in mismatch_ids:
            fin_amount = round(o["paid_clean"] * random.uniform(0.92, 0.98), 2)
            recon_status = "差异"
        else:
            fin_amount = o["paid_clean"]
            recon_status = random.choices(["已对账", "未对账"], weights=[0.85, 0.15])[0]
        reconciliations.append({
            "order_id": o["order_id"], "fin_amount": fin_amount,
            "channel": o["pay"], "recon_status": recon_status,
        })
    for o in edge_cases:
        reconciliations.append({
            "order_id": o["order_id"],
            "fin_amount": o["paid_clean"] if o["paid_clean"] else 100.0,
            "channel": o["pay"], "recon_status": "已对账",
        })
    random.shuffle(reconciliations)

    # 写入 xlsx
    wb = Workbook()
    wb.remove(wb.active)

    ws1 = wb.create_sheet("订单主表")
    ws1.append(["订单号", "下单时间", "客户城市", "商品类目", "商品名称", "单价", "数量", "实付金额", "订单状态", "支付方式", "最后更新时间"])
    for o in all_orders:
        time_style = random.choices([0, 1, 2, 3, 4, 5], weights=[50, 15, 10, 8, 10, 7])[0]
        amt_style = random.choices([0, 1, 2, 3, 4, 5], weights=[50, 12, 12, 10, 10, 6])[0]
        if "_time_override" in o:
            time_str = o["_time_override"]
        else:
            time_str = dirty_time(o["dt"], time_style)
        if "_amt_override" in o:
            amt_val = o["_amt_override"]
        elif o["paid_clean"] is None:
            amt_val = None
        else:
            amt_val = dirty_amount(o["paid_clean"], amt_style)
        ws1.append([
            o["order_id"], time_str, o["city"], o["cat"], o["prod"],
            o["price"], o["qty"], amt_val, o["status"], o["pay"],
            o["update_time"].strftime("%Y-%m-%d %H:%M:%S"),
        ])

    ws2 = wb.create_sheet("退款流水")
    ws2.append(["退款单号", "关联订单号", "退款金额", "退款申请时间", "退款状态"])
    for r in refunds:
        ws2.append([
            r["refund_id"], r["order_id"], r["refund_amount"],
            r["refund_time"].strftime("%Y-%m-%d %H:%M:%S"), r["refund_status"],
        ])

    ws3 = wb.create_sheet("支付渠道对账")
    ws3.append(["订单号", "实付金额(财务)", "支付渠道", "对账状态"])
    for r in reconciliations:
        ws3.append([r["order_id"], r["fin_amount"], r["channel"], r["recon_status"]])

    wb.save(args.output)

    print(f"=== init.xlsx 生成完毕 ===")
    print(f"订单主表: {len(all_orders)} 行（含 {len(duplicates)} 条重复 + {len(edge_cases)} 条边界情况）")
    print(f"退款流水: {len(refunds)} 行（含 {args.n_ghost} 条幽灵退款）")
    print(f"支付渠道对账: {len(reconciliations)} 行（含 {args.n_recon_diff} 条金额差异）")
    print(f"\n唯一订单数: {len(unique_orders)}")
    print(f"有效订单（已完成+退款中）: {sum(1 for o in unique_orders if o['std_status'] != '已取消')}")
    print(f"已取消: {sum(1 for o in unique_orders if o['std_status'] == '已取消')}")
    print(f"退款中: {sum(1 for o in unique_orders if o['std_status'] == '退款中')}")


if __name__ == "__main__":
    main()
