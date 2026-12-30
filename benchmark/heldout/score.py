"""Deterministic evidence-and-span scoring. No service, network, answers, or private inputs included."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import random
import re
import unicodedata
from collections import Counter,defaultdict
from pathlib import Path

def compact(value):
    return "".join(unicodedata.normalize("NFKC",value).split())

def digest(value):
    return hashlib.sha256(compact(value).encode()).hexdigest()

def has(text,value):
    # Match full values, not "5" inside "15" or a suffix of a Chinese number.
    x=compact(value)
    if not x:return False
    digits="零〇一二三四五六七八九十百千万亿两"
    prefix=r"(?<![\d.])" if x[0].isdigit() else ""
    if x[0] in digits:
        prefix=rf"(?<![{digits}\d])"
    suffix=r"(?!\d|[.]\d)" if x[-1].isdigit() else ""
    return bool(re.search(prefix+re.escape(x)+suffix,compact(text)))

def read_jsonl(file):
    with file.open(encoding="utf-8-sig") as f:
        for line in f:
            if line.strip():yield json.loads(line)

def keyed(rows):
    out={}
    for item in rows:
        key=item["id"]
        if key in out:raise ValueError(f"duplicate ID {key}")
        out[key]=item
    return out

def check_sorted(cases):
    seen=Counter()
    for x in cases.values():
        seen[x["session"]]+=1
        if x["turn"]!=seen[x["session"]]:raise ValueError("Non-contiguous session")
        if x["kind"]=="triple" and len(x["facts"])!=3:raise ValueError("Not a triple")
        if x["kind"] in ("article","fact","triple") and not x["facts"]:raise ValueError("Missing gold")

class Corpus:
    def __init__(self, catalog, rows):
        self.by_id=keyed(rows)
        self.projects={x["title"]:x["project"] for x in catalog}
        self.files={x["title"]:x["raw_sha256"] for x in catalog}
        if len(self.projects)!=len(catalog):raise ValueError("duplicate title in corpus")
        self.hashes=defaultdict(list)
        for uid,row in self.by_id.items():
            self.hashes[row["project"],digest(row["text"])].append(uid)

    def scope(self,case):
        if not case["project"]:return ""
        title=case["project"]
        if self.files.get(title)!=case["sha256"]:raise ValueError(f"{case['id']} file changed or missing")
        return self.projects[title]

    def addresses(self,case):
        project=self.scope(case)
        ids=[]
        for fact in case["facts"]:
            options=self.hashes[project,fact["row"]]
            if len(options)!=1:
                raise ValueError(f"{case['id']} gold paragraph cannot be located uniquely")
            uid=options[0]
            if not has(self.by_id[uid]["text"],fact["value"]):
                raise ValueError(f"{case['id']} gold span absent")
            ids.append(uid)
        return ids

def markers(answer,refs):
    """Keep question labels out of the scored answer. Reject malformed numbered citations."""
    start=0
    entries=[]
    for mark in re.finditer(r"\[([1-9]\d*)\](?=\s*(?:\n|$))",answer):
        body=answer[start:mark.start()].rsplit("→",1)[-1].strip()
        reference=refs.get(int(mark[1]))
        if not reference or not body or body not in reference["text"]:
            return [],False
        entries.append((reference["id"],body))
        start=mark.end()
    return entries,not answer[start:].strip()

def sentence_match(body,fact,others,article=False):
    text=compact(body)
    values=[fact["value"],*fact.get("aliases",[])]
    if not any(has(text,v) for v in values):return False
    if article:return True
    # Strict binding rejects whole paragraphs pasted as every point.
    if len(text)>max(48,2*max(map(len,values))+12):return False
    for other in others:
        if (other["row"]==fact["row"] and other["value"]!=fact["value"]
            and not has(fact["value"],other["value"]) and has(text,other["value"])):
            return False
    return True

def shown_text(shown):
    pieces=[]
    def walk(value):
        if isinstance(value,str):
            token=value.strip()
            if token.startswith(("[","{")):
                try:
                    walk(json.loads(token))
                    return
                except (ValueError,TypeError,RecursionError):pass
            pieces.append(value)
        elif isinstance(value,(tuple,list)):
            for item in value:walk(item)
        elif isinstance(value,dict):
            for key,item in value.items():
                pieces.append(str(key))
                walk(item)
    walk(shown)
    return compact("\n".join(pieces))

def score_one(case,item,corpus):
    project=corpus.scope(case)
    targets=corpus.addresses(case)
    kind=case["kind"]
    run=item.get("run") or {}
    status=run.get("status","error")
    refs=run.get("citations") or []
    if run and run["question"]!=case["question"]:
        raise ValueError(f"Changed question at {case['id']}")
    claimed={c.get("n"):c for c in refs}
    wrong=any(c.get("project")!=project for c in refs)
    anchored=not wrong and len(claimed)==len(refs) and all(
        c.get("id") in corpus.by_id and
        all(c.get(k)==corpus.by_id[c["id"]].get(k) for k in ("text","project","source","version","locator"))
        for c in refs)
    cx=run.get("context") or {}
    actual=cx.get("project") or ""
    scope=bool(run) and actual==project
    checks={"success":bool(run) and not item.get("error"),"scope":scope,"citations":anchored}
    point_hits=0
    targets_present=None
    shown=None
    ranks=run.get("ranking") or []
    ranking=ranks[-1] if ranks else []
    recall=rank_score=coverage=None
    if targets:
        checks["answered"]=status=="answered"
        matched,clean=markers(run.get("answer",""),claimed)
        issued={c["id"] for c in refs}
        targets_present=set(targets).issubset(issued)
        checks["addresses"]=issued==set(targets)
        checks["verbatim"]=clean
        checks["order"]=[uid for uid,_ in matched]==targets
        facts=case["facts"]
        if anchored and scope and status=="answered" and clean:
            for i,(target,fact) in enumerate(zip(targets,facts)):
                if (i<len(matched) and matched[i][0]==target
                    and sentence_match(matched[i][1],fact,facts,kind=="article")):
                    point_hits+=1
        checks["bound"]=point_hits==len(targets)
        relevant=set(targets)
        recall=len(relevant.intersection(ranking[:5]))/len(relevant)
        rank_score=next((1/(i+1) for i,uid in enumerate(ranking) if uid in relevant),0)
        coverage=recall==1
        if item.get("shown"):
            actual_text=shown_text(item["shown"])
            shown=all(has(actual_text,f["value"]) for f in facts)
    elif kind=="open":
        card=cx.get("overview") or cx.get("overview682") or {}
        checks["opened"]=(status=="answered" and run.get("intent")=="overview" and
            card.get("doc",{}).get("key")==project and bool(refs) and
            card.get("excerpt",{}).get("id") in {c["id"] for c in refs})
        checks["offline"]=run.get("model_calls")==0
    elif kind=="missing":
        checks["refused"]=status=="abstained" and not refs
    elif kind in ("ambiguous","clear"):
        checks["clarified"]=status=="clarify" and not refs and not run.get("projects")
        if kind=="clear":checks["reset"]=cx.get("origin")=="clear"
    else:raise ValueError("unsupported case kind")
    return {
        "id":case["id"],"session":case["session"],"kind":kind,"tags":case["tags"],
        "status":status,"ok":all(checks.values()),"failed":[k for k,v in checks.items() if not v],
        "scope":scope,"wrong_selection":bool(actual) and actual!=project,
        "wrong_citation":wrong,"cited":bool(refs),"retrieved_all_at_5":coverage,
        "recall_at_5":recall,"rr":rank_score,"all_values_in_prompt":shown,
        "targets_cited":targets_present,"point_hits":point_hits,"points":len(targets),
        "tokens":run.get("tokens"),"calls":run.get("model_calls"),
        "wall_ms":item.get("wall_ms",run.get("elapsed_ms")),
    }

def pct(values,q):
    values=sorted(v for v in values if v is not None)
    return round(values[max(0,math.ceil(len(values)*q)-1)],3) if values else None

def summarize(rows):
    def count(key):
        return sum(bool(r[key]) for r in rows)
    latency=[r["wall_ms"] for r in rows if r["status"]!="error"]
    model_latency=[r["wall_ms"] for r in rows if r["calls"]]
    ranked=[r for r in rows if r["retrieved_all_at_5"] is not None]
    shown=[r for r in rows if r["all_values_in_prompt"]]
    return {
        "n":len(rows),"passed":count("ok"),"scope_correct":count("scope"),
        "wrong_selection":count("wrong_selection"),"wrong_citation":count("wrong_citation"),
        "cited_turns":count("cited"),"point_hits":sum(r["point_hits"] for r in rows),
        "points":sum(r["points"] for r in rows),"retrieval_n":len(ranked),
        "all_at_5":count("retrieved_all_at_5"),
        "recall_at_5":round(sum(r["recall_at_5"] for r in ranked)/len(ranked),5) if ranked else None,
        "mrr":round(sum(r["rr"] for r in ranked)/len(ranked),5) if ranked else None,
        "cited_all_n":count("targets_cited"),
        "shown_n":len(shown),"shown_pass":sum(r["ok"] for r in shown),
        "false_refusals":sum(bool(r["points"]) and r["status"]=="abstained" for r in rows),
        "answered_failed":sum(r["status"]=="answered" and not r["ok"] for r in rows),
        "statuses":dict(Counter(r["status"] for r in rows)),
        "calls_reported":sum(r["calls"] or 0 for r in rows),
        "tokens_reported":sum(r["tokens"] or 0 for r in rows),
        "missing_costs":sum(r["tokens"] is None or r["calls"] is None for r in rows),
        "p50_ms":pct(latency,.50),"p95_ms":pct(latency,.95),
        "model_turns":len(model_latency),
        "model_p50_ms":pct(model_latency,.50),"model_p95_ms":pct(model_latency,.95),
    }

def paired(old,new,n=10000):
    """Resample complete sessions. Keep even failed service attempts in the denominator."""
    groups=defaultdict(list)
    improvements=regressions=0
    for a,b in zip(old,new,strict=True):
        if a["id"]!=b["id"]:raise ValueError("unpaired turn")
        improvements+=int(b["ok"] and not a["ok"])
        regressions+=int(a["ok"] and not b["ok"])
        groups[a["session"]].append(int(b["ok"])-int(a["ok"]))
    samples=[(sum(v),len(v)) for v in groups.values()]
    ci=[]
    if len(samples)>1:
        rng=random.Random(17751)
        for _ in range(n):
            take=rng.choices(samples,k=len(samples))
            ci.append(100*sum(d for d,_ in take)/sum(m for _,m in take))
    return {"gain":improvements,"loss":regressions,"sessions":len(groups),
        "delta_pp":round(100*(improvements-regressions)/len(old),3),
        "paired_ci95_pp":[pct(ci,.025),pct(ci,.975)]}

def versions(root,name):
    catalog=json.loads((root/(name+".catalog.json")).read_text(encoding="utf-8-sig"))
    return Corpus(catalog,read_jsonl(root/(name+".index.jsonl")))

def score_suite(root,name,cases):
    responses=keyed(read_jsonl(root/(name+".jsonl")))
    if cases.keys()!=responses.keys():
        raise ValueError("Answer IDs missing or extra; refusing partial results")
    corpus=versions(root,name)
    return [score_one(case,responses[k],corpus) for k,case in cases.items()]

def compare(root,names):
    cases=keyed(read_jsonl(root/"questions.jsonl"))
    check_sorted(cases)
    results={name:score_suite(root,name,cases) for name in names}
    for name,rows in results.items():
        with (root/(name+".graded.jsonl")).open("w",encoding="utf8",newline="\n")as out:
            for row in rows:out.write(json.dumps(row,ensure_ascii=False)+"\n")
    summary={}
    def report(key,indices):
        selected={nm:[rows[i]for i in indices] for nm,rows in results.items()}
        block={nm:summarize(rows) for nm,rows in selected.items()}
        block["paired"]={name:paired(selected[names[0]],selected[name]) for name in names[1:]}
        summary[key]=block
    report("all",range(len(cases)))
    groups=defaultdict(list)
    for i,case in enumerate(cases.values()):
        for key in ("kind/"+case["kind"],*["tag/"+t for t in case["tags"]]):groups[key].append(i)
        if case["kind"]=="triple":
            if all(records[i]["retrieved_all_at_5"] for records in results.values()):
                groups["conditional/all_retrieved_triple"].append(i)
            if all(records[i]["all_values_in_prompt"] for records in results.values()):
                groups["conditional/all_shown_triple"].append(i)
    for key,indices in sorted(groups.items()):report(key,indices)
    return summary

def main():
    parser=argparse.ArgumentParser(description="Read local runs and compare all versions to the first one.")
    parser.add_argument("root",type=Path)
    parser.add_argument("versions",nargs="+")
    parser.add_argument("--check",action="store_true",help="Only bind references to supplied index snapshots")
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    if args.check:
        cases=keyed(read_jsonl(args.root/"questions.jsonl"))
        check_sorted(cases)
        for name in args.versions:
            corpus=versions(args.root,name)
            print(name,len(cases),sum(len(corpus.addresses(x)) for x in cases.values()))
        return
    summary=compare(args.root,args.versions)
    if args.out:args.out.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps({k:v for k,v in summary.items() if k in ("all","kind/triple")},ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
