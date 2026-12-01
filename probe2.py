import io
s = io.open("api/server/bcsfe.py", encoding="utf-8", newline="").read().replace("\r\n", "\n")
checks = {
 "helper_new": "def clear_chapters(obj, treasure=0, etype=None):" in s,
 "matatabi_old": "max_all.max_catamins" in s,
 "castle_old": "attr_of(sf, " + chr(34) + "base_materials" + chr(34) in s,
 "oldleg_new": "clear_chapters(sf.event_stages, 0, 0)" in s,
 "event_new": "clear_chapters(sf.event_stages, 0, 1)" in s,
 "unlock_new": "cat.unlock(sf)" in s,
 "nonobt_new": "get_cats_non_obtainable(sf)" in s,
 "remove_new": "cat.remove(save_file=sf)" in s,
 "honnou_new": "_talent" in s,
 "ad_new": "packs = sf.item_pack.purchases.purchases" in s,
}
for k, v in checks.items():
    print(k, v)
