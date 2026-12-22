"""
make_diagrams.py
----------------
Draws the report figures at their final print size (5-6.6 inches wide), so the
labels stay readable when the figures are placed in a Word page without scaling.

    use_case_diagram.png          UML use case diagram of the quote-to-policy workflow
    activity_quote_to_policy.png  UML activity diagram of the same workflow
    reference_architecture.png    end-to-end EDA reference architecture
    physical_storage_map.png      physical layout of the partitioned / clustered objects

Run:  python make_diagrams.py
"""

import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon

plt.rcParams["font.family"] = "DejaVu Sans"
plt.rcParams["font.size"] = 6.6

NAVY = "#1f3552"
BLUE = "#2f6fa8"
LIGHT = "#e8eff7"
GREEN = "#eaf2ea"
AMBER = "#fdf6e6"
ROSE = "#f7ecec"
GREY = "#5c6670"


def box(ax, x, y, w, h, text, fc=LIGHT, ec=NAVY, fs=6.4, weight="normal"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.003,rounding_size=0.012",
                                linewidth=0.9, edgecolor=ec, facecolor=fc))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs,
            color=NAVY, weight=weight, linespacing=1.25)


def arrow(ax, p1, p2, style="-|>", lw=0.8, ls="-", color=NAVY, rad=0.0, ms=7):
    ax.add_patch(FancyArrowPatch(p1, p2, arrowstyle=style, mutation_scale=ms,
                                 linewidth=lw, color=color, linestyle=ls,
                                 connectionstyle=f"arc3,rad={rad}", shrinkA=1.5, shrinkB=1.5))


def actor(ax, x, y, label, fs=6.2):
    """Stick figure drawn in axis fractions with a point-sized head (stays round)."""
    ax.plot([x], [y + 0.062], marker="o", markersize=6.5, markerfacecolor="white",
            markeredgecolor=NAVY, markeredgewidth=0.9)
    ax.plot([x, x], [y + 0.050, y + 0.026], color=NAVY, lw=0.8)
    ax.plot([x - 0.017, x + 0.017], [y + 0.043, y + 0.043], color=NAVY, lw=0.8)
    ax.plot([x, x - 0.014], [y + 0.026, y + 0.004], color=NAVY, lw=0.8)
    ax.plot([x, x + 0.014], [y + 0.026, y + 0.004], color=NAVY, lw=0.8)
    ax.text(x, y - 0.006, label, ha="center", va="top", fontsize=fs, color=NAVY,
            linespacing=1.15)


# --------------------------------------------------------------------------- #
def use_case_diagram(path):
    fig, ax = plt.subplots(figsize=(6.6, 5.4))
    ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")

    ax.add_patch(FancyBboxPatch((0.215, 0.055), 0.575, 0.895,
                                boxstyle="round,pad=0.003,rounding_size=0.008",
                                facecolor="#fbfcfe", edgecolor=NAVY, lw=1.0))
    ax.text(0.50, 0.925, "Quote-to-policy system", ha="center", fontsize=8.2,
            weight="bold", color=NAVY)

    labels = ["UC-01  Submit quote application\n(plan and riders from catalog)",
              "UC-02  Calculate quote\npremium",
              "UC-03  Upload underwriting\ndocuments",
              "UC-04  Agent first\nreview",
              "UC-05  Underwriting\ndecision",
              "UC-06  View county risk\nprofile and score",
              "UC-07  Issue policy\nand billing",
              "UC-08  Decline the quote"]
    Y = [0.855 - i * 0.106 for i in range(len(labels))]
    EW, EH = 0.365, 0.080
    for y, label in zip(Y, labels):
        ax.add_patch(Ellipse((0.50, y), EW, EH, facecolor="#f4f7fb", edgecolor=BLUE, lw=0.9))
        ax.text(0.50, y, label, ha="center", va="center", fontsize=7.0, color=NAVY, linespacing=1.15)
    L, R = 0.5 - EW / 2, 0.5 + EW / 2
    uc = dict(zip(range(1, 9), Y))

    actor(ax, 0.095, 0.78, "Customer")
    actor(ax, 0.095, 0.47, "Sales\nassociate")
    actor(ax, 0.905, 0.47, "Underwriter")
    actor(ax, 0.905, 0.27, "Risk scoring\nservice")
    actor(ax, 0.905, 0.08, "Billing\nsystem")

    line = dict(style="-", lw=0.7)
    arrow(ax, (0.115, 0.800), (L, uc[1]), **line)          # customer
    arrow(ax, (0.115, 0.790), (L, uc[3]), **line)
    arrow(ax, (0.115, 0.500), (L, uc[1]), **line)          # sales associate
    arrow(ax, (0.115, 0.495), (L, uc[3]), **line)
    arrow(ax, (0.115, 0.490), (L, uc[4]), **line)
    arrow(ax, (0.885, 0.500), (R, uc[5]), **line)          # underwriter
    arrow(ax, (0.862, 0.490), (R - 0.02, uc[8] + 0.02), **line)
    arrow(ax, (0.885, 0.300), (R, uc[6]), **line)          # risk scoring service
    arrow(ax, (0.885, 0.110), (R, uc[7]), **line)          # billing system

    dash = dict(ls="--", lw=0.7, color=GREY, ms=6)
    arrow(ax, (0.50, uc[1] - EH / 2), (0.50, uc[2] + EH / 2), **dash)
    ax.text(0.514, (uc[1] + uc[2]) / 2 - 0.006, "<<include>>", fontsize=6.0, color=GREY)
    arrow(ax, (0.50, uc[5] - EH / 2), (0.50, uc[6] + EH / 2), **dash)
    ax.text(0.514, (uc[5] + uc[6]) / 2 - 0.006, "<<include>>", fontsize=6.0, color=GREY)
    # UC-05 includes UC-02: the final premium is recalculated with the rating class
    arrow(ax, (R - 0.01, uc[5] + 0.012), (R - 0.01, uc[2] - 0.012), rad=0.45, **dash)
    ax.text(0.756, (uc[2] + uc[5]) / 2, "<<include>>  final premium", fontsize=5.8, color=GREY,
            ha="center", va="center", rotation=90)
    # UC-08 extends UC-05
    arrow(ax, (L + 0.01, uc[8] + 0.012), (L + 0.01, uc[5] - 0.012), rad=-0.45, **dash)
    ax.text(0.246, (uc[5] + uc[8]) / 2, "<<extend>>", fontsize=5.8, color=GREY, ha="center", va="center",
            rotation=90)

    fig.subplots_adjust(0.01, 0.01, 0.99, 0.99)
    fig.savefig(path, dpi=300)
    plt.close(fig)


# --------------------------------------------------------------------------- #
def activity_diagram(path):
    fig, ax = plt.subplots(figsize=(5.0, 7.0))
    ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")

    W, H = 0.66, 0.068
    steps = [
        "Customer selects plan and riders from the\nproduct catalog (Product); indicative premium",
        "Application submitted: Contract (status Quoted),\nContractBenefit and ContractParty rows",
        ("Questionnaire stored in the lake;\nhash check, OCR text in Document", GREEN),
        "Sales associate first review\n(completeness, service role)",
        ("County profile and risk score read\n(mv_county_risk_profile, model)", GREEN),
        ("Underwriter reviews data + OCR text;\nscore is advisory only", AMBER),
    ]
    ys = [0.905 - i * 0.100 for i in range(len(steps))]
    for y, item in zip(ys, steps):
        text, color = (item, LIGHT) if isinstance(item, str) else item
        box(ax, 0.5 - W / 2, y - H / 2, W, H, text, fc=color, fs=5.9)
    for y0, y1 in zip(ys, ys[1:]):
        arrow(ax, (0.5, y0 - H / 2), (0.5, y1 + H / 2))

    ax.add_patch(Circle((0.5, 0.980), 0.011, facecolor=NAVY, edgecolor=NAVY))
    arrow(ax, (0.5, 0.969), (0.5, ys[0] + H / 2))

    dy = ys[-1] - H / 2 - 0.062
    ax.add_patch(Polygon([[0.5, dy + 0.050], [0.60, dy], [0.5, dy - 0.050], [0.40, dy]],
                         closed=True, facecolor=AMBER, edgecolor="#b07a1e", lw=1.0))
    ax.text(0.5, dy, "Underwriting\ndecision", ha="center", va="center", fontsize=5.9,
            color=NAVY, linespacing=1.2)
    arrow(ax, (0.5, ys[-1] - H / 2), (0.5, dy + 0.050))

    by, bh = 0.068, 0.100
    box(ax, 0.545, by, 0.435, bh,
        "Final premium with rating class\n(ContractPremium); Bound -> InForce:\nBillingAccount, Invoice", fc=GREEN, fs=5.6)
    arrow(ax, (0.60, dy + 0.005), (0.76, by + bh + 0.001), rad=-0.18)
    ax.text(0.80, by + bh + 0.020, "approved", fontsize=5.6, color="#3d7a4f")

    box(ax, 0.02, by, 0.435, bh,
        "Status Terminated (no IssueDate),\nreason recorded, kept 13 months", fc=ROSE, fs=5.6)
    arrow(ax, (0.40, dy + 0.005), (0.24, by + bh + 0.001), rad=0.18)
    ax.text(0.20, by + bh + 0.020, "declined", fontsize=5.6, color="#9c3c3c", ha="right")

    for x in (0.76, 0.24):
        ax.add_patch(Circle((x, 0.036), 0.011, facecolor="white", edgecolor=NAVY, lw=0.9))
        ax.add_patch(Circle((x, 0.036), 0.0055, facecolor=NAVY, edgecolor=NAVY))
        arrow(ax, (x, by), (x, 0.048), ms=6)

    fig.subplots_adjust(0.01, 0.01, 0.99, 0.99)
    fig.savefig(path, dpi=300)
    plt.close(fig)


# --------------------------------------------------------------------------- #
def reference_architecture(path):
    fig, ax = plt.subplots(figsize=(6.0, 3.9))
    ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")

    ax.add_patch(FancyBboxPatch((0.005, 0.175), 0.055, 0.775,
                                boxstyle="round,pad=0.002", facecolor="#eef1f5", edgecolor=GREY, lw=0.8))
    ax.text(0.0325, 0.56, "GOVERNANCE", rotation=90, ha="center", va="center", fontsize=6.2,
            weight="bold", color=GREY)
    ax.text(0.0325, 0.30, "lineage  quality\nsecurity  roles\nfairness  registry", rotation=90,
            ha="center", va="center", fontsize=5.6, color=GREY, linespacing=1.2)

    rows = [
        ("WISDOM", 0.775, GREEN, ["Underwriting\ndecision", "Rate review\n(county tier)",
                                  "Product design\n(county segments)", "Portfolio risk\nmonitoring"]),
        ("KNOWLEDGE", 0.600, LIGHT, ["Risk models\ncounty / underwriting", "mv_county_risk_profile\n(materialized)",
                                     "ml schema: scores,\nloadings, registry", "Dashboards\nand reports"]),
        ("INFORMATION", 0.425, "#f2f2f7", ["PostgreSQL ODS\n31 tables", "Lake cleansed\nParquet",
                                           "Lake curated\nIndicatorObservation", "OCR metadata\nJSONB"]),
        ("DATA", 0.250, "#f7f2ea", ["Policy admin\nContract / Party", "Claims\nClaim / Benefit",
                                    "Public health\nPLACES / CHR / EPA", "Documents\nPDF / PNG"]),
    ]
    for label, y, color, items in rows:
        ax.text(0.080, y + 0.039, label, rotation=90, ha="center", va="center",
                fontsize=5.0, weight="bold", color=NAVY)
        for i, t in enumerate(items):
            x = 0.098 + i * 0.226
            box(ax, x, y - 0.02, 0.212, 0.118, t, fc=color, fs=6.3)

    for y0, y1 in [(0.365, 0.405), (0.540, 0.580), (0.715, 0.755)]:
        for i in range(4):
            arrow(ax, (0.204 + i * 0.226, y0), (0.204 + i * 0.226, y1), lw=0.7, color=GREY, ms=6)

    ax.add_patch(FancyBboxPatch((0.005, 0.085), 0.99, 0.062,
                                boxstyle="round,pad=0.002", facecolor="#f4f7fb", edgecolor=BLUE, lw=0.8))
    ax.text(0.5, 0.129, "DEPLOYED: Supabase PostgreSQL 17 (in-database analytics) + Storage buckets raw · cleansed · curated · documents",
            ha="center", va="center", fontsize=5.8, color=BLUE, weight="bold")
    ax.text(0.5, 0.103, "AZURE TARGET: ADLS Gen2  ·  PostgreSQL Flexible Server  ·  Azure ML  ·  "
                        "Data Factory  ·  Power BI  ·  Purview  ·  Key Vault",
            ha="center", va="center", fontsize=5.8, color=BLUE)
    ax.text(0.5, 0.045, "Arrows read upward: data becomes information, information becomes governed "
                        "knowledge, knowledge becomes decisions.",
            ha="center", fontsize=5.9, color=GREY, style="italic")

    fig.subplots_adjust(0.005, 0.005, 0.995, 0.995)
    fig.savefig(path, dpi=300)
    plt.close(fig)


# --------------------------------------------------------------------------- #
def physical_map(path):
    fig, ax = plt.subplots(figsize=(5.9, 3.5))
    ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")

    ax.text(0.01, 0.945, "claim — RANGE partitioned by claimdate", fontsize=6.8, color=NAVY,
            weight="bold")
    for i, y in enumerate([2024, 2025, 2026, 2027]):
        box(ax, 0.01 + i * 0.125, 0.845, 0.115, 0.070,
            f"y{y}\n{['older','previous','current','next'][i]}",
            fc=["#f2f2f7", LIGHT, AMBER, "#f7f2ea"][i], fs=5.4)
    box(ax, 0.01 + 4 * 0.125, 0.845, 0.115, 0.070, "default", fc="#f2f2f7", fs=5.4)
    ax.text(0.01, 0.815, "PK (claimid, claimdate)  ·  B+-tree (benefitid, claimdate)  ·  fill factor 90",
            fontsize=5.9, color=GREY)

    ax.text(0.01, 0.745, "indicatorobservation — LIST by datayear", fontsize=6.8, color=NAVY,
            weight="bold")
    for i, (y, n) in enumerate([(2022, "3,143"), (2023, "44,647"), (2024, "9,428")]):
        box(ax, 0.01 + i * 0.125, 0.645, 0.115, 0.070, f"y{y}\n{n} rows", fc=LIGHT, fs=5.4)
    box(ax, 0.385, 0.645, 0.135, 0.070, "observation_other", fc="#f2f2f7", fs=5.7)
    ax.text(0.01, 0.615, "CLUSTER on (indicatorid, datayear, countyfips) after each load  ·  index-only access",
            fontsize=5.9, color=GREY)

    ax.text(0.655, 0.945, "Derived and ML objects", fontsize=5.8, color=NAVY, weight="bold")
    box(ax, 0.655, 0.845, 0.335, 0.062, "mv_production_credit\n(recursive, second phase)", fc="#f7f2ea", fs=5.4)
    box(ax, 0.655, 0.765, 0.335, 0.062, "mv_county_risk_profile\n(unique index on countyfips)", fc=GREEN, fs=5.4)
    box(ax, 0.655, 0.645, 0.335, 0.095, "ml.model_registry · ml.model_parameter\nml.county_feature · ml.county_risk_score\nml.pca_loading", fc=LIGHT, fs=5.4)

    ax.text(0.01, 0.500, "Supabase Storage buckets (ADLS Gen2 in the target), outside the database", fontsize=5.8, color=NAVY, weight="bold")
    for i, z in enumerate(["raw", "cleansed", "curated", "documents"]):
        box(ax, 0.01 + i * 0.248, 0.400, 0.235, 0.070, z, fc="#fbfcfe", fs=5.4)
    ax.text(0.01, 0.370, "documents are never copied into PostgreSQL: URI, SHA-256, sensitivity and OCR metadata only",
            fontsize=5.9, color=GREY)

    box(ax, 0.01, 0.175, 0.470, 0.135,
        "Indexes\nB+-tree: keys, foreign keys, multicolumn, covering\npartial: contract WHERE status = 'Quoted'\n"
        "hash: document.sha256", fc=AMBER, fs=5.7)
    box(ax, 0.520, 0.175, 0.470, 0.135,
        "Access and continuity\nroles app_policy · app_claims · analyst_ro\nREST API roles revoked · TLS only\n"
        "rebuild from lake files + scripts", fc=ROSE, fs=5.7)

    ax.text(0.01, 0.075, "Frequently read data: the current claim partition and the materialized views; older years are "
                         "partitions that can be detached and archived to the lake.",
            fontsize=5.0, color=GREY, style="italic")

    fig.subplots_adjust(0.005, 0.005, 0.995, 0.995)
    fig.savefig(path, dpi=300)
    plt.close(fig)


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    use_case_diagram(os.path.join(here, "use_case_diagram.png"))
    activity_diagram(os.path.join(here, "activity_quote_to_policy.png"))
    reference_architecture(os.path.join(here, "reference_architecture.png"))
    physical_map(os.path.join(here, "physical_storage_map.png"))
    print("diagrams written to", here)
