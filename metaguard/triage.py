"""Root-cause grouping and ranking of violations.

Step 1 (deterministic): bit-level violations that share rule, domains, destination
register and source register(s) collapse into one *group* (a 32-bit unsynchronized
bus becomes one item to review, not 32).

Step 2 (ML): groups are embedded (TF-IDF over rule / signal-name tokens / domain
pair + numeric features) and clustered with agglomerative clustering into
*families* of similar problems, so an engineer can fix or waive a whole family
with one decision.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .analysis import Analysis, Violation, SEVERITY

SEV_WEIGHT = {"ERROR": 100.0, "WARNING": 10.0, "INFO": 0.0}


def _base(name: str) -> str:
    return re.sub(r"\[\d+\]$", "", name or "")


@dataclass
class Group:
    gid: int
    rule: str
    severity: str
    src_domain: Optional[str]
    dst_domain: Optional[str]
    dst_base: str
    src_bases: List[str]
    members: List[Violation]
    file: Optional[str]
    line: Optional[int]
    waived: bool
    family: int = -1
    score: float = 0.0
    explanation: dict = field(default_factory=dict)

    @property
    def count(self) -> int:
        """Number of affected bits (a MULTIBIT violation already covers a whole bus)."""
        return sum(int(v.extra.get("width", 1)) for v in self.members)

    @property
    def title(self) -> str:
        src = ", ".join(self.src_bases[:3]) + ("..." if len(self.src_bases) > 3 else "")
        if self.dst_base and src:
            return f"{self.rule}: {src} -> {self.dst_base}"
        return f"{self.rule}: {self.dst_base or src or self.members[0].message[:60]}"

    def to_dict(self) -> dict:
        return {
            "id": self.gid, "rule": self.rule, "severity": self.severity, "title": self.title,
            "src_domain": self.src_domain, "dst_domain": self.dst_domain,
            "dst": self.dst_base, "srcs": self.src_bases, "bits": self.count,
            "file": self.file, "line": self.line, "waived": self.waived,
            "family": self.family, "score": round(self.score, 2),
            "message": self.members[0].message,
            "members": [v.to_dict() for v in self.members],
            "explanation": self.explanation,
        }


def group_violations(an: Analysis) -> List[Group]:
    buckets: Dict[tuple, List[Violation]] = defaultdict(list)
    for v in an.violations:
        src_bases = tuple(sorted({_base(s) for s in v.src_names}))
        if v.rule in ("ASYNC_RESET_UNSYNC", "RESET_DOMAIN_MISMATCH"):
            key = (v.rule, v.src_domain, v.dst_domain, src_bases, _base(v.dst_name))
        elif v.rule == "RDC_CROSSING":
            key = (v.rule, v.dst_domain, tuple(v.extra.get("src_resets", [])), _base(v.dst_name))
        else:
            key = (v.rule, v.src_domain, v.dst_domain, _base(v.dst_name), src_bases, v.waived)
        buckets[key].append(v)
    groups = []
    for i, (key, vs) in enumerate(sorted(buckets.items(), key=lambda kv: str(kv[0]))):
        v0 = vs[0]
        g = Group(gid=i, rule=v0.rule, severity=SEVERITY[v0.rule], src_domain=v0.src_domain,
                  dst_domain=v0.dst_domain, dst_base=_base(v0.dst_name),
                  src_bases=sorted({_base(s) for v in vs for s in v.src_names}),
                  members=vs, file=v0.file, line=v0.line, waived=all(v.waived for v in vs))
        g.score = 0.0 if g.waived else SEV_WEIGHT[g.severity] + math.log2(1 + g.count)
        groups.append(g)
    groups.sort(key=lambda g: (-g.score, g.rule, g.dst_base))
    for i, g in enumerate(groups):
        g.gid = i
    return groups


def _tokens(g: Group) -> str:
    words = [g.rule, f"dom_{g.src_domain}_{g.dst_domain}"]
    for n in [g.dst_base] + g.src_bases:
        words += [t for t in re.split(r"[^A-Za-z0-9]+|(?<=[a-z])(?=[A-Z])", n) if t]
        words.append(n.split(".")[0])
    return " ".join(w.lower() for w in words)


def cluster_families(groups: List[Group], threshold: float = 0.6) -> int:
    """Assign `family` to every non-INFO group. Returns the number of families."""
    work = [g for g in groups if g.severity != "INFO" and not g.waived]
    if not work:
        return 0
    if len(work) == 1:
        work[0].family = 0
        return 1
    try:
        import numpy as np
        from sklearn.cluster import AgglomerativeClustering
        from sklearn.feature_extraction.text import TfidfVectorizer
    except ImportError:  # deterministic fallback: family per (rule, domain pair)
        keys = {}
        for g in work:
            g.family = keys.setdefault((g.rule, g.src_domain, g.dst_domain), len(keys))
        return len(keys)
    docs = [_tokens(g) for g in work]
    X = TfidfVectorizer(token_pattern=r"[^ ]+").fit_transform(docs).toarray()
    sev = np.array([[1.0 if g.severity == "ERROR" else 0.0, math.log2(1 + g.count) / 8.0]
                    for g in work])
    X = np.hstack([X, sev])
    model = AgglomerativeClustering(n_clusters=None, distance_threshold=threshold,
                                    linkage="average", metric="cosine")
    labels = model.fit_predict(X)
    # renumber families by best score
    order = {}
    for g, lab in sorted(zip(work, labels), key=lambda t: -t[0].score):
        order.setdefault(lab, len(order))
    for g, lab in zip(work, labels):
        g.family = order[lab]
    return len(order)


def summarize(an: Analysis, groups: List[Group]) -> dict:
    raw = [v for v in an.violations if v.severity != "INFO" and not v.waived]
    open_groups = [g for g in groups if g.severity != "INFO" and not g.waived]
    fams = {g.family for g in open_groups if g.family >= 0}
    return {
        "raw_violations": len(raw),
        "groups": len(open_groups),
        "families": len(fams),
        "reduction": round(len(raw) / len(open_groups), 2) if open_groups else None,
        "errors": sum(1 for g in open_groups if g.severity == "ERROR"),
        "warnings": sum(1 for g in open_groups if g.severity == "WARNING"),
        "waived": sum(1 for g in groups if g.waived),
        "info": sum(1 for g in groups if g.severity == "INFO"),
    }
