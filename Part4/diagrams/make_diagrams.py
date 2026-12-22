"""Draws the six diagrams of the Part IV report at print size (needs matplotlib).

    python Part4/diagrams/make_diagrams.py
"""
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle

OUT = Path(__file__).resolve().parent
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 6.6})
NAVY, BLUE, GREY = '#1f3552', '#2f6fa8', '#5c6670'
LIGHT, GREEN, AMBER, ROSE, PALE, SAND = '#e8eff7', '#eaf2ea', '#fdf3dc', '#f7e9e9', '#f6f8fb', '#f7f2ea'


def canvas(w, h):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(0, w); ax.set_ylim(0, h); ax.axis('off')
    fig.subplots_adjust(0.005, 0.005, 0.995, 0.995)
    return fig, ax


def save(fig, name):
    fig.savefig(OUT / name, dpi=300)
    plt.close(fig)


def box(ax, x, y, w, h, text, fc=LIGHT, fs=6.3, weight='normal', r=0.05, ec=NAVY, lw=0.8):
    """x, y = centre; sizes in inches."""
    ax.add_patch(FancyBboxPatch((x - w / 2 + r, y - h / 2 + r), w - 2 * r, h - 2 * r, boxstyle=f'round,pad={r},rounding_size={r}', lw=lw, ec=ec, fc=fc))
    ax.text(x, y, text, ha='center', va='center', fontsize=fs, color=NAVY, weight=weight, linespacing=1.25)


def arrow(ax, *pts, ls='-', color=NAVY, lw=0.8, style='-|>', ms=7):
    for a, b in zip(pts[:-2], pts[1:-1]):
        ax.plot([a[0], b[0]], [a[1], b[1]], ls=ls, color=color, lw=lw, solid_capstyle='butt')
    ax.add_patch(FancyArrowPatch(pts[-2], pts[-1], arrowstyle=style, mutation_scale=ms, lw=lw, color=color, ls=ls, shrinkA=0, shrinkB=0))


def label(ax, x, y, text, fs=5.8, color=GREY, **kw):
    ax.text(x, y, text, fontsize=fs, color=color, **{'ha': 'center', 'va': 'center', 'linespacing': 1.2, **kw})


def diamond(ax, x, y, w, h, text, fs=5.8):
    ax.add_patch(Polygon([(x, y + h / 2), (x + w / 2, y), (x, y - h / 2), (x - w / 2, y)], closed=True, fc=AMBER, ec='#b07a1e', lw=0.9))
    ax.text(x, y, text, ha='center', va='center', fontsize=fs, color=NAVY, linespacing=1.15)


def start(ax, x, y):
    ax.add_patch(Circle((x, y), 0.055, fc=NAVY, ec=NAVY))


def end(ax, x, y):
    ax.add_patch(Circle((x, y), 0.065, fc='white', ec=NAVY, lw=0.9)); ax.add_patch(Circle((x, y), 0.035, fc=NAVY, ec=NAVY))


def actor(ax, x, y, text):
    ax.add_patch(Circle((x, y + 0.24), 0.055, fc='white', ec=NAVY, lw=0.9))
    for a, b in (((0, 0.185), (0, 0.04)), ((-0.09, 0.14), (0.09, 0.14)), ((0, 0.04), (-0.07, -0.08)), ((0, 0.04), (0.07, -0.08))):
        ax.plot([x + a[0], x + b[0]], [y + a[1], y + b[1]], color=NAVY, lw=0.9)
    ax.text(x, y - 0.12, text, ha='center', va='top', fontsize=6.4, color=NAVY, linespacing=1.15)


# --------------------------------------------------------------------------- 1 use cases
def use_cases():
    fig, ax = canvas(6.5, 5.5)
    ax.add_patch(Rectangle((1.25, 0.12), 4.0, 5.25, fc='#fbfcfe', ec=NAVY, lw=1))
    ax.text(3.25, 5.22, 'PolicyFlow application', ha='center', va='center', fontsize=8, weight='bold', color=NAVY)
    L, R = 2.10, 4.42
    uc = {1: (L, 4.78, 'UC-01 Submit quote\napplication'), 2: (R, 4.78, 'UC-02 Calculate\npremium'), 3: (L, 4.10, 'UC-03 Add newer\ndocument'),
          4: (R, 4.10, 'UC-04 Score\napplication'), 5: (L, 3.32, 'UC-05 Approve with\nrating class'), 6: (R, 3.32, 'UC-06 View work list,\nscore, county profile'),
          8: (L, 2.64, 'UC-08 Decline\nquote'), 7: (L, 1.96, 'UC-07 Pay first\npremium and issue'), 9: (L, 1.28, 'UC-09 Maintain plans\nand rates'),
          10: (R, 2.20, 'UC-10 Record policy\noutcome'), 11: (R, 1.42, 'UC-11 Retrain and\nactivate model'), 12: (R, 0.62, 'UC-12 Ingest inbox,\napply retention')}
    W, H = 1.56, 0.50
    for k, (x, y, t) in uc.items():
        ax.add_patch(Ellipse((x, y), W, H, fc=GREEN if k in (4, 11, 12) else '#f4f7fb', ec=BLUE, lw=0.9))
        ax.text(x, y, t, ha='center', va='center', fontsize=6.0, color=NAVY, linespacing=1.15)
    actor(ax, 0.55, 4.35, 'Customer'); actor(ax, 0.55, 2.95, 'Underwriter'); actor(ax, 0.55, 1.22, 'Actuary')
    actor(ax, 5.92, 2.10, 'Data steward'); actor(ax, 5.92, 0.95, 'Monitor\n(timer)')
    line = dict(style='-', lw=0.7)
    for a, b in (((0.70, 4.50), (L - W / 2, 4.78)), ((0.70, 4.46), (L - W / 2, 4.10)), ((0.62, 4.02), (L - W / 2 + 0.03, 2.03)),
                 ((0.70, 3.10), (L - W / 2, 3.32)), ((0.70, 3.06), (L - W / 2, 2.64)), ((0.70, 1.33), (L - W / 2, 1.28)),
                 ((5.77, 2.22), (R + W / 2, 2.20)), ((5.77, 1.10), (R + W / 2 - 0.02, 1.36)), ((5.77, 1.04), (R + W / 2 - 0.02, 0.69))):
        arrow(ax, a, b, **line)
    arrow(ax, (0.66, 3.20), (1.42, 3.68), (R - 0.80, 3.68), (R - 0.45, 3.53), **line)      # underwriter - UC-06
    dash = dict(ls='--', lw=0.7, color=GREY, ms=6)
    def inc(a, b, tx, ty, t='<<include>>'):
        arrow(ax, a, b, **dash); label(ax, tx, ty, t, fs=5.2)
    inc((L + W / 2, 4.78), (R - W / 2, 4.78), 3.26, 4.86)
    inc((L + 0.62, 4.62), (R - 0.66, 4.25), 3.42, 4.52)
    inc((L + W / 2, 4.10), (R - W / 2, 4.10), 3.26, 4.02)
    inc((L + W / 2, 3.32), (R - W / 2, 3.32), 3.26, 3.40)
    inc((L + 0.60, 2.81), (R - 0.60, 3.15), 3.44, 2.90)
    inc((R, 1.95), (R, 1.67), R + 0.33, 1.81, '<<trigger>>')
    label(ax, 1.38, 0.52, 'Green: steps of the data-driven module,\nstarted by the application or by the monitor', fs=5.2, ha='left')
    save(fig, 'use_cases.png')


# --------------------------------------------------------------------------- 2 activity diagram with swimlanes
def activity():
    fig, ax = canvas(6.5, 7.6)
    lanes = [('Customer', 0.05, 1.45), ('Application (workflow service)', 1.50, 1.75), ('Data-driven module', 3.25, 1.60), ('Underwriter', 4.85, 1.60)]
    for i, (name, x, w) in enumerate(lanes):
        ax.add_patch(Rectangle((x, 0.05), w, 7.5, fc=PALE if i % 2 else 'white', ec=GREY, lw=0.7))
        ax.add_patch(Rectangle((x, 7.27), w, 0.28, fc='#dfe7f0', ec=GREY, lw=0.7))
        ax.text(x + w / 2, 7.41, name, ha='center', va='center', fontsize=6.6, weight='bold', color=NAVY)
    C, A, D, U = 0.775, 2.375, 4.05, 5.65
    start(ax, C, 7.13)
    box(ax, C, 6.78, 1.25, 0.40, 'Choose plan, riders,\ncoverage; attach PDF', fs=5.8)
    arrow(ax, (C, 7.075), (C, 6.98))
    box(ax, A, 6.78, 1.55, 0.40, 'Validate input; find county\nby ZIP code', fs=5.8)
    arrow(ax, (C + 0.625, 6.78), (A - 0.775, 6.78))
    box(ax, A, 6.12, 1.55, 0.52, 'Create contract (Quoted),\nbenefits, billing account;\nindicative premium', fs=5.8)
    arrow(ax, (A, 6.58), (A, 6.38))
    box(ax, D, 6.12, 1.42, 0.52, 'Extract text, hash,\nstore document', fc=GREEN, fs=5.8)
    arrow(ax, (A + 0.775, 6.12), (D - 0.71, 6.12))
    box(ax, D, 5.36, 1.42, 0.52, 'Score with the active\nmodel; append score,\nupdate application', fc=GREEN, fs=5.8)
    arrow(ax, (D, 5.86), (D, 5.62))
    box(ax, U, 5.36, 1.42, 0.52, 'Work list: priority\nreviews first,\nthen oldest', fs=5.8)
    arrow(ax, (D + 0.71, 5.36), (U - 0.71, 5.36))
    box(ax, U, 4.62, 1.42, 0.46, 'Review documents, score\nand county profile', fs=5.8)
    arrow(ax, (U, 5.10), (U, 4.85))
    diamond(ax, U, 3.88, 1.36, 0.56, 'decision\nwith reason')
    arrow(ax, (U, 4.39), (U, 4.16))
    box(ax, C, 4.62, 1.25, 0.46, 'Send newer document\n(upload or inbox)', fs=5.8)
    arrow(ax, (C, 6.58), (C, 4.85), ls='--')
    label(ax, C + 0.05, 5.62, 'while\nQuoted', ha='left')
    arrow(ax, (C + 0.625, 4.62), (3.20, 4.62), (3.20, 5.98), (D - 0.71, 5.98), ls='--')
    box(ax, A, 3.88, 1.55, 0.52, 'Status Bound: final premium\n(rating class), first invoice', fs=5.8)
    arrow(ax, (U - 0.68, 3.88), (A + 0.775, 3.88)); label(ax, 4.05, 3.97, 'approve')
    box(ax, U, 3.02, 1.42, 0.40, 'Status Terminated,\nreason stored', fc=ROSE, fs=5.8)
    arrow(ax, (U, 3.60), (U, 3.22)); label(ax, U + 0.06, 3.42, 'decline', ha='left')
    end(ax, U, 2.60); arrow(ax, (U, 2.82), (U, 2.67))
    box(ax, C, 3.88, 1.25, 0.40, 'Pay first premium', fs=5.8)
    arrow(ax, (A - 0.775, 3.88), (C + 0.625, 3.88))
    box(ax, A, 3.02, 1.55, 0.46, 'Status InForce, issue date;\ndocuments kept with policy', fs=5.8)
    arrow(ax, (C, 3.68), (C, 3.02), (A - 0.775, 3.02))
    box(ax, A, 2.28, 1.55, 0.46, 'After 12 months: record\nclaim / no claim', fs=5.8)
    arrow(ax, (A, 2.79), (A, 2.51))
    box(ax, D, 2.28, 1.42, 0.46, 'New training label', fc=GREEN, fs=5.8)
    arrow(ax, (A + 0.775, 2.28), (D - 0.71, 2.28))
    diamond(ax, D, 1.58, 1.42, 0.52, 'enough new\ndata?')
    arrow(ax, (D, 2.05), (D, 1.84))
    box(ax, D, 0.90, 1.42, 0.46, 'Train, evaluate, gate;\nactivate new version', fc=GREEN, fs=5.8)
    arrow(ax, (D, 1.32), (D, 1.13)); label(ax, D + 0.06, 1.23, 'yes', ha='left')
    end(ax, A, 1.58); arrow(ax, (D - 0.71, 1.58), (A + 0.065, 1.58)); label(ax, 2.95, 1.66, 'no: wait')
    box(ax, U, 0.90, 1.42, 0.46, 'Open quotes scored again;\nwork list updated', fs=5.8)
    arrow(ax, (D + 0.71, 0.90), (U - 0.71, 0.90))
    end(ax, U, 0.42); arrow(ax, (U, 0.67), (U, 0.49))
    save(fig, 'activity.png')


# --------------------------------------------------------------------------- 3 application design
def components():
    fig, ax = canvas(6.5, 4.75)
    def layer(y, h, name, fc):
        ax.add_patch(Rectangle((0.05, y), 6.4, h, fc=fc, ec=GREY, lw=0.7))
        ax.text(0.15, y + h / 2, name, rotation=90, ha='center', va='center', fontsize=6.0, weight='bold', color=GREY, linespacing=1.15)
    layer(4.02, 0.66, 'CLIENT', 'white'); layer(3.12, 0.78, 'WEB', PALE); layer(1.92, 1.08, 'SERVICES', 'white'); layer(1.06, 0.74, 'ORM', PALE); layer(0.06, 0.88, 'STORAGE', 'white')
    box(ax, 2.35, 4.35, 3.0, 0.40, 'Browser: quote form, work list, contract page, catalog, models')
    box(ax, 5.35, 4.35, 1.6, 0.40, 'Document inbox (files)', fc=SAND)
    box(ax, 2.35, 3.51, 3.9, 0.46, 'web.py (Flask): routes, role check, input limits, HTML escaping, error pages')
    box(ax, 5.35, 3.51, 1.6, 0.46, 'monitor thread\n(every 60 s)', fc=GREEN)
    box(ax, 1.42, 2.46, 2.1, 0.80, 'services.py\nquote, document, scoring,\napprove, decline, pay, catalog\n1 operation = 1 transaction')
    box(ax, 3.42, 2.70, 1.42, 0.36, 'documents.py\ntext, hash, files', fs=5.8)
    box(ax, 3.42, 2.22, 1.42, 0.36, 'model.py\nfeatures, fit, predict', fc=GREEN, fs=5.8)
    box(ax, 5.35, 2.46, 1.75, 0.80, 'pipeline.py\ninbox, change detection,\nretraining, gate, activation,\nretention', fc=GREEN)
    box(ax, 2.15, 1.43, 3.5, 0.46, 'orm.py: 27 mapped classes, relationships with lazy = "raise"')
    box(ax, 5.10, 1.43, 2.1, 0.46, 'db.py: engine, transaction,\nSET LOCAL ROLE, migration')
    box(ax, 1.75, 0.49, 2.7, 0.60, 'PostgreSQL (Supabase): public + ml schema,\npartitions, materialized view, roles', fc=AMBER, fs=5.9)
    box(ax, 4.02, 0.49, 1.6, 0.60, 'SQLite copy of the\nPart II database\n(local demonstration)', fc=AMBER, fs=5.9)
    box(ax, 5.62, 0.49, 1.4, 0.60, 'Document zone of the\nlake (documents.py)', fc=SAND, fs=5.9)
    a = dict(ms=6)
    arrow(ax, (2.35, 4.15), (2.35, 3.74), **a); arrow(ax, (5.35, 3.28), (5.35, 2.86), **a)
    arrow(ax, (1.42, 3.28), (1.42, 2.86), **a)
    arrow(ax, (6.15, 4.35), (6.33, 4.35), (6.33, 2.30), (6.23, 2.30), ls='--', **a)
    arrow(ax, (2.47, 2.62), (2.71, 2.68), **a); arrow(ax, (2.47, 2.32), (2.71, 2.24), **a)
    arrow(ax, (4.475, 2.34), (4.13, 2.24), **a); arrow(ax, (4.475, 2.86), (4.475, 2.94), (2.0, 2.94), (2.0, 2.86), **a)
    arrow(ax, (1.42, 2.06), (1.42, 1.66), **a); arrow(ax, (5.35, 2.06), (5.35, 1.66), **a)
    arrow(ax, (3.90, 1.43), (4.05, 1.43), **a)
    arrow(ax, (4.60, 1.20), (4.60, 0.98), (2.0, 0.98), (2.0, 0.79), **a); arrow(ax, (4.35, 0.98), (4.35, 0.79), **a)
    save(fig, 'components.png')


# --------------------------------------------------------------------------- 4 data model
def data_model():
    fig, ax = canvas(6.5, 5.0)
    def table(x, y, w, name, rows, fc, n=0.125):
        h = 0.20 + n * len(rows) + 0.04
        ax.add_patch(Rectangle((x, y - h), w, h, fc='white', ec=NAVY, lw=0.8))
        ax.add_patch(Rectangle((x, y - 0.20), w, 0.20, fc=fc, ec=NAVY, lw=0.8))
        ax.text(x + w / 2, y - 0.10, name, ha='center', va='center', fontsize=6.1, weight='bold', color=NAVY)
        for i, r in enumerate(rows):
            ax.text(x + 0.05, y - 0.20 - n * (i + 0.6), r, ha='left', va='center', fontsize=5.3, color=NAVY)
        return h
    OLD, NEW, MLC = '#e3e6ea', '#cfe0f2', '#d6ead6'
    table(0.08, 4.90, 1.35, 'Product', ['PK ProductID', 'BaseProductID (rider)', 'BaseAnnualRate'], OLD)
    table(0.08, 3.98, 1.35, 'ProductRate', ['PK RateID', 'FK ProductID', 'BaseAnnualRate', 'EffectiveDate, Reason'], NEW)
    table(2.42, 4.90, 1.55, 'Contract', ['PK ContractID', 'FK ProductID', 'FK BillingAccountID', 'Status, QuoteDate, IssueDate', 'PaymentMode'], OLD)
    table(4.92, 4.90, 1.50, 'ContractBenefit', ['PK BenefitID', 'FK ContractID, ProductID', 'CoverageAmount'], OLD)
    table(4.92, 4.04, 1.50, 'QuoteLine', ['PK, FK BenefitID', 'QuotedRate', 'IndicativePremium'], NEW)
    table(4.92, 3.18, 1.50, 'ContractPremium', ['PK PremiumID', 'FK BenefitID', 'AnnualizedPremium'], OLD)
    table(2.32, 3.50, 1.75, 'QuoteApplication', ['PK, FK ContractID', 'FK CountyFIPS', 'FK CurrentDocumentID', 'InsuredAge, AccountType', 'CurrentScore, CurrentModel,', 'ReviewFlag (denormalized)'], NEW)
    table(0.08, 2.86, 1.45, 'UnderwritingDecision', ['PK, FK ContractID', 'Decision, Reason', 'RatingClass, RatingFactor', 'ScoreID, DecidedBy'], NEW)
    table(0.08, 1.88, 1.45, 'PolicyOutcome', ['PK, FK ContractID', 'ClaimOccurred', 'ObservedOn'], NEW)
    table(0.08, 1.02, 1.45, 'WorkflowEvent', ['PK EventID', 'FK ContractID (nullable)', 'Event, Actor, Detail'], NEW)
    table(2.32, 1.98, 1.75, 'Document', ['PK DocumentID', 'FK ContractID', 'StorageURI, SHA256', 'Sensitivity, RetentionUntil', 'ExtractedMetadata (JSONB)'], OLD)
    table(4.72, 2.18, 1.70, 'ml.underwriting_score', ['PK ScoreID', 'FK ContractID, DocumentID', 'FK ModelVersion', 'RiskScore, ReviewFlag'], MLC)
    table(4.72, 1.16, 1.70, 'ml.underwriting_model', ['PK, FK ModelVersion', 'State, ReviewCutoff', 'Parameters, Metrics (JSONB)'], MLC)
    table(2.32, 0.86, 1.75, 'ml.training_run', ['PK RunID', 'SourceHash, CorpusHash', 'Result, ModelVersion'], MLC)
    ln = dict(style='-', lw=0.8)
    def crow(x, y, d):
        """'many' end at a table edge; d = direction out of the table"""
        dx, dy = d
        for k in (-0.045, 0, 0.045):
            ax.plot([x + dx * 0.09, x + (0 if dx else k)], [y + dy * 0.09, y + (0 if dy else k)], color=NAVY, lw=0.8)
    arrow(ax, (1.43, 4.60), (2.42, 4.60), **ln); crow(2.42, 4.60, (-1, 0))
    arrow(ax, (0.75, 4.28), (0.75, 3.98), **ln); crow(0.75, 3.98, (0, 1))
    arrow(ax, (3.97, 4.60), (4.92, 4.60), **ln); crow(4.92, 4.60, (-1, 0))
    arrow(ax, (5.67, 4.28), (5.67, 4.04), **ln)
    arrow(ax, (6.30, 4.28), (6.46, 4.20), (6.46, 2.90), (6.42, 2.90), **ln)
    arrow(ax, (3.19, 4.03), (3.19, 3.50), **ln)
    arrow(ax, (2.42, 4.20), (1.90, 4.20), (1.90, 0.70), (1.53, 0.70), **ln); crow(1.53, 0.70, (1, 0))
    arrow(ax, (1.90, 2.50), (1.53, 2.50), **ln); arrow(ax, (1.90, 1.60), (1.53, 1.60), **ln)
    arrow(ax, (1.90, 1.76), (2.32, 1.76), **ln); crow(2.32, 1.76, (-1, 0))
    arrow(ax, (3.19, 2.51), (3.19, 1.98), **ln)
    arrow(ax, (4.07, 1.50), (4.72, 1.50), **ln); crow(4.72, 1.50, (-1, 0))
    arrow(ax, (3.97, 4.15), (4.42, 4.15), (4.42, 1.75), (4.72, 1.75), **ln); crow(4.72, 1.75, (-1, 0))
    arrow(ax, (5.57, 1.16), (5.57, 1.44), **ln); crow(5.57, 1.44, (0, -1))
    arrow(ax, (4.07, 0.55), (4.72, 0.70), ls='--', **ln)
    for i, (c, t) in enumerate(((OLD, 'Parts I-II'), (NEW, 'workflow tables of script 08'), (MLC, 'ml schema, script 08'))):
        ax.add_patch(Rectangle((2.32 + [0, 0.75, 2.25][i], 0.05), 0.12, 0.09, fc=c, ec=NAVY, lw=0.6))
        label(ax, 2.48 + [0, 0.75, 2.25][i], 0.095, t, ha='left', fs=5.5)
    save(fig, 'data_model.png')


# --------------------------------------------------------------------------- 5 pipeline
def pipeline():
    fig, ax = canvas(6.5, 4.6)
    X = [0.90, 2.72, 4.65]
    start(ax, X[0], 4.47)
    box(ax, X[0], 4.10, 1.55, 0.42, 'Timer: every 60 s', fs=6.0); arrow(ax, (X[0], 4.415), (X[0], 4.31))
    box(ax, X[1], 4.10, 1.62, 0.42, 'Inbox: validate, store,\nattach, score', fc=GREEN, fs=6.0); arrow(ax, (X[0] + 0.775, 4.10), (X[1] - 0.81, 4.10))
    box(ax, X[2], 4.10, 1.75, 0.42, 'Hash corpus files and\nlabelled contracts', fc=GREEN, fs=6.0); arrow(ax, (X[1] + 0.81, 4.10), (X[2] - 0.875, 4.10))
    diamond(ax, X[2], 3.38, 1.75, 0.60, 'files changed or\n20 new outcomes?'); arrow(ax, (X[2], 3.89), (X[2], 3.68))
    box(ax, X[0], 3.38, 1.55, 0.42, 'UNCHANGED / WAITING', fc='#f1f3f5', fs=6.0)
    arrow(ax, (X[2] - 0.875, 3.38), (X[0] + 0.775, 3.38)); label(ax, 2.72, 3.46, 'no')
    diamond(ax, X[2], 2.60, 1.75, 0.60, 'data valid?'); arrow(ax, (X[2], 3.08), (X[2], 2.90)); label(ax, X[2] + 0.07, 2.99, 'yes', ha='left')
    box(ax, X[0], 2.60, 1.55, 0.42, 'INVALID_INPUT:\nreason stored', fc=ROSE, fs=6.0)
    arrow(ax, (X[2] - 0.875, 2.60), (X[0] + 0.775, 2.60)); label(ax, 2.72, 2.68, 'no')
    box(ax, X[2], 1.87, 1.75, 0.46, 'Fit candidate; evaluate it and\nthe active model on the\nsame 3,600 test rows', fc=GREEN, fs=5.8)
    arrow(ax, (X[2], 2.30), (X[2], 2.10)); label(ax, X[2] + 0.07, 2.20, 'yes', ha='left')
    diamond(ax, X[2], 1.12, 1.75, 0.60, 'quality and\nfairness gate'); arrow(ax, (X[2], 1.64), (X[2], 1.42))
    box(ax, X[0], 1.12, 1.55, 0.42, 'REJECTED: version kept\nfor audit, not used', fc=ROSE, fs=6.0)
    arrow(ax, (X[2] - 0.875, 1.12), (X[0] + 0.775, 1.12)); label(ax, 2.72, 1.20, 'failed')
    box(ax, X[2], 0.36, 1.95, 0.50, 'ACTIVATED: one transaction retires\nthe old version, activates the new one\nand scores all open quotes', fc=GREEN, fs=5.6)
    arrow(ax, (X[2], 0.82), (X[2], 0.61)); label(ax, X[2] + 0.07, 0.72, 'passed', ha='left')
    box(ax, 2.42, 0.36, 1.25, 0.42, 'Apply retention', fc=GREEN, fs=6.0)
    arrow(ax, (X[2] - 0.975, 0.36), (3.045, 0.36))
    end(ax, 1.30, 0.36); arrow(ax, (1.795, 0.36), (1.365, 0.36))
    ax.plot([X[0] - 0.775, 0.06, 0.06], [3.38, 3.38, 0.36], color=NAVY, lw=0.8)
    for y in (2.60, 1.12):
        ax.plot([X[0] - 0.775, 0.06], [y, y], color=NAVY, lw=0.8)
    ax.plot([0.06, 0.06, 2.42], [0.36, 0.06, 0.06], color=NAVY, lw=0.8); arrow(ax, (2.42, 0.06), (2.42, 0.15), ms=6)
    save(fig, 'pipeline.png')


# --------------------------------------------------------------------------- 6 reference architecture
def reference_architecture():
    fig, ax = canvas(6.5, 6.3)
    ax.add_patch(Rectangle((0.05, 0.05), 0.62, 6.2, fc='#dfe7f0', ec=NAVY, lw=0.8))
    ax.text(0.22, 3.15, 'GOVERNANCE', rotation=90, ha='center', va='center', fontsize=8, weight='bold', color=NAVY)
    ax.text(0.47, 3.15, 'data quality  ·  metadata and lineage  ·  security and roles  ·  life cycle  ·  model gate and fairness  ·  human decision  ·  audit',
            rotation=90, ha='center', va='center', fontsize=5.7, color=NAVY)
    def domain(y, h, name, fc):
        ax.add_patch(Rectangle((0.75, y), 5.7, h, fc=fc, ec=GREY, lw=0.8))
        ax.text(0.83, y + h - 0.05, name, ha='left', va='top', fontsize=6.6, weight='bold', color=NAVY)
    def row(y, items, fc, h=0.42, fs=5.7, x0=0.85, x1=6.37):
        w = (x1 - x0) / len(items)
        for i, t in enumerate(items):
            box(ax, x0 + w * (i + 0.5), y, w - 0.08, h, t, fc=fc, fs=fs, r=0.035)
    domain(5.38, 0.87, 'BUSINESS DOMAIN', 'white')
    row(5.68, ['Quote and\napplication', 'Underwriting\ndecision', 'Billing and\npolicy issue', 'Rate and plan\nmaintenance', 'Claims and\noutcomes'], LIGHT)
    domain(4.40, 0.87, 'APPLICATION DOMAIN', PALE)
    row(4.70, ['Web interface\n(roles)', 'Workflow\nservices', 'Scoring\nservice', 'Monitor and\ntraining pipeline', 'ORM and\ntransactions'], LIGHT)
    domain(1.42, 2.87, 'DATA DOMAIN (DIKW)', 'white')
    for y, n, fc, items in ((3.72, 'Wisdom', GREEN, ['Approve or decline\nwith a reason', 'Order of the\nwork list', 'Review of\nproduct rates']),
                            (3.10, 'Knowledge', LIGHT, ['Active model and\nits versions', 'Risk score and\nreview flag', 'County risk profile\n(materialized view)']),
                            (2.48, 'Information', '#f0f0f8', ['Contracts, premiums,\ninvoices (ODS)', 'Extracted text,\nlabels, features', 'Curated indicator\nobservations']),
                            (1.86, 'Data', SAND, ['Applications and\npayments', 'Questionnaires\n(PDF, text)', 'Public health files\n(CDC, CHR, EPA)'])):
        ax.text(1.18, y - 0.03, n, ha='center', va='center', fontsize=6.2, weight='bold', color=GREY)
        row(y - 0.03, items, fc, x0=1.62, h=0.44)
    for x in (2.41, 4.0, 5.58):
        for y in (2.09, 2.71, 3.33):
            arrow(ax, (x, y - 0.03), (x, y + 0.13), color=GREY, ms=6, lw=0.7)
    ax.plot([6.41, 6.41], [3.69, 2.45], color=BLUE, lw=0.9, ls='--')
    ax.plot([6.33, 6.41], [3.69, 3.69], color=BLUE, lw=0.9, ls='--'); arrow(ax, (6.41, 2.45), (6.33, 2.45), color=BLUE, ms=6)
    label(ax, 4.0, 1.51, 'Upward: data is refined into decisions.  Dashed: decisions and outcomes return as new operational data and labels.', fs=5.3)
    domain(0.05, 1.26, 'INFRASTRUCTURE DOMAIN', PALE)
    ax.text(1.18, 0.86, 'Deployed', ha='center', va='center', fontsize=6.0, weight='bold', color=GREY)
    row(0.86, ['PostgreSQL\n(Supabase)', 'Storage buckets,\ndocument zone', 'Python, Flask,\nSQLAlchemy', 'scikit-learn,\nNumPy'], AMBER, x0=1.62, h=0.38, fs=5.6)
    ax.text(1.18, 0.34, 'Target', ha='center', va='center', fontsize=6.0, weight='bold', color=GREY)
    row(0.34, ['Azure Database\nfor PostgreSQL', 'Data Lake Storage,\nPurview', 'App Service,\nKey Vault', 'Azure Machine\nLearning'], '#f1f3f5', x0=1.62, h=0.38, fs=5.6)
    save(fig, 'reference_architecture.png')


if __name__ == '__main__':
    for f in (use_cases, activity, components, data_model, pipeline, reference_architecture):
        f()
    print('6 diagrams written to', OUT)
