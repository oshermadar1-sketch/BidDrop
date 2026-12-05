"""
SIMULATION (synthetic couriers, not real data): are the two courier-selection weights reasonable?

1. Matching (Backend/services/courier_trust.py, match_score): couriers are ranked by
   MATCH_TRUST_WEIGHT * trust/5 + MATCH_SPEED_WEIGHT * fastest/predicted  (we use 80/20; it was 70/30).
2. Auction (Backend/routes_auction.py): each assignment costs
   km + 0.2 * minutes of driving + price + AUCTION_TRUST_WEIGHT * (5 - trust)  (we use 10 per star; it was 5).

Simulated couriers have a hidden average lateness (as in scripts/simulate_trust_weights.py) and a
trust score computed exactly like the app (Backend/trust_score.py, real rating model) from their
past deliveries. Every request has a few candidate couriers at different distances from the pickup,
with different minimum prices. The app's prediction for a courier = trip time + driving to the pickup;
the real time also includes the courier's hidden lateness and noise.

We pick a courier with each weight and measure what the sender gets:
  minutes   - real time until delivery
  late      - minutes later than the time the app showed (0 if on time)
  km        - driving to the pickup, price - the courier's price (auction only)
and a combined cost. Matching: minutes + LATE_FACTOR * late (a late minute is waiting AND a broken
promise). Auction: price + km + VALUE_OF_MINUTE * (minutes + late), in NIS. Both factors, and how
different couriers really are (LATENESS_SDS), are assumptions, so results are reported for several
values of each.

Run from the project root:  python scripts/simulate_matching_weights.py
Writes docs/matching_weight_simulation.csv, docs/auction_trust_weight_simulation.csv and the charts
docs/matching_weight_simulation.png (English) and docs/matching_weight_simulation_he.png (Hebrew).
"""
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.environ.setdefault("WEATHER_API_ENABLED", "0")

import simulate_trust_weights as stw  # noqa: E402
from simulate_trust_weights import make_couriers, simulate_deliveries, trust_scores  # noqa: E402

import Backend.trust_score as ts  # noqa: E402
from Backend.routes_auction import AUCTION_TRUST_WEIGHT  # noqa: E402
from Backend.services.courier_trust import MATCH_TRUST_WEIGHT  # noqa: E402

OUT_DIR = os.path.join(ROOT, "docs")

SEEDS = range(10)
REQUESTS = 2000                       # per seed
CANDIDATES = 5                        # couriers that fit each request
HISTORY = [5, 20, 60]                 # past deliveries per courier (each courier gets one of these)
PICKUP_KM = (0.5, 10.0)               # courier's distance from the pickup
TRIP_MIN = (10.0, 40.0)               # pickup -> drop-off time, the same for every candidate
PRICE_NIS = (15.0, 35.0)              # courier's minimum price
AVG_KMH = 40.0                        # as in the auction
NOISE_SD = 6.0                        # delivery-to-delivery noise, as in the trust simulation

MATCH_WEIGHTS = [round(w, 1) for w in np.arange(0, 1.01, 0.1)]
LATE_FACTORS = [0.5, 1.0, 2.0]
STAR_WEIGHTS = [0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20]
VALUES_OF_MINUTE = [0.25, 0.5, 1.0]   # NIS per minute of the sender's time (0.5 = 30 NIS an hour)


def simulate_world(rng):
    couriers = make_couriers(rng)
    k = rng.choice(HISTORY, len(couriers))
    trust = np.empty(len(couriers))
    for h in HISTORY:
        idx = np.where(k == h)[0]
        sub = couriers.iloc[idx].reset_index(drop=True)
        trust[idx] = trust_scores(simulate_deliveries(rng, sub, h), ts.CUSTOMER_WEIGHT_MAX)
    n = len(couriers)
    cand = np.array([rng.choice(n, CANDIDATES, replace=False) for _ in range(REQUESTS)])
    km = rng.uniform(*PICKUP_KM, cand.shape)
    trip = rng.uniform(*TRIP_MIN, (REQUESTS, 1))
    predicted = trip + 60 * km / AVG_KMH
    actual = np.maximum(predicted + couriers.lateness.values[cand] + rng.normal(0, NOISE_SD, cand.shape), 1.0)
    return dict(trust=trust[cand], km=km, predicted=predicted, actual=actual,
                price=rng.uniform(*PRICE_NIS, cand.shape))


def outcome(w, pick):
    rows = np.arange(len(pick))
    late = np.maximum(w["actual"] - w["predicted"], 0)[rows, pick]
    return dict(minutes=w["actual"][rows, pick].mean(), late=late.mean(), late_over_10=(late > 10).mean(),
                km=w["km"][rows, pick].mean(), price=w["price"][rows, pick].mean())


def matching_pick(w, trust_weight):
    speed = w["predicted"].min(axis=1, keepdims=True) / w["predicted"]
    return np.argmax(trust_weight * w["trust"] / 5 + (1 - trust_weight) * speed, axis=1)


def auction_pick(w, per_star):
    eta = 60 * w["km"] / AVG_KMH
    return np.argmin(w["km"] + 0.2 * eta + w["price"] + per_star * (5 - w["trust"]), axis=1)


OLD_MATCH_TRUST_WEIGHT, OLD_PER_STAR = 0.7, 5   # the values before this simulation
LATENESS_SDS = [2, 4, 6, 9]          # how different couriers really are (minutes); unknown, so we sweep it


def run(late_sd):
    """Mean outcomes for every weight, for one assumed spread of courier lateness."""
    stw.LATENESS_SD = late_sd
    m_rows, a_rows, spread = [], [], []
    for seed in SEEDS:
        world = simulate_world(np.random.default_rng(seed))
        spread.append(world["trust"].std())
        for tw in MATCH_WEIGHTS:
            m_rows.append({"trust_weight": tw, **outcome(world, matching_pick(world, tw))})
        for s in STAR_WEIGHTS:
            a_rows.append({"per_star": s, **outcome(world, auction_pick(world, s))})
    m = pd.DataFrame(m_rows).groupby("trust_weight").mean()
    for f in LATE_FACTORS:
        m[f"cost_late_x{f:g}"] = m["minutes"] + f * m["late"]
    a = pd.DataFrame(a_rows).groupby("per_star").mean()
    for v in VALUES_OF_MINUTE:
        a[f"cost_nis_min{v:g}"] = a["price"] + a["km"] + v * (a["minutes"] + a["late"])
    return m, a, float(np.mean(spread))


def main():
    pd.set_option("display.width", 220)
    ms, as_ = [], []
    print(f"SIMULATION (synthetic couriers), mean of {len(SEEDS)} runs x {REQUESTS} requests, "
          f"{CANDIDATES} candidates each.")
    for sd in LATENESS_SDS:
        m, a, spread = run(sd)
        ms.append(m.assign(lateness_sd=sd))
        as_.append(a.assign(lateness_sd=sd))
        print(f"\n=== couriers' average lateness spread {sd} min (trust scores spread {spread:.2f} stars) ===")
        print("1. Matching: trust weight (the rest is speed)")
        print(m.round(2).to_string())
        for f in LATE_FACTORS:
            c = m[f"cost_late_x{f:g}"]
            print(f"   late minute x{f:g}: best {c.idxmin()}, ours {MATCH_TRUST_WEIGHT} is "
                  f"{100 * (c[MATCH_TRUST_WEIGHT] / c.min() - 1):.1f}% above the best, "
                  f"{100 * (1 - c[MATCH_TRUST_WEIGHT] / c[0.0]):.1f}% below speed only, "
                  f"{100 * (c[MATCH_TRUST_WEIGHT] / c[OLD_MATCH_TRUST_WEIGHT] - 1):+.2f}% vs old {OLD_MATCH_TRUST_WEIGHT}")
        print("2. Auction: cost of one missing trust star")
        print(a.round(2).to_string())
        for v in VALUES_OF_MINUTE:
            c = a[f"cost_nis_min{v:g}"]
            print(f"   minute = {v:g} NIS: best {c.idxmin()}, ours {AUCTION_TRUST_WEIGHT:g} is "
                  f"{100 * (c[AUCTION_TRUST_WEIGHT] / c.min() - 1):.2f}% above the best, "
                  f"{100 * (c[AUCTION_TRUST_WEIGHT] / c[OLD_PER_STAR] - 1):+.2f}% vs old {OLD_PER_STAR}")
    m_all = pd.concat(ms).reset_index().set_index(["lateness_sd", "trust_weight"])
    a_all = pd.concat(as_).reset_index().set_index(["lateness_sd", "per_star"])
    os.makedirs(OUT_DIR, exist_ok=True)
    m_all.round(3).to_csv(os.path.join(OUT_DIR, "matching_weight_simulation.csv"))
    a_all.round(3).to_csv(os.path.join(OUT_DIR, "auction_trust_weight_simulation.csv"))
    plot_charts(m_all, a_all)


LABELS = {
    "en": {"t1": "Matching: trust weight (rest = speed)", "x1": "trust weight (%)",
           "y1": "sender's cost vs. our 80% (%)",
           "t2": "Auction: cost of one missing trust star", "x2": "NIS per missing star",
           "y2": "total cost vs. our 10 (%)", "line": "couriers' lateness spread {sd} min",
           "ours": "our choice", "file": "matching_weight_simulation.png",
           "title": "Simulation (synthetic couriers): courier-selection weights. Lower is better"},
    "he": {"t1": "בחירת שליח: משקל האמינות (השאר מהירות)", "x1": "משקל האמינות (%)",
           "y1": "עלות לשולח לעומת 80% שלנו (%)",
           "t2": "מכרז: עלות של כוכב אמינות חסר", "x2": "ש\"ח לכל כוכב חסר",
           "y2": "עלות כוללת לעומת 10 שלנו (%)", "line": "פיזור האיחור של שליחים: {sd} דק'",
           "ours": "הבחירה שלנו", "file": "matching_weight_simulation_he.png",
           "title": "סימולציה (שליחים מדומים): המשקלים בבחירת השליח. נמוך יותר עדיף"},
}


def plot_charts(m, a):
    """Cost relative to our choice, one line per assumed lateness spread (single y axis)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("\n(matplotlib not installed: no chart)")
        return
    for L in LABELS.values():
        fig, axes = plt.subplots(1, 2, figsize=(12, 4.4))
        for sd in LATENESS_SDS:
            c = m.loc[sd, "cost_late_x1"]
            axes[0].plot([int(round(w * 100)) for w in c.index], 100 * (c / c[MATCH_TRUST_WEIGHT] - 1),
                         marker="o", label=L["line"].format(sd=sd))
            c = a.loc[sd, "cost_nis_min0.5"]
            axes[1].plot(list(c.index), 100 * (c / c[AUCTION_TRUST_WEIGHT] - 1), marker="o",
                         label=L["line"].format(sd=sd))
        for ax, ours, t, x, y in ((axes[0], int(MATCH_TRUST_WEIGHT * 100), L["t1"], L["x1"], L["y1"]),
                                  (axes[1], AUCTION_TRUST_WEIGHT, L["t2"], L["x2"], L["y2"])):
            ax.axvline(ours, color="gray", linestyle=":", linewidth=1, label=L["ours"])
            ax.axhline(0, color="gray", linewidth=0.6)
            ax.set_title(t)
            ax.set_xlabel(x)
            ax.set_ylabel(y)
            ax.grid(alpha=0.3)
        axes[0].legend(fontsize=8)
        fig.suptitle(L["title"])
        fig.tight_layout()
        fig.savefig(os.path.join(OUT_DIR, L["file"]), dpi=130)
        plt.close(fig)
        print(f"Saved docs/{L['file']}")


if __name__ == "__main__":
    main()
