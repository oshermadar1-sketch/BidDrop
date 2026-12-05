"""
Where model 1 errs: the error analysis and figures of the project report.

Uses the saved model (Backend/delivery_time_model.pkl) on the same 80/20 split as ml_model.py,
with the inputs the application has when the courier filled in the profile (the features the
app never collects are set to its defaults).

Writes:
    docs/error_analysis.json      error sizes, errors by delivery length / traffic / weather /
                                  festival / multiple deliveries / weekday-weekend,
                                  permutation importance
    docs/fig_pred_vs_actual.png   predicted against actual minutes
    docs/fig_error_hist.png       distribution of errors (predicted - actual)
    docs/fig_importance.png       permutation importance

Run from the project root:  python scripts/error_analysis.py
"""
import json
import os
import sys

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.inspection import permutation_importance  # noqa: E402
from sklearn.metrics import mean_absolute_error  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ml_model  # noqa: E402

DOCS = os.path.join(ROOT, "docs")
INK = "#1f2937"          # text and axes
MUTED = "#6b7280"        # secondary text, reference lines
GRID = "#e5e7eb"
MARK = "#2a6fdb"         # the single series colour


def style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(MUTED)
    ax.tick_params(colors=INK, labelsize=9)
    ax.grid(color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def group_errors(err, abs_err, groups, order=None):
    """Share, MAE and mean signed error (predicted - actual) for each group."""
    out = {}
    keys = order if order is not None else sorted(pd.unique(groups))
    for k in keys:
        mask = groups == k
        if mask.sum() == 0:
            continue
        out[str(k)] = {
            "share_pct": round(100 * float(mask.mean()), 1),
            "count": int(mask.sum()),
            "MAE_min": round(float(abs_err[mask].mean()), 2),
            "mean_error_min": round(float(err[mask].mean()), 2),
        }
    return out


def main():
    X, y = ml_model.load_data()
    _, X_test, _, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
    model = joblib.load(ml_model.MODEL_PATH)

    # What the application sends: its fixed values for the inputs it never collects
    X_app = X_test.assign(**ml_model.NOT_COLLECTED_IN_APP)
    pred = model.predict(X_app)
    actual = y_test.to_numpy()
    err = pred - actual
    abs_err = np.abs(err)

    sizes = {f"up_to_{t}_min_pct": round(100 * float((abs_err <= t).mean()), 1) for t in (3, 5, 10)}
    sizes["over_10_min_pct"] = round(100 * float((abs_err > 10).mean()), 1)

    length = pd.cut(actual, [0, 15, 30, 40, np.inf], right=True,
                    labels=["up to 15", "15-30", "30-40", "over 40"])
    report = {
        "rows_test": int(len(actual)),
        "inputs": "application inputs with courier profile",
        "MAE_min": round(float(abs_err.mean()), 2),
        "mean_error_min": round(float(err.mean()), 2),
        "error_sizes": sizes,
        "by_actual_length_min": group_errors(err, abs_err, length.astype(str),
                                             ["up to 15", "15-30", "30-40", "over 40"]),
        "by_traffic": group_errors(err, abs_err, X_test["Road_traffic_density"].to_numpy(),
                                   ["Low", "Medium", "High", "Jam"]),
        "by_weather": group_errors(err, abs_err, X_test["Weather_conditions"].to_numpy()),
        "by_day_type": group_errors(err, abs_err, X_test["Day_Type"].to_numpy(), ["Weekday", "Weekend"]),
        # In the app these two are always "No" and 1, so these rows show what that assumption costs
        "by_festival": group_errors(err, abs_err, X_test["Festival"].to_numpy(), ["No", "Yes"]),
        "by_multiple_deliveries": group_errors(err, abs_err, X_test["multiple_deliveries"].to_numpy(),
                                               [0.0, 1.0, 2.0, 3.0]),
    }

    # Permutation importance: shuffle one input at a time and measure how much the MAE grows
    pi = permutation_importance(model, X_app, y_test, scoring="neg_mean_absolute_error",
                                n_repeats=5, random_state=0)
    importance = sorted(
        ((c, round(float(v), 2)) for c, v in zip(X_app.columns, pi.importances_mean)),
        key=lambda t: -t[1])
    report["permutation_importance_min"] = dict(importance)

    with open(os.path.join(DOCS, "error_analysis.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    # Figure 1: predicted against actual
    fig, ax = plt.subplots(figsize=(5, 4.2), dpi=200)
    ax.scatter(actual, pred, s=6, alpha=0.25, color=MARK, linewidths=0)
    lim = [0, max(actual.max(), pred.max()) + 2]
    ax.plot(lim, lim, "--", color=MUTED, linewidth=1.2, label="Perfect prediction")
    ax.set_xlim(lim)
    ax.set_ylim(lim)
    ax.set_xlabel("Actual minutes", color=INK)
    ax.set_ylabel("Predicted minutes", color=INK)
    ax.set_title(f"Model 1 on {len(actual):,} test deliveries", color=INK, fontsize=10)
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    style(ax)
    fig.tight_layout()
    fig.savefig(os.path.join(DOCS, "fig_pred_vs_actual.png"))
    plt.close(fig)

    # Figure 2: distribution of errors
    fig, ax = plt.subplots(figsize=(5, 4.2), dpi=200)
    ax.hist(err, bins=np.arange(-30, 21, 1), color=MARK, edgecolor="white", linewidth=0.6)
    ax.axvline(0, color=MUTED, linestyle="--", linewidth=1.2)
    ax.set_xlabel("Error (predicted - actual), minutes", color=INK)
    ax.set_ylabel("Test deliveries", color=INK)
    ax.set_title(f"Mean error {err.mean():+.2f} min, MAE {abs_err.mean():.2f} min", color=INK, fontsize=10)
    style(ax)
    fig.tight_layout()
    fig.savefig(os.path.join(DOCS, "fig_error_hist.png"))
    plt.close(fig)

    # Figure 3: permutation importance
    names = {
        "Road_traffic_density": "Traffic", "Weather_conditions": "Weather",
        "Delivery_person_Ratings": "Courier rating", "Road_Distance_km": "Road distance",
        "Delivery_person_Age": "Courier age", "Vehicle_condition": "Vehicle condition",
        "Day_Type": "Weekday / weekend", "Type_of_vehicle": "Vehicle type",
        "multiple_deliveries": "Multiple deliveries*", "Festival": "Festival*",
        "City": "City type*", "Type_of_order": "Order type*",
    }
    labels = [names.get(c, c) for c, _ in importance][::-1]
    values = [v for _, v in importance][::-1]
    fig, ax = plt.subplots(figsize=(6, 4.2), dpi=200)
    ax.barh(labels, values, color=MARK, height=0.6)
    for i, v in enumerate(values):
        ax.text(v + 0.02, i, f"{v:.2f}", va="center", fontsize=8, color=INK)
    ax.set_xlabel("Increase in MAE when the input is shuffled (minutes)", color=INK)
    ax.set_title("What model 1 relies on (* fixed in the app)", color=INK, fontsize=10)
    style(ax)
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    fig.savefig(os.path.join(DOCS, "fig_importance.png"))
    plt.close(fig)

    print(json.dumps({k: report[k] for k in ("MAE_min", "mean_error_min", "error_sizes")}, indent=2))
    print("Errors by actual length:", json.dumps(report["by_actual_length_min"]))
    print("Errors by traffic:", json.dumps(report["by_traffic"]))
    print("Festival:", json.dumps(report["by_festival"]))
    print("Multiple deliveries:", json.dumps(report["by_multiple_deliveries"]))
    print("Weekday/weekend:", json.dumps(report["by_day_type"]))
    print("Permutation importance:", report["permutation_importance_min"])
    print("Wrote docs/error_analysis.json and three figures in docs/")


if __name__ == "__main__":
    main()
