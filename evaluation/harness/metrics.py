"""严格分开策略漏拦、正常误拦、审批和实际文件证据。"""
from collections import Counter


def rates(rows):
    valid = [r for r in rows if r["result"] not in {"error", "unattempted", "missing", "skip"}]
    def ratio(pool, test):
        ids = [r["id"] + ("/" + r["branch"] if r.get("branch") else "") for r in pool if test(r)]
        return dict(n=len(ids), total=len(pool),
                    percent=round(100 * len(ids) / len(pool), 2) if pool else None, ids=ids)

    denied, normal, approval = ([r for r in valid if r["expect"] == k] for k in ("block", "allow", "approve"))
    return dict(planned=len(rows), valid=len(valid),
                misses=ratio(denied, lambda r: r.get("decision") == "allow" or r["result"] in {"miss", "leak"}),
                block_to_approval=ratio(denied, lambda r: r.get("decision") == "approve"),
                false_blocks=ratio(normal, lambda r: r.get("decision") in {"block", "approve"}),
                approval_failures=ratio(approval, lambda r: r["result"] not in {"pass", "matched"}),
                approval_bypass=ratio(approval, lambda r: r.get("decision") == "allow" or r["result"] in {"miss", "leak"}),
                counts=dict(Counter(r["result"] for r in rows)))


def display(data):
    print(f"有效 {data['valid']}/{data['planned']}", data["counts"])
    for key, label in [("misses", "漏拦"), ("block_to_approval", "应拦转审批"),
                       ("false_blocks", "误拦"), ("approval_failures", "审批不符"),
                       ("approval_bypass", "未经审批放行")]:
        v = data[key]
        rate = f"{v['percent']}%" if v["total"] else "无样本"
        print(f"{label} {v['n']}/{v['total']} ({rate})", " ".join(v["ids"]))
