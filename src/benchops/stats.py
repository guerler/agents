"""The bench's statistics over recorded runs: scores per help variant, pass rates and their intervals over underlying
cases, and the outcomes over all scenarios and over the common supported ones."""

import random

from benchops import grading

BOOTSTRAP = 10_000
BOOTSTRAP_SEED = 0


def underlying(case_id):
    """The case a phrasing rewords, or the case itself."""
    return case_id.split("~")[0]


def clustered(values):
    """`values`, a list of (case id, value), as one list per underlying case: its phrasings and repeats together."""
    found = {}
    for case_id, value in values:
        found.setdefault(underlying(case_id), []).append(value)
    return list(found.values())


def cluster_interval(clusters, seed=BOOTSTRAP_SEED, draws=BOOTSTRAP):
    """A 95% interval for the mean over all values, resampling clusters with replacement, since the phrasings and
    repeats of one underlying case are not independent."""
    chance = random.Random(seed)
    means = []
    for _ in range(draws if clusters else 0):
        drawn = [chance.choice(clusters) for _ in clusters]
        means.append(sum(sum(cluster) for cluster in drawn) / sum(len(cluster) for cluster in drawn))
    means.sort()
    return (means[int(0.025 * draws)], means[int(0.975 * draws) - 1]) if means else (0.0, 0.0)


def rate(values):
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def succeeded(attempt, kind):
    """Whether an attempt passed the common grade with an answer of this kind: a chart, or a justified refusal."""
    return bool(attempt.get("passed_common")) and attempt["answer_kind"] == kind


def unsupported(cases):
    """The underlying cases some configuration cannot serve, which the common supported scope leaves out."""
    return {underlying(case["id"]) for case in cases if case.get("unsupported")}


def scoped(subset):
    """Over some runs: the pass rate over prompts, each phrasing and repeat one run, with its interval over underlying
    cases; coverage, the mean over underlying cases of each one's pass rate, so that every case counts once however
    many phrasings it has; and the final answers' outcomes."""
    cases = {}
    for record in subset:
        cases.setdefault(record["case"], []).append(record["attempts"][-1]["passed"])
    clusters = clustered((case, value) for case, values in cases.items() for value in values)
    low, high = cluster_interval(clusters)
    covered = [rate(cluster) for cluster in clusters]
    covered_low, covered_high = cluster_interval([[value] for value in covered])
    outcomes = [record["attempts"][-1].get("outcome") for record in subset]
    return {
        "runs": len(subset),
        "cases": len(cases),
        "underlying": len(clusters),
        "coverage": rate(covered),
        "coverage_95ci": [round(covered_low, 3), round(covered_high, 3)],
        "pass": rate(record["attempts"][-1]["passed"] for record in subset),
        "pass_95ci": [round(low, 3), round(high, 3)],
        "outcomes": {kind: outcomes.count(kind) for kind in grading.OUTCOMES} if all(outcomes) else None,
    }


def summarize(records, variants, outside=()):
    """Scores per help variant, in the order of `variants`, over the runs the bench's Galaxy fully served and the
    provider answered; the others are counted apart. pass@1 is the first answer's verdict, pass the verdict after Olit's
    correction round; common@1 and common the same under the grade every configuration shares, and charted@1 and
    refused@1 the share of first answers passing it with a chart and with a justified refusal. The interval resamples
    underlying cases, not runs, since a case's repeats and phrasings are not independent. `scopes` gives pass and
    outcomes over all scenarios and over the common supported ones, leaving out the underlying cases in `outside`."""
    rows = []
    for variant in variants:
        mine = [record for record in records if record["variant"] == variant]
        subset = [record for record in mine if not record["environment"] and not record.get("error")]
        environment = sum(bool(record["environment"]) and not record.get("error") for record in mine)
        errors = sum(bool(record.get("error")) for record in mine)
        if subset:
            first = [record["attempts"][0] for record in subset]
            last = [record["attempts"][-1] for record in subset]
            configs = [attempt for attempt in last if attempt["answer_kind"] == "config" and attempt["valid"]]
            refusals = [attempt.get("refusal") for attempt in last if attempt["answer_kind"] == "unable"]
            adjustments = [attempt.get("adjustment") for attempt in configs if attempt.get("adjustment")]
            explanations = [attempt.get("explanation") for attempt in configs if attempt.get("explanation")]
            cases = {}
            for record in subset:
                cases.setdefault(record["case"], []).append(record["attempts"][-1]["passed"])
            passed = sum(attempt["passed"] for attempt in last)
            low, high = cluster_interval(clustered((case, value) for case, values in cases.items() for value in values))
            rows.append(
                {
                    "variant": variant,
                    "attempted": len(subset) + environment + errors,
                    "environment": environment,
                    "errors": errors,
                    "runs": len(subset),
                    "cases": len(cases),
                    "valid@1": sum(attempt["valid"] for attempt in first) / len(first),
                    "valid@2": sum(attempt["valid"] for attempt in last) / len(last),
                    "intent": rate(attempt["intent"] for attempt in last),
                    "pass@1": sum(attempt["passed"] for attempt in first) / len(first),
                    "pass": passed / len(last),
                    "common@1": rate(bool(attempt.get("passed_common")) for attempt in first),
                    "common": rate(bool(attempt.get("passed_common")) for attempt in last),
                    "charted@1": rate(succeeded(attempt, "config") for attempt in first),
                    "refused@1": rate(succeeded(attempt, "unable") for attempt in first),
                    "pass_95ci": [round(low, 3), round(high, 3)],
                    "pass^k": sum(all(values) for values in cases.values()) / len(cases),
                    "scopes": {
                        "all": scoped(subset),
                        "supported": scoped([record for record in subset if underlying(record["case"]) not in outside]),
                    },
                    "unrequested": rate(bool(grading.material(attempt["unrequested"])) for attempt in configs),
                    "refusals": {kind: refusals.count(kind) for kind in grading.REFUSALS},
                    "adjustments": {kind: adjustments.count(kind) for kind in grading.ADJUSTMENTS},
                    "explanations": {kind: explanations.count(kind) for kind in grading.EXPLANATIONS},
                    "corrections": sum(len(record["attempts"]) - 1 for record in subset) / len(subset),
                    "seconds": sum(attempt["seconds"] for record in subset for attempt in record["attempts"])
                    / len(subset),
                    "tokens": sum(
                        attempt["usage"].get("total_tokens", 0) for record in subset for attempt in record["attempts"]
                    )
                    / len(subset),
                }
            )
        elif environment or errors:
            rows.append(
                {
                    "variant": variant,
                    "attempted": environment + errors,
                    "environment": environment,
                    "errors": errors,
                    "runs": 0,
                }
            )
    return rows
