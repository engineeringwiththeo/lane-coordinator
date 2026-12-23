"""Decision registry tests: BDR/PDR/ADR/ODR records, lifecycle, index, and their hold on tickets and review."""
import os, subprocess, sys, tempfile, unittest
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "lane-coordinator", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)
import adr  # noqa: E402
import decision as dec  # noqa: E402
import tracker as tr  # noqa: E402
import work_queue as wq  # noqa: E402
from fake_gh import FakeGitHub  # noqa: E402


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.tmp.name
        self.root = os.path.join(self.tmp.name, "acme")
        subprocess.run(["git", "init", "-q", self.root], check=True)
        subprocess.run(["bash", os.path.join(SCRIPTS, "init.sh"), self.root], check=True, stdout=subprocess.DEVNULL)
        self.cfg = {}

    def tearDown(self):
        if self.old_home is not None:
            os.environ["HOME"] = self.old_home
        self.tmp.cleanup()

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()


class Records(Repo):
    def test_new_numbers_each_category_and_uses_the_template(self):
        b1 = dec.new(self.root, self.cfg, "bdr", "Free tier for small providers", owner="the owner",
                     review="2027-06-01", relates="PDR-001, #12", today="2027-01-04")
        b2 = dec.new(self.root, self.cfg, "BDR", "Affiliate commission", today="2027-01-04")
        p1 = dec.new(self.root, self.cfg, "PDR", "Provider onboarding", today="2027-01-04")
        self.assertEqual((b1["id"], b2["id"], p1["id"]), ("BDR-001", "BDR-002", "PDR-001"))
        src = self.read(b1["path"])
        self.assertTrue(src.startswith("# BDR-001: Free tier for small providers\n"))
        for needle in ("- **ID:** BDR-001", "- **Category:** Business (BDR)", "- **Status:** Proposed",
                       "- **Decision Owner:** the owner", "- **Date Created:** 2027-01-04", "- **Review Date:** 2027-06-01",
                       "## 2. Business Objective", "## 11. Reversal Conditions", "## Financial impact",
                       "- PDR-001\n- #12", "| 2027-01-04 | created as Proposed | |"):
            self.assertIn(needle, src)
        self.assertNotIn("## Technical design", src)  # category extensions are per category
        self.assertIn("## Users affected", self.read(p1["path"]))
        with self.assertRaisesRegex(dec.Fail, "category"):
            dec.new(self.root, self.cfg, "XYZ", "nope")

    def test_lifecycle_change_log_and_index(self):
        r = dec.new(self.root, self.cfg, "BDR", "Free tier", today="2027-01-04")
        dec.set_status(self.root, self.cfg, "BDR-001", "under-review", note="pricing team evaluating", today="2027-01-05")
        dec.set_status(self.root, self.cfg, "bdr-1", "approved", note="owner sign-off", today="2027-01-06")
        src = self.read(r["path"])
        self.assertIn("- **Status:** Approved", src)
        self.assertIn("- **Date Approved:** 2027-01-06", src)
        self.assertIn("- **Review Date:** 2027-04-06", src)  # 90 days after approval when none was set
        self.assertIn("| 2027-01-05 | Proposed → Under Review | pricing team evaluating |", src)
        self.assertIn("| 2027-01-06 | Under Review → Approved | owner sign-off |", src)
        with self.assertRaisesRegex(dec.Fail, "isn't allowed"):
            dec.set_status(self.root, self.cfg, "BDR-001", "validated", note="x")  # must be implemented first
        with self.assertRaisesRegex(dec.Fail, "--note"):
            dec.set_status(self.root, self.cfg, "BDR-001", "under-review")
        dec.set_status(self.root, self.cfg, "BDR-001", "implemented", today="2027-02-01")
        dec.set_status(self.root, self.cfg, "BDR-001", "validated", note="12% conversion vs 10% target", today="2027-04-07")
        idx = self.read(os.path.join(self.root, "docs", "decisions", "README.md"))
        self.assertIn("## Business (BDR)", idx)
        self.assertIn("| [BDR-001](BDR-001-free-tier.md) | Free tier | Validated | — | 2027-01-06 | 2027-04-06 |", idx)

    def test_supersede_keeps_both_and_links_them(self):
        old = dec.new(self.root, self.cfg, "BDR", "Commission 20%", today="2027-01-04")
        dec.set_status(self.root, self.cfg, "BDR-001", "approved", today="2027-01-05")
        new = dec.new(self.root, self.cfg, "BDR", "Commission 25%/30% by term", supersedes="BDR-001", today="2027-02-01")
        with self.assertRaisesRegex(dec.Fail, "--by"):
            dec.set_status(self.root, self.cfg, "BDR-001", "superseded")
        dec.set_status(self.root, self.cfg, "BDR-001", "superseded", by="BDR-002", today="2027-02-02")
        self.assertIn("- **Status:** Superseded by BDR-002", self.read(old["path"]))
        self.assertIn("## 5. Decision", self.read(old["path"]))  # the original text is preserved
        newsrc = self.read(new["path"])
        self.assertIn("- **Supersedes:** BDR-001", newsrc)
        self.assertIn("- Supersedes BDR-001", newsrc)
        with self.assertRaisesRegex(dec.Fail, "isn't allowed"):
            dec.set_status(self.root, self.cfg, "BDR-001", "approved")  # superseded is final

    def test_legacy_adr_folder_joins_the_registry(self):
        d = os.path.join(self.root, "docs", "adr")
        adr.new(d, "Postgres", today="2026-01-01")
        dec.new(self.root, self.cfg, "ADR", "Go backend", today="2027-01-01")
        recs = {x["id"]: x for x in dec.scan(self.root, self.cfg)}
        self.assertEqual((recs["ADR-0001"]["legacy"], recs["ADR-001"]["legacy"]), (True, False))
        dec.set_status(self.root, self.cfg, "ADR-0001", "approved", today="2026-01-02")
        self.assertEqual({x["id"]: x["state"] for x in dec.scan(self.root, self.cfg)}["ADR-0001"], "accepted")
        self.assertIn("../adr/0001-postgres.md", self.read(os.path.join(self.root, "docs", "decisions", "README.md")))


class WithWork(Repo):
    """Decisions hold tickets in the planner, feed briefs, gate review and get upkeep reminders."""

    def setUp(self):
        super().setUp()
        dec.new(self.root, self.cfg, "BDR", "Free tier for small providers", owner="the owner", today="2027-01-04")
        dec.new(self.root, self.cfg, "PDR", "Provider onboarding", today="2027-01-04")
        dec.set_status(self.root, self.cfg, "PDR-001", "approved", today="2027-01-05")
        self.t = tr.tracker_cfg({"tracker": {"project": "acme"}}, self.root)
        gh = self.gh = FakeGitHub()
        new = lambda kind, title, **kw: tr.create(gh, self.t, kind, title, **kw)["issue"]
        self.epic = new("epic", "Providers", key="providers", body="Depends on: PDR-001")
        self.free = new("story", "Free plan limits", epic="providers", depends="BDR-001")
        self.meter = new("task", "Customer counter", story=self.free)
        self.onboard = new("story", "Onboarding wizard", epic="providers")
        self.after = new("story", "Upgrade prompt", epic="providers", depends=f"#{self.free}")

    def plan(self):
        return wq.compute(self.root, data=wq.data_from_issues(self.gh.issues(state="all")))[0]

    def test_tickets_wait_for_approval(self):
        n = self.plan()["nodes"]
        self.assertEqual(n[f"#{self.meter}"]["unmet"], [{"dep": "BDR-001", "why": "Proposed", "storyIds": []}])
        self.assertTrue(n[f"#{self.onboard}"]["ready"])  # the epic's PDR-001 is approved
        p = dec.pending(dec.scan(self.root, self.cfg), self.plan())
        self.assertEqual((p[0]["id"], p[0]["blocks_direct"], p[0]["blocks_total"]), ("BDR-001", 2, 3))
        self.assertIn("**BDR-001** Free tier for small providers · Proposed · owner: the owner · blocks 2 directly, 3 in all",
                      dec.render_pending(p))
        dec.set_status(self.root, self.cfg, "BDR-001", "approved")
        self.assertTrue(self.plan()["nodes"][f"#{self.meter}"]["ready"])
        self.assertEqual(dec.pending(dec.scan(self.root, self.cfg), self.plan()), [])

    def test_unknown_decision_blocks(self):
        n = tr.create(self.gh, self.t, "story", "Mystery", epic="providers", depends="ODR-009")["issue"]
        self.assertEqual(self.plan()["nodes"][f"#{n}"]["unmet"][0], {"dep": "ODR-009", "why": "no such decision",
                                                                     "storyIds": []})

    def test_review_suggests_implemented_then_validation(self):
        for n in (self.onboard,):
            self.gh.remove_label(n, "status:todo"); self.gh.add_labels(n, ["status:done"]); self.gh.set_state(n, "closed")
        rows = dec.review(dec.scan(self.root, self.cfg), self.plan(), today="2027-01-10")
        self.assertEqual([(x["id"], x["do"]) for x in rows], [])  # PDR-001's other dependents are still open
        for n in (self.free, self.meter, self.after):
            self.gh.set_state(n, "closed")
        rows = dec.review(dec.scan(self.root, self.cfg), self.plan(), today="2027-01-10")
        self.assertEqual([(x["id"], x["do"]) for x in rows], [("PDR-001", "implemented")])
        dec.set_status(self.root, self.cfg, "PDR-001", "implemented", today="2027-01-11")
        later = dec.review(dec.scan(self.root, self.cfg), self.plan(), today="2027-04-06")
        self.assertEqual([(x["id"], x["do"]) for x in later], [("PDR-001", "validate")])
        self.assertIn("Success Criteria", dec.render_review(later))

    def test_brief_and_review_gate(self):
        b = dec.for_ticket(self.gh, dec.scan(self.root, self.cfg), self.meter, self.cfg)
        self.assertEqual(b["read_from"], [f"#{self.meter}", f"#{self.free}", f"#{self.epic}"])
        self.assertEqual([(x["id"], x["status"]) for x in b["decisions"]], [("BDR-001", "Proposed"), ("PDR-001", "Approved")])
        self.assertEqual(b["warnings"], ["BDR-001 is Proposed"])
        self.gh.prs[7] = {"number": 7, "title": "Free plan", "body": f"Refs #{self.free}", "state": "open", "merged": False,
                          "base": "integration", "head": "x", "files": [
                              {"filename": "docs/decisions/BDR-001-free-tier-for-small-providers.md",
                               "patch": "-- **Status:** Proposed\n+- **Status:** Approved"},
                              {"filename": "docs/decisions/ODR-001-support-hours.md",
                               "patch": "+# ODR-001: Support hours\n+- **Status:** Proposed"},
                              {"filename": "docs/decisions/README.md", "patch": "+| x |"}]}
        res = dec.check_pr(self.gh, dec.scan(self.root, self.cfg), 7, self.cfg, self.root)
        self.assertFalse(res["ok"])
        self.assertIn("changes the Status of BDR-001: only the coordinator records decisions", res["problems"])
        self.assertIn("relies on BDR-001 (Free tier for small providers), which is Proposed, not approved", res["problems"])
        self.assertIn("proposes ODR-001", res["notes"])
        own = dec.check_pr(self.gh, dec.scan(self.root, self.cfg), 7, self.cfg, self.root, coordinator=True)
        self.assertFalse(any("changes the Status" in p for p in own["problems"]))

    def test_only_the_coordinator_records_decisions(self):
        env = os.environ.get("LANE_SESSION")
        os.environ["LANE_SESSION"] = "03"
        try:
            with self.assertRaisesRegex(tr.Fail, "only the coordinator"):
                dec.main(["--repo", self.root, "status", "BDR-001", "approved"])
        finally:
            if env is None:
                os.environ.pop("LANE_SESSION", None)
            else:
                os.environ["LANE_SESSION"] = env


if __name__ == "__main__":
    unittest.main()
