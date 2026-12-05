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
from streamlit_echarts import JsCode, st_echarts

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import analysis  # noqa: E402
from metrics import month_range  # noqa: E402

DB_FILE = Path(os.environ.get("FINANCE_DB", ROOT / "data" / "database" / "transaction_db.db"))
CONFIG_DIR = Path(os.environ.get("FINANCE_CONFIG", ROOT / "config"))
BS_CONFIG = CONFIG_DIR / "balance_sheet.json"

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
def load_month_by_category(month):
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.month_by_category(con, groups, month)

@st.cache_data(ttl=15)
def load_balances():
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.monthly_balance(con)

@st.cache_data(ttl=15)
def load_net_savings():
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.net_savings_contributions(con)

@st.cache_data(ttl=15)
def load_asset_tree(month):
    with closing(analysis.connect(DB_FILE)) as con:
        return analysis.asset_tree(con, analysis.balance_sheet.load_sheet(BS_CONFIG), month)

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


c5, c6 = st.columns(2)

# ---------------------------------------------------------------------------
# 1. Monthly spending by group, with income as a line
# ---------------------------------------------------------------------------
with c5:

    st.subheader("Monthly spending by group")

    spending_bar_selector = st.selectbox("Choose a dataset", options=["Combined Categories", "Individual Categories"])
    order = [g for g in GROUP_ORDER if g in set(spend.group)] + sorted(set(spend.group) - set(GROUP_ORDER))
    group_colour = {g: colours["series"][i % 8] for i, g in enumerate(order)}   # each group keeps its colour on the page

    if spending_bar_selector == "Combined Categories":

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

    else:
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

# ---------------------------------------------------------------------------
# 2. Where one month's spending went: total -> groups -> categories
# ---------------------------------------------------------------------------
with c6:
    st.subheader("Where the spending went")

    period = month_range(start, end)
    flow_month = st.selectbox("Month", options=list(reversed(period)), format_func=label)
    flows = load_month_by_category(flow_month)
    spent = flows[(flows.kind == "expense") & (flows.amount > 0)]     # refunds that net a category negative are left out
    total_spent = spent.amount.sum()

    if spent.empty:
        st.info(f"No categorised spending in {label(flow_month)}.")
    else:
        def rgba(hex_colour, alpha):
            r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
            return f"rgba({r},{g},{b},{alpha})"

        group_totals = spent.groupby("group").amount.sum()
        flow_groups = [g for g in order if g in group_totals.index] + sorted(set(group_totals.index) - set(order))

        nodes, node_colours = [], []
        def node(name, colour):
            nodes.append(name)
            node_colours.append(colour)
            return len(nodes) - 1

        total = node(f"Spending  £{total_spent:,.0f}", colours["muted"])

        link_source, link_target, link_value, link_colour = [], [], [], []
        def link(a, b, value, colour):
            link_source.append(a)
            link_target.append(b)
            link_value.append(value)
            link_colour.append(rgba(colour, 0.35))

        # Left: total spending. Middle: each group. Right: its categories.
        for group in flow_groups:
            colour = group_colour.get(group, colours["series"][0])
            g = node(f"{group}  £{group_totals[group]:,.0f}", colour)
            link(total, g, group_totals[group], colour)
            for _, row in spent[spent.group == group].sort_values("amount", ascending=False).iterrows():
                link(g, node(f"{row.category}  £{row.amount:,.0f}", colour), row.amount, colour)

        fig = go.Figure(go.Sankey(
            arrangement="snap", valueformat=",.2f",
            node=dict(label=nodes, color=node_colours, pad=12, thickness=14, line=dict(width=0),
                      hovertemplate="%{label}<extra></extra>"),
            link=dict(source=link_source, target=link_target, value=link_value, color=link_colour,
                      hovertemplate="%{source.label} → %{target.label}<br>£%{value:,.2f}<extra></extra>"),
        ))
        st.plotly_chart(style(fig, max(420, 22 * len(spent) + 60)), use_container_width=True,
                        config={"displayModeBar": False})
        st.caption(f"{label(flow_month)}: £{total_spent:,.2f} spent.")


# ---------------------------------------------------------------------------
# BALANCE SHEET
# ---------------------------------------------------------------------------

st.title("Balance Sheet & Investments Analysis")

# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

portfolio_value = load_balances()
assets, liabilities = load_assets_liabilitites()
net_contributions = load_net_savings()
date_selector = st.selectbox("Choose a date", options=list(reversed(portfolio_value.index)))

c7, c8, c9, c10, c11, c12 = st.columns(6)
c7.metric("Net portfolio value", f"£{portfolio_value.loc[date_selector, "total_value"]:,.2f}")
c8.metric("Assets", f"£{assets['total_value'].get(date_selector, 0):,.2f}")
c9.metric("Liabilitites", f"£{abs(liabilities['total_value'].get(date_selector, 0)):,.2f}")
c10.metric("Growth to date", f"£{(portfolio_value.loc[date_selector, "total_value"] - portfolio_value.loc[portfolio_value.index[0], "total_value"]):,.2f}")
c11.metric("Monthly Net contributions", f"£{net_contributions['net_contribution'].get(date_selector, 0):,.2f}")
c12.metric("Net contributions to date", f"£{net_contributions["net_contribution"].cumsum().get(date_selector, 0):,.2f}")

# ---------------------------------------------------------------------------
# 1. Treemap of total current investment portfolio
# ---------------------------------------------------------------------------
st.subheader("Investment health")

c13, c14 = st.columns(2)

with c13:
    def mix(hex_a, hex_b, t):
        """The colour t of the way from hex_a to hex_b (t=0 is hex_a)."""
        a, b = (tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in (hex_a, hex_b))
        return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


    def text_on(hex_colour):
        """Ink or white, whichever reads better on the colour."""
        r, g, b = (int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
        return "#0b0b0b" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.6 else "#ffffff"


    def paint(nodes, slot=None, depth=0, counter=None):
        """Colour the tree so the nesting shows:
        - sections (depth 0) are neutral frames with a wide gap between them;
        - each block inside a section takes the next PALETTE series colour, in fixed order;
        - everything nested inside that block is a lighter tint of its colour, one step per level.
        """
        counter = counter if counter is not None else [0]
        for n in nodes:
            if depth == 0:
                colour, gap = colours["axis"], 6
            else:
                if depth == 1:
                    slot, counter[0] = counter[0] % 8, counter[0] + 1
                colour, gap = mix(colours["series"][slot], colours["surface"], (0.22 if theme == "dark" else 0.3) * (depth - 1)), 3
            n["itemStyle"] = {"color": colour, "borderColor": colour, "borderWidth": gap, "gapWidth": gap}
            n["label"] = {"color": text_on(colour)}
            n["upperLabel"] = {"color": colours["ink"] if depth == 0 else text_on(colour)}
            if "children" in n:
                paint(n["children"], slot, depth + 1, counter)
        return nodes


    def treemap(nodes):
        """ECharts treemap options for the asset tree from analysis.asset_tree."""
        total = sum(n["value"] for n in nodes)
        money = "v => '£' + v.toLocaleString('en-GB', {minimumFractionDigits: 2, maximumFractionDigits: 2})"
        return {
            "tooltip": {"formatter": JsCode(
                f"p => {{ const money = {money}; const path = p.treePathInfo.slice(1).map(t => t.name).join(' › ');"
                f" return path + '<br><b>' + money(p.value) + '</b> · ' + (100 * p.value / {total}).toFixed(1) + '% of assets'; }}")},
            "series": [{
                "type": "treemap", "data": paint(nodes), "roam": False, "nodeClick": "zoomToNode",
                "width": "100%", "height": "90%", "top": 0,
                "itemStyle": {"gapWidth": 6, "borderWidth": 0, "borderColor": colours["surface"]},   # the space between sections
                "breadcrumb": {"bottom": 0, "itemStyle": {"color": colours["grid"], "textStyle": {"color": colours["ink"]}}},
                "label": {"show": True, "formatter": JsCode(
                    f"p => {{ const money = {money}; return p.name + '\\n' + money(p.value); }}")},
                "upperLabel": {"show": True, "height": 24, "fontWeight": "bold"},
            }],
        }

    tree = load_asset_tree(date_selector)
    if tree:
        st.caption(f"Assets at {label(date_selector)}. Click a block to zoom in; use the bar below to zoom out.")
        st_echarts(treemap(tree), height="460px", key="asset_treemap")
    else:
        st.info(f"No positive asset balances entered for {label(date_selector)}.")

with c14:
    # Net assets over time, with assets and liabilities behind it; the month shown in the treemap is marked.
    trend_months = list(portfolio_value.index)
    st.caption(f"Net assets, {label(trend_months[0])} to {label(trend_months[-1])}. "
               f"The marker is the month in the treemap.")
    x = [label(m) for m in trend_months]
    fig = go.Figure()
    fig.add_scatter(x=x, y=assets["total_value"].reindex(trend_months).fillna(0), name="Assets", mode="lines",
                    line=dict(color=colours["muted"], width=1.5), hovertemplate="£%{y:,.2f}")
    fig.add_scatter(x=x, y=liabilities["total_value"].reindex(trend_months).fillna(0).abs(), name="Liabilities",
                    mode="lines", line=dict(color=colours["muted"], width=1.5, dash="dot"), hovertemplate="£%{y:,.2f}")
    fig.add_scatter(x=x, y=portfolio_value["total_value"], name="Net assets", mode="lines+markers",
                    line=dict(color=colours["ink"], width=2), marker=dict(size=6, color=colours["ink"]),
                    hovertemplate="£%{y:,.2f}")
    fig.add_scatter(x=[label(date_selector)], y=[portfolio_value.loc[date_selector, "total_value"]], showlegend=False,
                    mode="markers", hoverinfo="skip",
                    marker=dict(size=13, color=colours["series"][0], line=dict(color=colours["surface"], width=2)))
    fig.add_vline(x=trend_months.index(date_selector), line=dict(color=colours["axis"], width=1, dash="dot"))
    fig.update_yaxes(rangemode="tozero")
    st.plotly_chart(style(fig, 460), use_container_width=True, config={"displayModeBar": False})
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

instrument_selector = st.selectbox("Choose an investment", options=list(ticks))

candlestick_chart = go.Figure(data=[go.Candlestick(x=historical_data[instrument_selector].index, open=historical_data[instrument_selector]['Open'], high=historical_data[instrument_selector]['High'], low=historical_data[instrument_selector]['Low'], close=historical_data[instrument_selector]['Close'])])
candlestick_chart.update_layout(title=f"{instrument_selector} Candlestick Chart", xaxis_rangeslider_visible=False)
st.plotly_chart(candlestick_chart, use_container_width=True)