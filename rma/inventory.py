"""List every field found in collected profile pages, with how often it appears
and example values, so we can pick what to analyse.

Output: data/profiles/DATE/field_inventory.csv
Usage:  python -m rma.inventory [path/to/profiles-DATE]
"""
import collections
import csv
import glob
import gzip
import json
import os
import re
import sys

from . import config

HASH_KEY = re.compile(r"^[0-9a-f]{40,}$")


def walk(obj, path, seen, examples):
    if isinstance(obj, dict):
        for k, v in obj.items():
            # ng-state keys are often request hashes; collapse them
            key = "<hash>" if HASH_KEY.match(str(k)) else str(k)
            walk(v, f"{path}.{key}" if path else key, seen, examples)
    elif isinstance(obj, list):
        for v in obj[:50]:
            walk(v, path + "[]", seen, examples)
    else:
        seen[path] += 1
        if len(examples[path]) < 3 and obj not in (None, "", []) and str(obj) not in examples[path]:
            examples[path].append(str(obj)[:120])


def main():
    dirs = sys.argv[1:] or sorted(glob.glob(os.path.join(config.DATA_DIR, "_bulk", "profiles-*")))[-1:]
    if not dirs:
        sys.exit("No profile data found.")
    d = dirs[0]
    seen, examples = collections.Counter(), collections.defaultdict(list)
    pages = collections.Counter()
    records = 0
    for fn in sorted(glob.glob(os.path.join(d, "*.jsonl.gz"))):
        with gzip.open(fn, "rt", encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                records += 1
                kind = f"{rec.get('entity_type')}/{rec.get('page')}"
                pages[kind] += 1
                for part in ("ng_state", "ld_json", "meta"):
                    walk(rec.get(part), f"{kind}|{part}", seen, examples)
    date = os.path.basename(d).replace("profiles-", "")
    out = os.path.join(config.DATA_DIR, "profiles", date)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "field_inventory.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["page_kind", "field_path", "count", "pages_of_kind", "examples"])
        for path, n in sorted(seen.items()):
            kind, field = path.split("|", 1)
            w.writerow([kind, field, n, pages[kind], " || ".join(examples[path])])
    print(f"{records:,} pages, {len(seen):,} distinct fields -> {out}/field_inventory.csv")


if __name__ == "__main__":
    main()
