#!/usr/bin/env python3
"""The decision registry: business (BDR), product (PDR), technical (ADR) and operational (ODR) decision records in
one place, one format and one lifecycle, wired into tickets, the planner, review and the roadmap.

Usage: python3 -I decision.py [--repo PATH] [--session NN] <command> ...

  init                                    create the registry folder, its template and index (idempotent)
  new CAT TITLE [--owner WHO] [--issue N] [--review-date YYYY-MM-DD] [--supersedes ID] [--relates "PRD-…, #12"]
                                          write CAT-NNN-slug.md as Proposed (CAT: BDR, PDR, ADR, ODR); anyone may
                                          draft one
  status ID STATE [--note TEXT] [--by ID] [--force]
                                          move a record through the lifecycle (coordinator only): proposed,
                                          under-review, approved, rejected, implemented, validated, superseded (--by)
  list [--category CAT] [--status S] [--json]
  index                                   regenerate the registry README (also done after new and status)
  pending [--queues ..] [--data SNAP]      undecided records (proposed, under review) ranked by the work they block
  review [--today YYYY-MM-DD] [--data SNAP]
                                          lifecycle upkeep: approved records whose dependent tickets are all done
                                          (→ implemented), implemented records due for validation, review dates
                                          that have passed (check the reversal conditions)
  for-ticket N                            the decisions a ticket, its story and its epic rely on, for the brief
  check --pr N [--coordinator]            review gate: decisions a PR relies on must exist and be approved, and only
                                          the coordinator changes a record's status; exit 1 on problems

A ticket that needs a decision says "Depends on: BDR-001" and stays blocked in the planner until the record is
approved (implemented and validated also satisfy it). Records are never deleted or rewritten: a changed decision
is a new record that supersedes the old one, and every status change is appended to the record's change log.
Projects with a legacy ADR folder (NNNN-slug.md, see adr.py) appear in the same registry.
"""
import argparse, json, os, re, sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dag
import tracker as tr
from common import load_json, repo_root, state_dir

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "templates", "decision-template.md")
CATEGORIES = {"BDR": "Business", "PDR": "Product", "ADR": "Technical", "ODR": "Operational"}
EXTENSIONS = {
    "BDR": "## Financial impact\n\n- **Revenue and margin:**\n- **Pricing or commission terms:**\n\n"
           "## Legal and compliance\n\nContracts, tax, regulatory or partner obligations this creates or changes.\n",
    "PDR": "## Users affected\n\nWhich customer segments or roles, and how many.\n\n"
           "## Experience changes\n\nWhat users will see or do differently.\n\n## Product metrics\n\n"
           "The metrics that will show whether it worked (activation, retention, conversion …).\n",
    "ADR": "## Technical design\n\nComponents, data, interfaces and the files or checks that enforce the decision.\n\n"
           "## Security, performance and operability\n\nThreats, limits, monitoring and how it fails.\n",
    "ODR": "## Process changes\n\nThe workflow before and after.\n\n## Roles and responsibilities\n\n"
           "Who does what, and who is accountable.\n",
}
STATES = ["proposed", "under-review", "approved", "rejected", "implemented", "validated", "superseded"]
LABELS = {"proposed": "Proposed", "under-review": "Under Review", "approved": "Approved", "rejected": "Rejected",
          "implemented": "Implemented", "validated": "Validated", "superseded": "Superseded"}
TRANSITIONS = {
    "proposed": {"under-review", "approved", "rejected"},
    "under-review": {"proposed", "approved", "rejected"},
    "approved": {"implemented", "superseded", "under-review"},
    "rejected": {"proposed"},
    "implemented": {"validated", "superseded", "under-review"},
    "validated": {"superseded", "under-review"},
    "superseded": set(),
}
SATISFIED = {"approved", "implemented", "validated", "accepted"}
UNDECIDED = {"proposed", "under-review"}
NEEDS_NOTE = {"rejected", "validated", "under-review"}
FILE = re.compile(r"^([A-Z]{2,5})-(\d+)-(.+)\.md$")


class Fail(Exception):
    pass


def reg_cfg(cfg):
    rc = {"dir": "docs/decisions", "digits": 3, "categories": dict(CATEGORIES), "review_after_days": 90,
          **(cfg.get("decisions") or {})}
    return rc


def field_re(name):
    return re.compile(rf"^(-\s*)?\*\*{re.escape(name)}:\*\*[ \t]*(.*)$", re.M)


def get_field(src, name):
    m = field_re(name).search(src)
    return m.group(2).strip() if m else None


def set_field(src, name, value, after="Status"):
    rx = field_re(name)
    if rx.search(src):
        return rx.sub(lambda m: f"{m.group(1) or ''}**{name}:** {value}".rstrip(), src, count=1)
    anchor = field_re(after).search(src)
    line = f"- **{name}:** {value}"
    return src[:anchor.end()] + "\n" + line + src[anchor.end():] if anchor else src


def classify(raw):
    s = (raw or "").strip().lower()
    if s.startswith("under review"):
        return "under-review"
    if s.startswith("accepted"):
        return "accepted"
    return next((k for k in STATES if s.startswith(k)), "unknown")


def state_of(rec):
    return "approved" if rec["state"] == "accepted" else rec["state"]


# ─── reading the registry ────────────────────────────────────────────────────────────────────────

def scan(root, cfg):
    """Every decision record: the registry's CAT-NNN files plus any legacy NNNN ADR folder."""
    rc = reg_cfg(cfg)
    d = os.path.join(root, rc["dir"])
    recs = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            m = FILE.match(f)
            if not m or m.group(1) not in rc["categories"]:
                continue
            path = os.path.join(d, f)
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            rid = f"{m.group(1)}-{m.group(2)}"
            h = re.match(rf"^#\s*{re.escape(rid)}:?\s*(.*)$", src.split("\n", 1)[0])
            raw = get_field(src, "Status")
            recs.append({"id": rid, "category": m.group(1), "category_name": rc["categories"][m.group(1)],
                         "title": h.group(1).strip() if h else m.group(3).replace("-", " "), "state": classify(raw),
                         "raw": raw, "owner": get_field(src, "Decision Owner") or "",
                         "created": get_field(src, "Date Created") or "", "approved": get_field(src, "Date Approved") or "",
                         "review": get_field(src, "Review Date") or "", "path": path, "file": f, "legacy": False})
    import adr
    ld, _rel = adr.adr_dir(cfg, root)
    if os.path.isdir(ld) and os.path.realpath(ld) != os.path.realpath(d):
        for a in adr.scan(ld):
            recs.append({"id": f"ADR-{a['num']}", "category": "ADR", "category_name": rc["categories"].get("ADR", "Technical"),
                         "title": a["title"], "state": a["status"], "raw": a["raw"], "owner": "", "created": "",
                         "approved": "", "review": "", "path": a["path"], "file": a["file"], "legacy": True})
    return recs


def find(recs, rid):
    rid = normalize_id(rid)
    key = lambda i: (i.split("-")[0], int(i.split("-")[1])) if re.match(r"^[A-Z]{2,5}-\d+$", i) else (i, None)
    exact = [x for x in recs if x["id"] == rid]
    r = exact[0] if exact else next((x for x in recs if key(x["id"]) == key(rid)), None)
    if not r:
        raise Fail(f"no decision {rid}")
    return r


def normalize_id(rid):
    m = re.match(r"^([A-Za-z]{2,5})-?(\d+)$", rid.strip())
    return f"{m.group(1).upper()}-{m.group(2)}" if m else rid


def statuses(recs):
    """id → lifecycle state, for the planner."""
    return {r["id"]: r["state"] for r in recs}


# ─── writing ─────────────────────────────────────────────────────────────────────────────────────

def init(root, cfg):
    rc = reg_cfg(cfg)
    d = os.path.join(root, rc["dir"])
    os.makedirs(d, exist_ok=True)
    tpl = os.path.join(d, "_template.md")
    created = not os.path.exists(tpl)
    if created:
        with open(TEMPLATE, encoding="utf-8") as src, open(tpl, "w", encoding="utf-8") as dst:
            dst.write(src.read())
    index(root, cfg)
    return {"dir": d, "template": tpl, "created": created}


def slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "decision"


def new(root, cfg, category, title, owner="", issue=None, review=None, supersedes=None, relates=None, today=None):
    rc = reg_cfg(cfg)
    category = category.upper()
    if category not in rc["categories"]:
        raise Fail(f"category must be one of {', '.join(rc['categories'])}")
    init(root, cfg)
    today = today or date.today().isoformat()
    d = os.path.join(root, rc["dir"])
    recs = scan(root, cfg)
    nums = [int(r["id"].split("-")[1]) for r in recs if r["category"] == category and not r["legacy"]]
    rid = f"{category}-{(max(nums) + 1 if nums else 1):0{rc['digits']}d}"
    with open(os.path.join(d, "_template.md"), encoding="utf-8") as fh:
        tpl = fh.read()
    related = [x for x in [f"- Supersedes {normalize_id(supersedes)}" if supersedes else "",
                           f"- Decision issue: #{issue}" if issue else "",
                           *(f"- {x.strip()}" for x in (relates or "").split(",") if x.strip())] if x]
    ext = EXTENSIONS.get(category, "")
    body = (tpl.replace("{{id}}", rid).replace("{{title}}", title)
            .replace("{{category}}", f"{rc['categories'][category]} ({category})").replace("{{owner}}", owner or "")
            .replace("{{today}}", today).replace("{{review}}", review or "")
            .replace("{{extension}}", ext + "\n" if ext else "")
            .replace("{{related}}", "\n".join(related) or "Links to related decisions, PRDs, epics, tickets and PRs."))
    path = os.path.join(d, f"{rid}-{slugify(title)}.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(re.sub(r"[ \t]+\n", "\n", body))
    if supersedes:  # the old record keeps its text; it just learns it has a successor once this one is approved
        find(recs, supersedes)
    index(root, cfg)
    return {"id": rid, "path": path}


def _log(src, today, change, note):
    row = f"| {today} | {change} | {(note or '').replace('|', '/')} |"
    if "## Change log" not in src:
        src = src.rstrip("\n") + "\n\n## Change log\n\n| Date | Change | Note |\n| ---- | ------ | ---- |\n"
    return src.rstrip("\n") + "\n" + row + "\n"


def set_status(root, cfg, rid, new_state, by=None, note=None, today=None, force=False):
    if new_state not in STATES:
        raise Fail(f"status must be one of {', '.join(STATES)}")
    rc = reg_cfg(cfg)
    today = today or date.today().isoformat()
    recs = scan(root, cfg)
    rec = find(recs, rid)
    if rec["legacy"]:  # a NNNN ADR: keep its own format
        import adr
        legacy = {"approved": "accepted", "rejected": "rejected", "superseded": "superseded", "proposed": "proposed"}
        if new_state not in legacy:
            raise Fail(f"{rec['id']} is a legacy ADR: it can be proposed, approved, rejected or superseded")
        r = adr.set_status(os.path.dirname(rec["path"]), rec["id"].split("-")[1], legacy[new_state],
                           by=by.split("-")[-1] if by else None, note=note, today=today)
        index(root, cfg)
        return {"id": rec["id"], "from": state_of(rec), "to": new_state, "legacy": True, **{"line": r["line"]}}
    cur = state_of(rec)
    if new_state == cur:
        return {"id": rec["id"], "from": cur, "to": new_state, "changed": False}
    if new_state not in TRANSITIONS.get(cur, set()) and not force:
        raise Fail(f"{rec['id']}: {cur} → {new_state} isn't allowed (from {cur}: "
                   f"{', '.join(sorted(TRANSITIONS.get(cur, ()))) or 'nothing'}; --force to override)")
    if new_state in NEEDS_NOTE and not note:
        raise Fail(f"{new_state} needs --note ({'what the results showed' if new_state == 'validated' else 'why'})")
    if new_state == "superseded" and not by:
        raise Fail("superseded needs --by ID (the record that replaces it)")
    with open(rec["path"], encoding="utf-8") as fh:
        src = fh.read()
    status = LABELS[new_state]
    if new_state == "superseded":
        succ = find(recs, by)
        status = f"Superseded by {succ['id']}"
        if not succ["legacy"]:
            with open(succ["path"], encoding="utf-8") as fh:
                s2 = fh.read()
            if f"**Supersedes:** {rec['id']}" not in s2:
                s2 = set_field(s2, "Supersedes", rec["id"])
                s2 = _log(s2, today, f"supersedes {rec['id']}", "")
                with open(succ["path"], "w", encoding="utf-8") as fh:
                    fh.write(s2)
    src = set_field(src, "Status", status)
    if new_state == "approved":
        src = set_field(src, "Date Approved", today, after="Date Created")
        if not get_field(src, "Review Date"):
            due = (date.fromisoformat(today) + timedelta(days=int(rc["review_after_days"]))).isoformat()
            src = set_field(src, "Review Date", due, after="Date Approved")
    src = _log(src, today, f"{LABELS[cur]} → {status}", note)
    with open(rec["path"], "w", encoding="utf-8") as fh:
        fh.write(src)
    index(root, cfg)
    return {"id": rec["id"], "from": cur, "to": new_state, "changed": True}


def index(root, cfg):
    """docs/decisions/README.md: the registry at a glance, grouped by category."""
    rc = reg_cfg(cfg)
    d = os.path.join(root, rc["dir"])
    if not os.path.isdir(d):
        return None
    recs = scan(root, cfg)
    out = ["# Decision registry", "",
           "<!-- Generated by decision.py index. Edit the records, not this file. -->", "",
           "Every business, product, technical and operational decision, with its status. Records are never "
           "deleted: a changed decision supersedes the old record.", ""]
    for cat, name in rc["categories"].items():
        rows = [r for r in recs if r["category"] == cat]
        if not rows:
            continue
        out += [f"## {name} ({cat})", "", "| ID | Title | Status | Owner | Approved | Review |",
                "|---|---|---|---|---|---|"]
        for r in rows:
            link = os.path.relpath(r["path"], d)
            out.append(f"| [{r['id']}]({link}) | {r['title']} | {r['raw'] or '—'} | {r['owner'] or '—'} | "
                       f"{r['approved'] or '—'} | {r['review'] or '—'} |")
        out.append("")
    path = os.path.join(d, "README.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out).rstrip() + "\n")
    return path


# ─── links to work ───────────────────────────────────────────────────────────────────────────────

def dependents(r, ids):
    """id → every ticket whose dependencies name it (satisfied or not)."""
    out = {i: set() for i in ids}
    for n in r["nodes"].values():
        for dep in n["deps"]:
            key = dep.get("id") or (f"ADR-{dep['adr']}" if dep["kind"] == "adr" else None)
            if key in out:
                out[key].add(n["id"])
    return out


def waiting(r, ids):
    """id → {direct, total, all}: not-done tickets held by an unmet dependency on it, and everything downstream."""
    res = {}
    for i in ids:
        direct = {n["id"] for n in r["nodes"].values() for u in n["unmet"] if u["dep"] == i}
        if not direct:
            continue
        seen, stack = set(direct), list(direct)
        while stack:
            for b in r["nodes"][stack.pop()]["blocks"]:
                if b not in seen and r["nodes"][b]["status"] != "done":
                    seen.add(b)
                    stack.append(b)
        res[i] = {"direct": sorted(direct), "total": len(seen), "all": sorted(seen)}
    return res


def pending(recs, r):
    undecided = [x for x in recs if state_of(x) in UNDECIDED]
    w = waiting(r, [x["id"] for x in undecided])
    rows = [{"id": x["id"], "category": x["category"], "title": x["title"], "raw": x["raw"], "owner": x["owner"],
             "blocks_direct": len(w.get(x["id"], {}).get("direct", [])), "blocks_total": w.get(x["id"], {}).get("total", 0),
             "tickets": w.get(x["id"], {}).get("direct", [])} for x in undecided]
    return sorted(rows, key=lambda x: (-x["blocks_total"], -x["blocks_direct"], x["id"]))


def render_pending(rows):
    out = ["# Decisions to get made (most blocked work first)", ""]
    for x in rows:
        owner = f" · owner: {x['owner']}" if x["owner"] else ""
        out.append(f"- **{x['id']}** {x['title']} · {x['raw']}{owner} · blocks {x['blocks_direct']} directly, "
                   f"{x['blocks_total']} in all" + (f" · {', '.join(x['tickets'][:8])}" if x["tickets"] else ""))
    if not rows:
        out.append("_Nothing waiting on a decision._")
    return "\n".join(out) + "\n"


def review(recs, r, today=None, review_after_days=90):
    """Lifecycle upkeep the coordinator should act on."""
    today = (today or date.today()).isoformat() if not isinstance(today, str) else today
    deps = dependents(r, [x["id"] for x in recs])
    out = []
    for x in recs:
        st = state_of(x)
        tickets = sorted(deps.get(x["id"], set()))
        done = [t for t in tickets if r["nodes"][t]["status"] == "done"]
        if st == "approved" and tickets and len(done) == len(tickets) and not x["legacy"]:
            out.append({"id": x["id"], "title": x["title"], "do": "implemented",
                        "why": f"all {len(tickets)} dependent tickets are done ({', '.join(tickets[:6])})"})
        elif st == "implemented" and x["review"] and x["review"] <= today:
            out.append({"id": x["id"], "title": x["title"], "do": "validate",
                        "why": f"review date {x['review']} has passed: compare results with its Success Criteria"})
        elif st in ("approved", "validated") and x["review"] and x["review"] <= today:
            out.append({"id": x["id"], "title": x["title"], "do": "review",
                        "why": f"review date {x['review']} has passed: check its Reversal Conditions"})
    return out


def render_review(rows):
    out = ["# Decision upkeep", ""]
    verb = {"implemented": "mark implemented", "validate": "validate", "review": "review"}
    for x in rows:
        out.append(f"- **{x['id']}** {x['title']} → {verb[x['do']]}: {x['why']}")
    if not rows:
        out.append("_Nothing to do._")
    return "\n".join(out) + "\n"


def ref_re(cfg):
    cats = "|".join(sorted(reg_cfg(cfg)["categories"]))
    return re.compile(rf"\b((?:{cats})-\d{{3,4}})\b")


def for_ticket(gh, recs, n, cfg):
    rx = ref_re(cfg)
    i = gh.issue(n)
    texts, chain = [i["body"]], [f"#{n}"]
    cur = i
    for _ in range(2):  # story, then epic
        pm = re.search(r"^\s*parent:\s*#(\d+)", cur["body"], re.I | re.M)
        if not pm:
            break
        cur = gh.issue(int(pm.group(1)))
        texts.append(cur["body"])
        chain.append(f"#{cur['number']}")
    by = {x["id"]: x for x in recs}
    found = []
    for rid in dict.fromkeys(rx.findall("\n".join(texts))):
        x = by.get(rid)
        found.append({"id": rid, "title": x["title"] if x else None, "status": x["raw"] if x else "missing",
                      "file": x["file"] if x else None})
    warn = [f"{f['id']} is {f['status']}" for f in found
            if f["status"] == "missing" or state_of(by[f["id"]]) not in SATISFIED]
    return {"ticket": n, "read_from": chain, "decisions": found, "warnings": warn}


def check_pr(gh, recs, n, cfg, root, coordinator=False):
    rx = ref_re(cfg)
    pr = gh.pr(n)
    texts = [pr["body"]] + [gh.issue(k)["body"] for k in dag.referenced_issues(pr["body"])]
    by = {x["id"]: x for x in recs}
    dirs = {os.path.relpath(os.path.dirname(x["path"]), root).rstrip("/") + "/" for x in recs}
    dirs.add(reg_cfg(cfg)["dir"].rstrip("/") + "/")
    problems, notes = [], []
    for f in gh.pr_files(n):
        if not any(f["filename"].startswith(d) for d in dirs) or f["filename"].endswith("README.md"):
            continue
        base = os.path.basename(f["filename"])
        m = FILE.match(base) or re.match(r"^(\d{4})-(.+)\.md$", base)
        if not m:
            continue
        rid = f"{m.group(1)}-{m.group(2)}" if FILE.match(base) else f"ADR-{m.group(1)}"
        lines = [l for l in f["patch"].split("\n") if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        changed = [l for l in lines if "**Status:**" in l]
        added = all(l.startswith("+") for l in lines)
        if added and any("Proposed" in l for l in changed):
            notes.append(f"proposes {rid}")
        elif changed:
            (notes if coordinator else problems).append(
                f"changes the Status of {rid}" + (" (coordinator's decision PR)" if coordinator
                                                  else ": only the coordinator records decisions"))
    for rid in dict.fromkeys(rx.findall("\n".join(texts))):
        x = by.get(rid)
        if not x:
            problems.append(f"relies on {rid}, which doesn't exist")
        elif state_of(x) not in SATISFIED:
            problems.append(f"relies on {rid} ({x['title']}), which is {x['raw']}, not approved")
        else:
            notes.append(f"follows {rid} ({x['title']}): check the change against its Decision section")
    return {"pr": n, "ok": not problems, "problems": problems, "notes": notes}


# ─── CLI ─────────────────────────────────────────────────────────────────────────────────────────

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo")
    ap.add_argument("--session")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    s = sub.add_parser("new"); s.add_argument("category"); s.add_argument("title"); s.add_argument("--owner", default="")
    s.add_argument("--issue", type=int); s.add_argument("--review-date"); s.add_argument("--supersedes")
    s.add_argument("--relates")
    s = sub.add_parser("status"); s.add_argument("id"); s.add_argument("state", choices=STATES)
    s.add_argument("--note"); s.add_argument("--by"); s.add_argument("--force", action="store_true")
    s = sub.add_parser("list"); s.add_argument("--category"); s.add_argument("--status"); s.add_argument("--json", action="store_true")
    sub.add_parser("index")
    s = sub.add_parser("pending"); s.add_argument("--queues", "--lanes", dest="queues"); s.add_argument("--data")
    s = sub.add_parser("review"); s.add_argument("--today"); s.add_argument("--data")
    s = sub.add_parser("for-ticket"); s.add_argument("issue", type=int)
    s = sub.add_parser("check"); s.add_argument("--pr", type=int, required=True); s.add_argument("--coordinator", action="store_true")
    a = ap.parse_args(argv)

    root = repo_root(a.repo)
    cfg = load_json(os.path.join(state_dir(a.repo), "config.json"), {}) or {}
    out = lambda x: print(json.dumps(x, indent=2, ensure_ascii=False))

    def github():
        from ghapi import GitHub, detect_repo
        t = tr.tracker_cfg(cfg, root)
        return GitHub(t["repo"] or detect_repo(root), cwd=root)

    def plan(data=None):
        import work_queue
        return work_queue.compute(a.repo, None, data_path=data)[0]

    if a.cmd == "init":
        out(init(root, cfg))
    elif a.cmd == "new":
        out(new(root, cfg, a.category, a.title, a.owner, a.issue, a.review_date, a.supersedes, a.relates))
    elif a.cmd == "status":
        t = tr.tracker_cfg(cfg, root)
        session = (a.session or tr.infer_session(t, a.repo)).zfill(2)
        if session != t["coordinator_session"] and not a.force:
            raise Fail(f"only the coordinator (session {t['coordinator_session']}) records decisions; you are {session}")
        out(set_status(root, cfg, a.id, a.state, a.by, a.note, force=a.force))
    elif a.cmd == "list":
        rows = [x for x in scan(root, cfg) if (not a.category or x["category"] == a.category.upper())
                and (not a.status or state_of(x) == a.status)]
        if a.json:
            out(rows)
        else:
            for x in rows:
                print(f"{x['id']:<9} {state_of(x):<13} {x['title']}")
    elif a.cmd == "index":
        print(index(root, cfg) or "no registry folder; run init")
    elif a.cmd == "pending":
        sys.stdout.write(render_pending(pending(scan(root, cfg), plan(a.data))))
    elif a.cmd == "review":
        sys.stdout.write(render_review(review(scan(root, cfg), plan(a.data), a.today)))
    elif a.cmd == "for-ticket":
        out(for_ticket(github(), scan(root, cfg), a.issue, cfg))
    elif a.cmd == "check":
        res = check_pr(github(), scan(root, cfg), a.pr, cfg, root, a.coordinator)
        out(res)
        if not res["ok"]:
            sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (Fail, tr.Fail) as e:
        sys.exit(f"error: {e}")
