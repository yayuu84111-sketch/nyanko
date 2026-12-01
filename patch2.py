import io
p = r"api\server\bcsfe.py"
s = io.open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")
miss = []

def rep(old, new):
    global s
    old = old.replace("\r\n", "\n")
    new = new.replace("\r\n", "\n")
    if old not in s:
        miss.append(old.splitlines()[0][:60])
        return
    s = s.replace(old, new, 1)

OLD_HELPER = '''        def clear_chapters(obj, treasure=0):
            total_maps = map_edit.get_total_maps(obj)
            for m in range(total_maps):
                stars = map_edit.get_max_stars(obj, m) or 1
                for star in range(stars):
                    try:
                        map_edit.clear_whole_chapter(obj, m, star, None)
                    except Exception:
                        total_stages = map_edit.get_total_stages(obj, m, star) or 0
                        for s in range(total_stages):
                            try:
                                map_edit.clear_stage(obj, m, star, s, 1, True)
                            except Exception:
                                pass
                    if treasure:
                        total_stages = map_edit.get_total_stages(obj, m, star) or 0
                        for s in range(total_stages):
                            try:
                                obj.set_treasure(m, s, treasure)
                            except Exception:
                                pass
'''

NEW_HELPER = '''        def clear_chapters(obj, treasure=0, etype=None):
            if isinstance(obj, core.EventChapters):
                if etype is None:
                    raise ValueError("EventChapters \\u306b\\u306f type \\u304c\\u5fc5\\u8981\\u3067\\u3059")
                for m in range(obj.get_lengths()[1]):
                    for star in range(obj.get_total_stars(etype, m)):
                        for st in range(obj.get_total_stages(etype, m, star)):
                            try:
                                obj.clear_stage(etype, m, star, st, 1, True)
                            except Exception:
                                pass
                return
            if isinstance(obj, core.StoryChapters):
                for m, ch in enumerate(obj.chapters):
                    for st in range(len(ch.stages)):
                        try:
                            obj.clear_stage(m, st, 1, True)
                        except Exception:
                            pass
                        if treasure:
                            try:
                                obj.set_treasure(m, st, treasure)
                            except Exception:
                                pass
                return
            if isinstance(obj, core.Outbreaks):
                for cid, ch in list(obj.chapters.items()):
                    true_id = cid if cid < 3 else cid - 1
                    for sid in list(ch.outbreaks.keys()):
                        try:
                            obj.clear_outbreak(true_id, sid, True)
                        except Exception:
                            pass
                return
            for m in range(obj.get_lengths()[0]):
                for star in range(obj.get_total_stars(m)):
                    for st in range(obj.get_total_stages(m, star)):
                        try:
                            obj.clear_stage(m, star, st, 1, True)
                        except Exception:
                            pass
'''

rep(OLD_HELPER, NEW_HELPER)

rep('''            elif item == "matatabi_998":
                run(item, lambda: max_all.max_catamins(sf))
''', '''            elif item == "matatabi_998":
                def _matatabi():
                    fruits = core.Matatabi(sf).matatabi
                    if not fruits:
                        raise ValueError("\\u30de\\u30bf\\u30bf\\u30d3\\u30c7\\u30fc\\u30bf\\u3092\\u53d6\\u5f97\\u3067\\u304d\\u307e\\u305b\\u3093\\u3067\\u3057\\u305f")
                    if len(sf.catfruit) < len(fruits):
                        sf.catfruit += [0] * (len(fruits) - len(sf.catfruit))
                    seeds = [i for i, f in enumerate(fruits) if f.seed]
                    for i in (seeds or list(range(len(fruits)))):
                        sf.catfruit[i] = 998
                run(item, _matatabi)
''')

rep('''            elif item == "castle_parts_999":
                def _castle():
                    mats = attr_of(sf, "base_materials", "castle_materials")
                    mats = getattr(mats, "materials", mats)
                    for mat in mats:
                        for name in ("count", "amount", "quantity", "value"):
                            if hasattr(mat, name):
                                setattr(mat, name, 999)
                                break
                run(item, _castle)
''', '''            elif item == "castle_parts_999":
                def _castle():
                    mats = sf.ototo.base_materials.materials
                    if not mats:
                        raise ValueError("\\u57ce\\u7d20\\u6750\\u30c7\\u30fc\\u30bf\\u304c\\u3042\\u308a\\u307e\\u305b\\u3093")
                    for mat in mats:
                        mat.amount = 999
                run(item, _castle)
''')

rep('''            elif item == "old_legend_clear":
                run(item, lambda: clear_chapters(sf.event_stages))
''', '''            elif item == "old_legend_clear":
                run(item, lambda: clear_chapters(sf.event_stages, 0, 0))
''')

rep('''            elif item == "event_clear":
                run(item, lambda: clear_chapters(sf.event_stages))
''', '''            elif item == "event_clear":
                run(item, lambda: clear_chapters(sf.event_stages, 0, 1))
''')

rep("                            cat.unlock()\n", "                            cat.unlock(sf)\n")

rep("                    for cat in sf.cats.get_cats_non_obtainable():\n",
    "                    for cat in sf.cats.get_cats_non_obtainable(sf):\n")
rep("                            cat.remove()\n", "                            cat.remove(save_file=sf)\n")

rep('''            elif item == "all_missions":
''', '''            elif item == "all_honnou_max":
                def _talent():
                    td = core.TalentData.from_game_data(sf)
                    if td is None:
                        raise ValueError("\\u672c\\u80fd\\u30c7\\u30fc\\u30bf\\u3092\\u53d6\\u5f97\\u3067\\u304d\\u307e\\u305b\\u3093\\u3067\\u3057\\u305f")
                    done = 0
                    for cat in sf.cats.get_all_cats():
                        if not cat.talents:
                            continue
                        data = td.get_cat_talents(cat)
                        if data is None:
                            continue
                        _, max_levels, _, ids = data
                        for talent in cat.talents:
                            if talent.id in ids:
                                talent.level = max_levels[ids.index(talent.id)]
                                done += 1
                    if done == 0:
                        raise ValueError("\\u672c\\u80fd\\u3092\\u958b\\u653e\\u3067\\u304d\\u307e\\u305b\\u3093\\u3067\\u3057\\u305f")
                run(item, _talent)

            elif item == "all_missions":
''')

rep('''                def _ad():
                    purchases = getattr(sf.item_pack, "purchases", None)
                    packs = getattr(purchases, "purchases", None)
                    if not isinstance(packs, dict) or not packs:
                        raise ValueError("\\u8cfc\\u5165\\u30d1\\u30c3\\u30af\\u304c\\u898b\\u3064\\u304b\\u308a\\u307e\\u305b\\u3093")
                    for pack in packs.values():
                        pack.purchased = True
''', '''                def _ad():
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
''')

io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("MISS:", miss if miss else "none")
