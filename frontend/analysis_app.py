"""
analysis_app.py - the Analysis tab, written in Streamlit.

The main app (backend/server.py) starts this page for you and shows it inside the
Analysis tab. To work on it on its own, with live reload on save:

    streamlit run frontend/analysis_app.py

then open http://127.0.0.1:8501. The numbers come from backend/analysis.py; this file
only lays out controls and charts. It reads the database read-only.

FINANCE_DB and FINANCE_CONFIG (environment variables) point it at another database or
config folder; by default it uses data/database/transaction_db.db and config/.
"""
import json
import os
import sys
from contextlib import closing
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import analysis  # noqa: E402

DB_FILE = Path(os.environ.get("FINANCE_DB", ROOT / "data" / "database" / "transaction_db.db"))
CONFIG_DIR = Path(os.environ.get("FINANCE_CONFIG", ROOT / "config"))
BS_CONFIG = Path(os.environ.get("FINANCE_CONFIG", ROOT / "config" / "balance_sheet.json"))

# Order the groups as on the Dashboard, so each group keeps the same colour everywhere.
GROUP_ORDER = ["Bills", "Entertainment", "Shopping", "Transport", "Food", "Other", "Services"]

# Chart colours (validated categorical palette: slot order matters for colour-blind safety).
PALETTE = {
    "light": {"series": ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"],
              "ink": "#0b0b0b", "muted": "#898781", "grid": "#e1e0d9", "axis": "#c3c2b7", "surface": "#ffffff"},
    "dark": {"series": ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"],
             "ink": "#f0efec", "muted": "#898781", "grid": "#2c2c2a", "axis": "#383835", "surface": "#111318"},
}


# ---------------------------------------------------------------------------
# Page setup
# ---------------------------------------------------------------------------
st.title("Profit & Loss Analysis")

st.set_page_config(page_title="Analysis", layout="wide")
st.markdown("<style>.block-container {padding: 1.2rem 1.5rem 1rem}</style>", unsafe_allow_html=True)

theme = getattr(getattr(st.context, "theme", None), "type", None) or "light"
colours = PALETTE["dark" if theme == "dark" else "light"]

if not DB_FILE.exists():
    st.info(f"No database at {DB_FILE}. Run db_builder.py first.")
    st.stop()

groups = json.loads((CONFIG_DIR / "categories.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Data (cached for a few seconds so edits in the other tabs show up quickly)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=15)
def load_months():
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.data_months(con)


@st.cache_data(ttl=15)
def load_by_group(start, end):
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.monthly_by_group(con, groups, start, end)


@st.cache_data(ttl=15)
def load_trend(category, start, end, window):
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.category_trend(con, groups, category, start, end, window)

@st.cache_data(ttl=15)
def load_balances():
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.monthly_balance(con)

@st.cache_data(ttl=15)
def load_net_savings():
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.net_savings_contributions(con)

@st.cache_data(ttl=15)
def load_assets_liabilitites():
    with closing(analysis.connect(DB_FILE)) as con:
        assets = analysis.asset_balance(con)
        liabilities = analysis.liabilities_balance(con)
        return assets, liabilities

def label(ym):  # "2026-03" -> "Mar 2026"
    return f"{['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][int(ym[5:]) - 1]} {ym[:4]}"


def style(fig, height):
    """Shared chart styling: quiet axes and grid, legend on top, £ on hover."""
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=8, b=8),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", color=colours["ink"], size=13),
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, title=None, traceorder="normal"),
        hovermode="x unified", bargap=0.35, barcornerradius=4,
    )
    fig.update_xaxes(showgrid=False, linecolor=colours["axis"], tickfont_color=colours["muted"])
    fig.update_yaxes(gridcolor=colours["grid"], zeroline=False, tickprefix="£", tickformat=",.0f",
                     tickfont_color=colours["muted"])
    return fig


months = load_months()
if not months:
    st.info("No transactions yet.")
    st.stop()


# ---------------------------------------------------------------------------
# Controls: the period applies to everything on the page
# ---------------------------------------------------------------------------
default_start = months[max(0, len(months) - 12)]
start, end = st.select_slider("Period", options=months, value=(default_start, months[-1]), format_func=label)

by_group = load_by_group(start, end)
spend = by_group[by_group.kind == "expense"]
income = by_group[by_group.kind == "income"].groupby("month", as_index=False)["amount"].sum()
n_months = by_group.month.nunique()

c1, c2, c3, c4 = st.columns(4)
c1.metric("Spending", f"£{spend.amount.sum():,.2f}")
c2.metric("Average spending per month", f"£{spend.amount.sum() / n_months:,.2f}")
c3.metric("Average income per month", f"£{income.amount.sum() / n_months:,.2f}")
c4.metric("Months", n_months)


# ---------------------------------------------------------------------------
# 1. Monthly spending by group, with income as a line
# ---------------------------------------------------------------------------
st.subheader("Monthly spending by group")
order = [g for g in GROUP_ORDER if g in set(spend.group)] + sorted(set(spend.group) - set(GROUP_ORDER))
group_colour = {g: colours["series"][i % 8] for i, g in enumerate(order)}   # each group keeps its colour on the page
fig = go.Figure()
for group in order:
    rows = spend[spend.group == group]
    fig.add_bar(x=[label(m) for m in rows.month], y=rows.amount, name=group,
                marker=dict(color=group_colour[group], line=dict(color=colours["surface"], width=2)),
                hovertemplate="£%{y:,.2f}")
fig.add_scatter(x=[label(m) for m in income.month], y=income.amount, name="Income", mode="lines+markers",
                line=dict(color=colours["ink"], width=2), marker=dict(size=8, color=colours["ink"]),
                hovertemplate="£%{y:,.2f}")
fig.update_layout(barmode="stack")
st.plotly_chart(style(fig, 420), use_container_width=True, config={"displayModeBar": False})

with st.expander("Show the numbers"):
    table = by_group.pivot_table(index="month", columns="group", values="amount", aggfunc="sum")
    table = table[[g for g in order + ["Income"] if g in table.columns]]
    table.index = table.index.map(label)
    st.dataframe(table, use_container_width=True, column_config={c: st.column_config.NumberColumn(format="£%.2f") for c in table.columns})


# ---------------------------------------------------------------------------
# 2. One category over time, with a rolling average
# ---------------------------------------------------------------------------
st.subheader("Category trend")
choices = [(g, c) for g in groups for c in groups[g]]
left, right = st.columns([2, 1])
group_name, category = left.selectbox("Category", choices, format_func=lambda gc: f"{gc[1]}  ·  {gc[0]}",
                                      index=next((i for i, gc in enumerate(choices) if gc[0] == "Food"), 0))
window = right.slider("Rolling average (months)", 1, 12, 3)

trend = load_trend(category, start, end, window)
fig = go.Figure()
fig.add_bar(x=[label(m) for m in trend.month], y=trend.amount, name=category,
            marker=dict(color=group_colour.get(group_name, colours["series"][0])), hovertemplate="£%{y:,.2f}")
fig.add_scatter(x=[label(m) for m in trend.month], y=trend["rolling"], name=f"{window}-month average",
                mode="lines", line=dict(color=colours["ink"], width=2), hovertemplate="£%{y:,.2f}")
st.plotly_chart(style(fig, 340), use_container_width=True, config={"displayModeBar": False})

with st.expander("Show the numbers"):
    st.dataframe(trend.assign(month=trend.month.map(label)), hide_index=True, use_container_width=True)

st.title("Balance Sheet & Investments Analysis")

# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

portfolio_value = load_balances()
assets, liabilities = load_assets_liabilitites()
net_contributions = load_net_savings()
date_selector = st.selectbox("Choose a date", options=list(portfolio_value.index))

c5, c6, c7, c8, c9, c10 = st.columns(6)
c5.metric("Net portfolio value", f"£{portfolio_value.loc[date_selector, "total_value"]:,.2f}")
c6.metric("Assets", f"£{assets['total_value'].get(date_selector, 0):,.2f}")
c7.metric("Liabilitites", f"£{abs(liabilities['total_value'].get(date_selector, 0)):,.2f}")
c8.metric("YTD Growth", f"£00000:,.2f")
c9.metric("Monthly Net contributions", f"£{net_contributions['net_contribution'].get(date_selector, 0):,.2f}")
c10.metric("YTD Net contributions", f"£{net_contributions["net_contribution"].cumsum().get(date_selector, 0):,.2f}")

# ---------------------------------------------------------------------------
# 1. Treemap of total current investment portfolio
# ---------------------------------------------------------------------------
st.subheader("Investment health")

# ---------------------------------------------------------------------------
# 2. Investment and portfolio evolution over time
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 3. Advanced metrics
# ---------------------------------------------------------------------------
st.subheader("Advanced metrics")

# ---------------------------------------------------------------------------
# 4. External data: price evolution of current held assets
# ---------------------------------------------------------------------------
st.subheader("External data")

ticks = analysis.portfolio_instruments(BS_CONFIG)
historical_data = analysis.fetch_historical_data(ticks)

for inst in ticks:
    candlestick_chart = go.Figure(data=[go.Candlestick(x=historical_data[inst].index, open=historical_data[inst]['Open'], high=historical_data[inst]['High'], low=historical_data[inst]['Low'], close=historical_data[inst]['Close'])])
    candlestick_chart.update_layout(title=f"{inst} Candlestick Chart", xaxis_rangeslider_visible=False)
    st.plotly_chart(candlestick_chart, use_container_width=True)