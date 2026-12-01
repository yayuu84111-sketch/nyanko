import io
p = r"api\server\bcsfe.py"
s = io.open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")

OLD = '''                def _ad():
                    purchases = getattr(sf.item_pack, "purchases", None)
                    packs = getattr(purchases, "purchases", None)
                    if not isinstance(packs, dict) or not packs:
                        raise ValueError("\\u8cfc\\u5165\\u30d1\\u30c3\\u30af\\u304c\\u898b\\u3064\\u304b\\u308a\\u307e\\u305b\\u3093")
                    for pack in packs.values():
                        pack.purchased = True
'''.replace("\r\n", "\n")

NEW = '''                def _ad():
                    packs = sf.item_pack.purchases.purchases
                    if not packs:
                        packs[0] = core.PurchaseSet.init()
                    changed = 0
                    for ps in packs.values():
                        for pp in ps.purchases.values():
                            pp.purchased = True
                            changed += 1
                    if changed == 0:
                        packs[0].purchases["ad_free"] = core.PurchasedPack(True)
'''.replace("\r\n", "\n")

if OLD in s:
    s = s.replace(OLD, NEW, 1)
    print("ad_free: applied")
else:
    print("ad_free: MISS")

io.open(p, "w", encoding="utf-8", newline="\n").write(s)
