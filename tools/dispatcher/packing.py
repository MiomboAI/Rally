"""Small bounded 0–1 integer programs for a single advisory placement batch."""
from __future__ import annotations

from dataclasses import dataclass
import time


@dataclass(frozen=True)
class Option:
    machine: str
    cost: int
    # Each pair names a capacity constraint and the number of units consumed.
    needs: tuple


def solve(choices, limits, *, penalties=None, node_limit=50000, seconds=0.25):
    """Maximize assigned jobs, then minimize integer cost, with a feasible incumbent.

    Each job can take one option or be deferred. Each resource has a hard upper
    bound. A per-pair penalty on a slot resource is equivalent to charging 0,
    p, 2p, ... on successive binary slots. Only unit demands can use penalties.
    """
    penalties = penalties or {}
    if (len(choices) > 64 or sum(map(len, choices.values())) > 2048
            or any(type(n) is not int or n < 0 for n in limits.values())
            or any(k not in limits or type(v) is not int or v < 0 for k, v in penalties.items())):
        raise ValueError("invalid placement problem")
    for options in choices.values():
        for option in options:
            if (type(option.cost) is not int or len(dict(option.needs)) != len(option.needs)
                    or any(k not in limits or type(n) is not int or n <= 0 or k in penalties and n != 1
                           for k, n in option.needs)):
                raise ValueError("invalid resource demand")

    used = dict.fromkeys(limits, 0)
    picked = {}

    def available(option):
        return all(used[k] + n <= limits[k] for k, n in option.needs)

    def price(option):
        return option.cost + sum(used[k] * penalties[k] for k, _ in option.needs if k in penalties)

    def take(job, option):
        picked[job] = option
        for k, n in option.needs:
            used[k] += n

    # The input order is the ordinary single-order ranking with shared
    # capacities debited after each choice. Keep it even at a zero search budget.
    cost = 0
    for job, options in choices.items():
        option = next((o for o in options if available(o)), None)
        if option:
            cost += price(option)
            take(job, option)
    greedy = dict(picked)
    best, best_cost = greedy, cost
    picked.clear()
    used = dict.fromkeys(limits, 0)
    jobs = sorted((job for job in choices if choices[job]), key=lambda k: len(choices[k]))
    deadline = time.monotonic() + seconds
    nodes, stop = 0, None

    def search(i, cost):
        nonlocal best, best_cost, nodes, stop
        if (-len(picked), cost) < (-len(best), best_cost):
            best, best_cost = dict(picked), cost
        remaining = len(jobs) - i
        if not remaining or len(picked) + remaining < len(best):
            return
        if nodes >= node_limit or time.monotonic() >= deadline:
            stop = "node_limit" if nodes >= node_limit else "time_limit"
            return
        nodes += 1
        # Identical independent jobs need no permutation search. Disjoint
        # options each offer a prefix of slots at nondecreasing prices.
        # Taking the cheapest next slot merges these lists optimally.
        if not i and remaining > 1 and all(choices[j] == choices[jobs[0]] for j in jobs[1:]):
            options = choices[jobs[0]]
            keys = [k for o in options for k, _ in o.needs]
            if len(set(keys)) == len(keys):
                for job in jobs:
                    option = min((o for o in options if available(o)), key=price, default=None)
                    if option is None:
                        break
                    cost += price(option)
                    take(job, option)
                if (-len(picked), cost) < (-len(best), best_cost):
                    best, best_cost = dict(picked), cost
                return
        # Relax all competition between future jobs. Nonnegative marginal
        # penalties can only rise, so this is safe even for negative costs.
        minimum = cost
        possible = len(picked)
        for future in jobs[i:]:
            bound = min((price(o) for o in choices[future] if available(o)), default=None)
            if bound is not None:
                minimum += bound
                possible += 1
        if possible < len(best) or possible == len(best) and minimum >= best_cost:
            return
        job = jobs[i]
        for option in sorted(choices[job], key=price):
            if not available(option):
                continue
            next_cost = cost + price(option)
            take(job, option)
            search(i + 1, next_cost)
            del picked[job]
            for k, n in option.needs:
                used[k] -= n
            if stop:
                return
        if len(picked) + remaining - 1 >= len(best):
            search(i + 1, cost)

    search(0, 0)
    return best, dict(algorithm="binary-branch-and-bound", optimal=not stop, termination=stop or "optimal",
                      nodes=nodes, count=len(best), cost=best_cost, greedy_count=len(greedy), greedy_cost=cost,
                      greedy={job: option.machine for job, option in greedy.items()})
