from collections import defaultdict
from statistics import mean


def consensus(votes, weights=None):
    """Each upstream group gets one weight; missing votes do not count."""
    weights = weights or {}
    groups = defaultdict(list)
    for group, vote in votes:
        if vote is not None:
            groups[group].append(vote)
    if len(groups) < 2:
        return "insufficient", None
    fractions = {g: mean(v) for g, v in groups.items()}
    score = sum(v * weights.get(g, 1) for g, v in fractions.items()) / sum(weights.get(g, 1) for g in groups)
    supported = sum(v > .5 for v in fractions.values())
    return ("notify" if supported >= 2 and score >= 2/3 - 1e-12 else "quiet"), score


def update_rule(kind, value, state, now, *, warming_c=8):
    state = dict(state)
    if value is None:
        return state, None
    level = state.get("level", 0)
    if kind in ("cooling", "warming"):
        trigger = warming_c if kind == "warming" else 6
        if value < 4:
            state["level"] = 0
        elif value >= trigger and not level and now - state.get("last", -21600) >= 21600:
            state.update(level=1, last=now)
            return state, "new"
    else:
        new = 2 if value >= 24 else 1 if value >= 17 else 0
        state["clear"] = state.get("clear", 0) + 1 if value < 14 else 0
        if state["clear"] >= 2:
            state["level"] = 0
        if new > level:
            state.update(level=new, last=now)
            return state, "upgrade" if level else "new"
    return state, None


def fit(rows, groups):
    complete = [(votes, y) for votes, y in rows if all(votes.get(g) is not None for g in groups)]
    positives = sum(y for _, y in complete)
    negatives = len(complete) - positives
    if len(complete) < 30 or min(positives, negatives) < 5:
        return {}
    scores = {}
    for g in groups:
        hits = sum(votes[g] > .5 and y for votes, y in complete)
        clears = sum(votes[g] < .5 and not y for votes, y in complete)
        scores[g] = ((hits + 1)/(positives + 2) + (clears + 1)/(negatives + 2))/2
    total = sum(scores.values())
    return {g: .5 + .5 * len(groups) * s/total for g, s in scores.items()}


def validated_weights(rows, groups):
    baseline = [0, 0]
    candidate = [0, 0]
    for i, (votes, y) in enumerate(rows):
        if any(votes.get(g) is None for g in groups):
            continue
        weights = fit(rows[:i], groups)
        if not weights:
            continue
        for errors, w in ((baseline, {}), (candidate, weights)):
            predicted = consensus([(g, votes[g]) for g in groups], w)[0] == "notify"
            if predicted != y:
                errors[int(y)] += 1
    if candidate != baseline and all(c <= b for c, b in zip(candidate, baseline)):
        return fit(rows, groups)
    return {}
