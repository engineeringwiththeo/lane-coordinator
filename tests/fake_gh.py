"""An in-memory stand-in for ghapi.GitHub, enough for tracker tests."""
import itertools

_clock = itertools.count(1)


def _ts():
    return f"2026-11-26T10:{next(_clock):05d}Z"  # sortable, strictly increasing


class FakeGitHub:
    def __init__(self):
        self._issues, self._comments, self._labels, self._milestones, self.subs = {}, {}, set(), {}, []
        self.prs = {}
        self.descriptions = {}
        self._tags, self.releases, self.parents, self.ahead_by = {}, [], {}, 0
        self.ms_meta = {}
        self.now = None  # when set, changes stamp issues' updated_at with it
        self._ids = itertools.count(1000)
        self.on_comment = None  # hook(n, comment) to simulate another session acting concurrently

    def seed(self, number, title, labels=(), state="open", body="", milestone=None, updated_at=None):
        self._issues[number] = {"number": number, "id": next(self._ids), "title": title, "body": body,
                                "state": state, "labels": list(labels), "milestone": milestone,
                                "updated_at": updated_at or "2026-11-26T09:00:00Z"}
        self._labels.update(labels)
        return self._issues[number]

    def issue(self, n):
        i = self._issues[n]
        return {**i, "labels": list(i["labels"])}

    def issues(self, state="open", labels=()):
        return [self.issue(n) for n, i in sorted(self._issues.items())
                if (state == "all" or i["state"] == state) and all(l in i["labels"] for l in labels)]

    def create_issue(self, title, body, labels, milestone=None):
        n = max(self._issues, default=0) + 1
        ms = next((t for t, num in self._milestones.items() if num == milestone), None)
        return self.issue(self.seed(n, title, labels, body=body, milestone=ms)["number"])

    def set_state(self, n, state, reason=None):
        self._issues[n]["state"] = state
        self._issues[n]["state_reason"] = reason
        return self.issue(n)

    def _touch(self, n):
        if self.now:
            self._issues[n]["updated_at"] = self.now

    def add_labels(self, n, labels):
        self._touch(n)
        for l in labels:
            if l not in self._issues[n]["labels"]:
                self._issues[n]["labels"].append(l)
            self._labels.add(l)

    def remove_label(self, n, label):
        self._touch(n)
        if label in self._issues[n]["labels"]:
            self._issues[n]["labels"].remove(label)

    def comments(self, n):
        return list(self._comments.get(n, []))

    def comment(self, n, body):
        self._touch(n)
        c = {"id": next(self._ids), "created_at": _ts(), "body": body}
        self._comments.setdefault(n, []).append(c)
        if self.on_comment:
            hook, self.on_comment = self.on_comment, None
            hook(n, c)
        return c

    def add_sub_issue(self, parent, child_id):
        self.subs.append((parent, child_id))

    def pr_body(self, n):
        return self.prs[n]["body"] if isinstance(self.prs[n], dict) else self.prs[n]

    # releases
    def pr(self, n):
        return dict(self.prs[n])

    def pr_files(self, n):
        return list(self.prs[n].get("files", []))

    def open_pr(self, head, base):
        return next((n for n, p in self.prs.items() if isinstance(p, dict) and p["state"] == "open"
                     and p["head"] == head and p["base"] == base), None)

    def create_pr(self, title, body, head, base):
        n = max([*self.prs, *self._issues, 0]) + 1
        self.prs[n] = {"number": n, "title": title, "body": body, "state": "open", "merged": False,
                       "merge_commit_sha": None, "base": base, "head": head}
        return n

    def update_pr(self, n, title, body):
        self.prs[n].update(title=title, body=body)

    def merge_pr(self, n, sha, parents=2):
        self.prs[n].update(state="closed", merged=True, merge_commit_sha=sha)
        self.parents[sha] = parents

    def compare(self, base, head):
        return {"ahead_by": self.ahead_by, "commits": ["feat: x"] * self.ahead_by, "url": None}

    def commit_parents(self, sha):
        return self.parents.get(sha, 2)

    def tags(self):
        return list(self._tags)

    def tag_sha(self, tag):
        return self._tags[tag]

    def create_release(self, tag, sha, title, notes, prerelease, latest):
        self._tags[tag] = sha
        self.releases.append({"tag": tag, "sha": sha, "title": title, "notes": notes, "prerelease": prerelease,
                              "latest": latest})
        return f"https://example.test/releases/{tag}"

    def labels(self):
        return set(self._labels)

    def create_label(self, name, color, description=""):
        self._labels.add(name)
        self.descriptions[name] = description

    def label_descriptions(self):
        return {l: self.descriptions.get(l, "") for l in self._labels}

    def label_description(self, name):
        return self.descriptions.get(name, "") if name in self._labels else None

    def describe_label(self, name, description):
        self.descriptions[name] = description

    def rename_label(self, name, new_name):
        assert new_name not in self._labels, "already_exists"
        self._labels.remove(name)
        self._labels.add(new_name)
        for i in self._issues.values():
            i["labels"] = [new_name if l == name else l for l in i["labels"]]

    def milestones(self):
        return dict(self._milestones)

    def create_milestone(self, title, due_on=None, description=""):
        self._milestones[title] = len(self._milestones) + 1
        self.ms_meta[title] = {"state": "open", "description": description, "due_on": (due_on or "")[:10] or None}
        return self._milestones[title]

    def milestones_full(self):
        return [{"number": n, "title": t, **self.ms_meta.get(t, {"state": "open", "description": "", "due_on": None})}
                for t, n in self._milestones.items()]

    def update_milestone(self, number, **fields):
        t = next(t for t, n in self._milestones.items() if n == number)
        meta = self.ms_meta.setdefault(t, {"state": "open", "description": "", "due_on": None})
        meta.update({k: (v[:10] if k == "due_on" and v else v) for k, v in fields.items()})

    def set_issue_milestone(self, n, number):
        self._issues[n]["milestone"] = next(t for t, num in self._milestones.items() if num == number)
