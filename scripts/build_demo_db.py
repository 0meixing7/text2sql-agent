"""
构造示范用电商库（SQLite），用于在没有真实业务库时跑通全链路。

设计原则：
1. **确定性**：固定随机种子，任何人 clone 下来重建都能得到同样的数据、同样的评测分数。
2. **够脏**：空值、脏城市名、从不售出的商品、取消/退款订单都在里面——
   干净的玩具库测不出模型真实的鲁棒性。
3. **够复杂**：12 张表，跨 3 跳的 JOIN（用户 → 订单 → 明细 → 商品 → 类目）。

用法：
    python scripts/build_demo_db.py            # 默认写到 data/ecommerce.db
    python scripts/build_demo_db.py --force    # 覆盖已存在的库
"""
from __future__ import annotations

import argparse
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "data" / "ecommerce.db"

SEED = 42
N_USERS = 500
N_PRODUCTS = 120
N_ORDERS = 1200

# 故意混入"南京市"和"南京"两种写法，模拟真实脏数据
CITIES = [
    ("江苏省", "南京市"), ("江苏省", "南京"), ("江苏省", "苏州市"),
    ("浙江省", "杭州市"), ("上海市", "上海市"), ("广东省", "深圳市"),
    ("广东省", "广州市"), ("四川省", "成都市"), ("北京市", "北京市"),
    ("湖北省", "武汉市"),
]

CATEGORIES = [
    (1, "数码", None, 1), (2, "服饰", None, 1), (3, "食品", None, 1), (4, "家居", None, 1),
    (11, "手机", 1, 2), (12, "笔记本", 1, 2), (13, "耳机", 1, 2),
    (21, "男装", 2, 2), (22, "女装", 2, 2), (23, "鞋靴", 2, 2),
    (31, "零食", 3, 2), (32, "生鲜", 3, 2), (33, "饮料", 3, 2),
    (41, "厨具", 4, 2), (42, "床品", 4, 2), (43, "清洁", 4, 2),
]

PRODUCT_NAMES = {
    11: ["X100 5G手机", "Note 13 手机", "折叠屏 Fold5", "老人机 A1", "游戏手机 ROG7"],
    12: ["轻薄本 Air14", "游戏本 Pro16", "商务本 T480", "二合一平板本", "创作本 Studio15"],
    13: ["降噪耳机 Q3", "有线耳机 C1", "运动耳机 S2", "头戴耳机 H9", "骨传导 K1"],
    21: ["纯棉T恤", "宽松卫衣", "休闲衬衫", "羽绒服", "工装裤"],
    22: ["连衣裙", "针织开衫", "半身裙", "打底衫", "风衣"],
    23: ["跑步鞋", "帆布鞋", "马丁靴", "拖鞋", "篮球鞋"],
    31: ["每日坚果", "薯片大礼包", "牛肉干", "巧克力礼盒", "海苔脆"],
    32: ["车厘子 2斤", "阳光玫瑰葡萄", "有机鸡蛋30枚", "鲜牛奶1L", "三文鱼片"],
    33: ["气泡水整箱", "挂耳咖啡", "无糖可乐", "柠檬茶", "电解质水"],
    41: ["不粘锅套装", "菜刀五件套", "电饭煲4L", "保温杯500ml", "空气炸锅"],
    42: ["四件套 1.8m", "乳胶枕", "夏凉被", "记忆棉床垫", "毛巾三件套"],
    43: ["洗衣凝珠", "厨房清洁剂", "抽纸24包", "除螨喷雾", "垃圾袋100只"],
}

SURNAMES = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
GIVEN = "伟芳娜秀英敏静丽强磊洋艳勇军杰娟涛明超秀霞平刚桂英"

ORDER_STATUS = ["待支付", "已支付", "已发货", "已完成", "已取消", "已退款"]
CHANNEL = ["小程序", "APP", "PC", "抖音"]
PAY_METHOD = ["支付宝", "微信", "银行卡"]
REFUND_REASON = ["商品质量问题", "七天无理由", "发错货", "尺寸不合适", "物流太慢"]


def _rand_name(rng: random.Random) -> str:
    return rng.choice(SURNAMES) + rng.choice(GIVEN) + (rng.choice(GIVEN) if rng.random() < 0.5 else "")


def _dt(rng: random.Random, start: datetime, days: int) -> str:
    return (start + timedelta(seconds=rng.randint(0, days * 86400))).strftime("%Y-%m-%d %H:%M:%S")


DDL = """
DROP TABLE IF EXISTS logistics;
DROP TABLE IF EXISTS user_coupons;
DROP TABLE IF EXISTS coupons;
DROP TABLE IF EXISTS reviews;
DROP TABLE IF EXISTS refunds;
DROP TABLE IF EXISTS payments;
DROP TABLE IF EXISTS order_items;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS categories;
DROP TABLE IF EXISTS addresses;
DROP TABLE IF EXISTS users;

CREATE TABLE users (
    user_id       INTEGER PRIMARY KEY,
    username      TEXT    NOT NULL,
    gender        TEXT,
    age           INTEGER,
    city          TEXT,
    province      TEXT,
    register_date TEXT    NOT NULL,
    vip_level     TEXT    NOT NULL DEFAULT '普通',
    phone         TEXT,
    is_active     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE addresses (
    address_id INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(user_id),
    receiver   TEXT    NOT NULL,
    province   TEXT,
    city       TEXT,
    detail     TEXT,
    is_default INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE categories (
    category_id INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    parent_id   INTEGER REFERENCES categories(category_id),
    level       INTEGER NOT NULL
);

CREATE TABLE products (
    product_id  INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    category_id INTEGER NOT NULL REFERENCES categories(category_id),
    brand       TEXT,
    price       REAL    NOT NULL,
    cost_price  REAL    NOT NULL,
    stock       INTEGER NOT NULL DEFAULT 0,
    status      TEXT    NOT NULL DEFAULT '在售',
    created_at  TEXT    NOT NULL
);

CREATE TABLE orders (
    order_id        INTEGER PRIMARY KEY,
    order_no        TEXT    NOT NULL UNIQUE,
    user_id         INTEGER NOT NULL REFERENCES users(user_id),
    address_id      INTEGER REFERENCES addresses(address_id),
    status          TEXT    NOT NULL,
    total_amount    REAL    NOT NULL,
    discount_amount REAL    NOT NULL DEFAULT 0,
    pay_amount      REAL    NOT NULL,
    channel         TEXT,
    created_at      TEXT    NOT NULL,
    paid_at         TEXT,
    canceled_at     TEXT
);

CREATE TABLE order_items (
    item_id    INTEGER PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    product_id INTEGER NOT NULL REFERENCES products(product_id),
    quantity   INTEGER NOT NULL,
    unit_price REAL    NOT NULL,
    subtotal   REAL    NOT NULL
);

CREATE TABLE payments (
    payment_id INTEGER PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    method     TEXT    NOT NULL,
    amount     REAL    NOT NULL,
    paid_at    TEXT    NOT NULL,
    status     TEXT    NOT NULL DEFAULT '成功'
);

CREATE TABLE refunds (
    refund_id  INTEGER PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    item_id    INTEGER REFERENCES order_items(item_id),
    reason     TEXT,
    amount     REAL    NOT NULL,
    status     TEXT    NOT NULL,
    created_at TEXT    NOT NULL
);

CREATE TABLE reviews (
    review_id  INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(product_id),
    user_id    INTEGER NOT NULL REFERENCES users(user_id),
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    rating     INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    content    TEXT,
    created_at TEXT    NOT NULL
);

CREATE TABLE coupons (
    coupon_id  INTEGER PRIMARY KEY,
    code       TEXT    NOT NULL UNIQUE,
    type       TEXT    NOT NULL,
    value      REAL    NOT NULL,
    min_amount REAL    NOT NULL DEFAULT 0,
    start_date TEXT    NOT NULL,
    end_date   TEXT    NOT NULL,
    total_qty  INTEGER NOT NULL
);

CREATE TABLE user_coupons (
    uc_id       INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(user_id),
    coupon_id   INTEGER NOT NULL REFERENCES coupons(coupon_id),
    status      TEXT    NOT NULL DEFAULT '未使用',
    received_at TEXT    NOT NULL,
    used_at     TEXT,
    order_id    INTEGER REFERENCES orders(order_id)
);

CREATE TABLE logistics (
    logistics_id INTEGER PRIMARY KEY,
    order_id     INTEGER NOT NULL REFERENCES orders(order_id),
    company      TEXT    NOT NULL,
    tracking_no  TEXT    NOT NULL,
    status       TEXT    NOT NULL,
    shipped_at   TEXT,
    delivered_at TEXT
);

CREATE INDEX idx_orders_user      ON orders(user_id);
CREATE INDEX idx_orders_created   ON orders(created_at);
CREATE INDEX idx_items_order      ON order_items(order_id);
CREATE INDEX idx_items_product    ON order_items(product_id);
CREATE INDEX idx_payments_order   ON payments(order_id);
CREATE INDEX idx_reviews_product  ON reviews(product_id);
CREATE INDEX idx_logistics_order  ON logistics(order_id);
CREATE INDEX idx_uc_user          ON user_coupons(user_id);
"""


def build(db_path: Path) -> None:
    rng = random.Random(SEED)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executescript(DDL)

    # ---------- categories ----------
    cur.executemany(
        "INSERT INTO categories(category_id,name,parent_id,level) VALUES(?,?,?,?)", CATEGORIES
    )
    leaf_cats = {cid: name for cid, name, parent, lvl in CATEGORIES if lvl == 2}

    # ---------- users ----------
    base = datetime(2023, 1, 1)
    users = []
    for uid in range(1, N_USERS + 1):
        prov, city = rng.choice(CITIES)
        # 3% 用户城市为空，模拟注册信息不全
        if rng.random() < 0.03:
            city = None
        users.append((
            uid, _rand_name(rng), rng.choice(["男", "女", None]),
            rng.randint(16, 65), city, prov,
            _dt(rng, base, 1400),
            rng.choices(["普通", "白银", "黄金", "铂金"], weights=[60, 25, 12, 3])[0],
            "1%03d****%04d" % (uid, rng.randint(0, 9999)),
            0 if rng.random() < 0.05 else 1,
        ))
    cur.executemany("INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?)", users)

    # ---------- addresses（每人 1~2 个）----------
    addresses, aid = [], 1
    for uid in range(1, N_USERS + 1):
        for i in range(1 if rng.random() < 0.75 else 2):
            prov, city = rng.choice(CITIES)
            addresses.append((aid, uid, _rand_name(rng), prov, city,
                              "某街道%d号" % rng.randint(1, 999), 1 if i == 0 else 0))
            aid += 1
    cur.executemany("INSERT INTO addresses VALUES(?,?,?,?,?,?,?)", addresses)

    # ---------- products ----------
    products, pid = [], 1
    for cid, names in PRODUCT_NAMES.items():
        for name in names:
            price = round(rng.choice([19, 29, 49, 99, 129, 199, 299, 499, 899, 1899, 3999, 6999])
                          * rng.uniform(0.85, 1.25), 2)
            products.append((
                pid, name, cid,
                rng.choice(["自家", "华为", "小米", "耐克", "优衣库", "三只松鼠", "罗技"]),
                price, round(price * rng.uniform(0.5, 0.8), 2),
                rng.randint(0, 500),
                "下架" if rng.random() < 0.1 else "在售",
                _dt(rng, datetime(2023, 1, 1), 500),
            ))
            pid += 1
    # 补到 N_PRODUCTS：用叶子类目继续造
    while len(products) < N_PRODUCTS:
        cid = rng.choice(list(leaf_cats))
        price = round(rng.choice([39, 69, 159, 259, 399, 1299]) * rng.uniform(0.9, 1.2), 2)
        products.append((
            len(products) + 1, "%s 型号%s" % (leaf_cats[cid], rng.choice("ABCDEFG")), cid,
            rng.choice(["自家", "小米", "华为"]),
            price, round(price * rng.uniform(0.55, 0.8), 2),
            rng.randint(0, 300), "在售",
            _dt(rng, datetime(2023, 1, 1), 500),
        ))
    cur.executemany("INSERT INTO products VALUES(?,?,?,?,?,?,?,?,?)", products)

    # ---------- orders / order_items / payments ----------
    start = datetime(2024, 1, 1)
    orders, items, payments = [], [], []
    item_id, payment_id = 1, 1
    # 热门商品权重：让"销量 Top N"这类问题有区分度
    prod_ids = [p[0] for p in products]
    weights = [max(0.2, 1.0 / (1 + i * 0.02)) for i in range(len(prod_ids))]

    for oid in range(1, N_ORDERS + 1):
        uid = rng.randint(1, N_USERS)
        addr = rng.choice([a for a in addresses if a[1] == uid] or [addresses[0]])[0]
        status = rng.choices(ORDER_STATUS, weights=[8, 15, 15, 50, 7, 5])[0]
        created = _dt(rng, start, 1030)
        # 每单 1~4 个不同商品，按权重抽样（前几个商品更热门）
        picked = set(rng.choices(prod_ids, weights=weights, k=rng.randint(1, 4)))

        total = 0.0
        for p in sorted(picked):
            price = next(x[4] for x in products if x[0] == p)
            qty = rng.randint(1, 3)
            sub = round(price * qty, 2)
            total += sub
            items.append((item_id, oid, p, qty, price, sub))
            item_id += 1
        total = round(total, 2)
        discount = round(total * rng.choice([0, 0, 0, 0.05, 0.1]), 2)
        pay = round(total - discount, 2)

        paid_at = canceled_at = None
        if status in ("已支付", "已发货", "已完成", "已退款"):
            paid_at = (datetime.strptime(created, "%Y-%m-%d %H:%M:%S")
                       + timedelta(minutes=rng.randint(1, 120))).strftime("%Y-%m-%d %H:%M:%S")
            payments.append((payment_id, oid, rng.choice(PAY_METHOD), pay, paid_at,
                             "成功" if status != "已退款" else "已退款"))
            payment_id += 1
        elif status == "已取消":
            canceled_at = (datetime.strptime(created, "%Y-%m-%d %H:%M:%S")
                           + timedelta(hours=rng.randint(1, 72))).strftime("%Y-%m-%d %H:%M:%S")

        orders.append((oid, "SO%s%05d" % (created[:4], oid), uid, addr, status, total,
                       discount, pay, rng.choice(CHANNEL), created, paid_at, canceled_at))

    cur.executemany("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", orders)
    cur.executemany("INSERT INTO order_items VALUES(?,?,?,?,?,?)", items)
    cur.executemany("INSERT INTO payments VALUES(?,?,?,?,?,?)", payments)

    # ---------- refunds（只对已退款订单）----------
    refunds, rid = [], 1
    refund_orders = [o for o in orders if o[4] == "已退款"]
    for o in refund_orders:
        oid = o[0]
        oi = next((i for i in items if i[1] == oid), None)
        refunds.append((rid, oid, oi[0] if oi else None, rng.choice(REFUND_REASON),
                        round(o[7] * rng.uniform(0.5, 1.0), 2), "已通过",
                        o[10] or o[9]))
        rid += 1
    cur.executemany("INSERT INTO refunds VALUES(?,?,?,?,?,?,?)", refunds)

    # ---------- reviews（部分已完成订单评价）----------
    reviews, rvid = [], 1
    done_orders = [o for o in orders if o[4] == "已完成"]
    for o in done_orders:
        if rng.random() > 0.45:
            continue
        for i in [i for i in items if i[1] == o[0]]:
            rating = rng.choices([1, 2, 3, 4, 5], weights=[5, 5, 15, 35, 40])[0]
            reviews.append((rvid, i[2], o[2], o[0], rating,
                            rng.choice(["很好用", "一般般", "物流很快", "质量不错", "和描述不符", "还会回购"]),
                            o[10] or o[9]))
            rvid += 1
    cur.executemany("INSERT INTO reviews VALUES(?,?,?,?,?,?,?)", reviews)

    # ---------- coupons / user_coupons ----------
    coupons = []
    for cid in range(1, 21):
        typ = "满减" if cid % 3 else "折扣"
        val = rng.choice([5, 10, 20, 50, 100]) if typ == "满减" else rng.choice([0.9, 0.85, 0.8])
        coupons.append((cid, "CPN%04d" % cid, typ, val,
                        rng.choice([0, 99, 199, 299, 599]),
                        "2024-01-01", "2026-12-31", rng.randint(100, 1000)))
    cur.executemany("INSERT INTO coupons VALUES(?,?,?,?,?,?,?,?)", coupons)

    ucoupons, ucid = [], 1
    for _ in range(600):
        c = rng.randint(1, 20)
        st = rng.choices(["未使用", "已使用", "已过期"], weights=[45, 40, 15])[0]
        recv = _dt(rng, datetime(2024, 1, 1), 600)
        ucoupons.append((ucid, rng.randint(1, N_USERS), c, st, recv,
                         recv if st == "已使用" else None,
                         rng.randint(1, N_ORDERS) if st == "已使用" else None))
        ucid += 1
    cur.executemany("INSERT INTO user_coupons VALUES(?,?,?,?,?,?,?)", ucoupons)

    # ---------- logistics ----------
    logistics, lid = [], 1
    for o in orders:
        if o[4] not in ("已发货", "已完成"):
            continue
        shipped = (datetime.strptime(o[9], "%Y-%m-%d %H:%M:%S")
                   + timedelta(hours=rng.randint(2, 48))).strftime("%Y-%m-%d %H:%M:%S")
        delivered = None
        if o[4] == "已完成":
            delivered = (datetime.strptime(shipped, "%Y-%m-%d %H:%M:%S")
                         + timedelta(days=rng.randint(1, 6))).strftime("%Y-%m-%d %H:%M:%S")
        logistics.append((lid, o[0], rng.choice(["顺丰", "中通", "圆通", "京东物流"]),
                          "SF%012d" % rng.randint(0, 999999999999),
                          "已签收" if delivered else "运输中", shipped, delivered))
        lid += 1
    cur.executemany("INSERT INTO logistics VALUES(?,?,?,?,?,?,?)", logistics)

    conn.commit()

    print(f"数据库已生成：{db_path}")
    print(f"{'表名':<16}{'行数':>8}")
    print("-" * 24)
    for (tbl,) in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall():
        n = cur.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        print(f"{tbl:<16}{n:>8}")
    conn.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="构造演示用电商 SQLite 库")
    ap.add_argument("--out", default=str(DEFAULT_DB), help="输出路径")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的库")
    args = ap.parse_args()
    out = Path(args.out)
    if out.exists() and not args.force:
        print(f"{out} 已存在，加 --force 覆盖")
        return
    build(out)


if __name__ == "__main__":
    main()
