"""Plotly charts in the studio palette (the four agent colours + ink on a transparent, paper-white card). Labels come from stored data and are
rendered by Plotly as text (not HTML); hover text is built from escaped strings."""
from __future__ import annotations

import html
from typing import Optional, Sequence

import plotly.graph_objects as go

from .theme import AGENT, COLOR

PALETTE = [AGENT["visibility"]["base"], AGENT["competitor"]["base"], AGENT["drift"]["base"], AGENT["report"]["base"],
           COLOR["ink"], "#86B4FF", "#FFB45F", COLOR["ink-faint"]]
GRID = "rgba(17,17,17,0.07)"
TXT = COLOR["ink-muted"]
LINE = AGENT["visibility"]["base"]
PAPER = COLOR["paper"]


def _base(height: int) -> dict:
    return dict(height=height, margin=dict(l=8, r=8, t=8, b=8), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                xaxis=dict(automargin=True), yaxis=dict(automargin=True),     # tick labels / titles grow the margin instead of being clipped
                font=dict(family="Inter, system-ui, sans-serif", color=TXT, size=12), hoverlabel=dict(bgcolor=PAPER, font_color=COLOR["ink"], bordercolor="rgba(17,17,17,0.2)"))


def donut(labels: Sequence[str], values: Sequence[float], *, center_text: str = "", height: int = 230, highlight: Optional[int] = None) -> go.Figure:
    colors = [PALETTE[i % len(PALETTE)] for i in range(len(labels))]
    fig = go.Figure(go.Pie(labels=[str(l) for l in labels], values=list(values), hole=0.72, sort=False, direction="clockwise", textinfo="none",
                           marker=dict(colors=colors, line=dict(color=PAPER, width=3)), hovertemplate="%{label}: %{percent}<extra></extra>"))
    fig.update_layout(**_base(height), showlegend=False)
    if center_text:
        fig.add_annotation(text=html.escape(center_text), x=0.5, y=0.5, showarrow=False, font=dict(size=22, color=COLOR["ink"], family="Plus Jakarta Sans, Inter, system-ui, sans-serif"))
    return fig


def area(x: Sequence[str], y: Sequence[float], *, y_title: str = "", height: int = 250, ci_low: Optional[Sequence[Optional[float]]] = None,
         ci_high: Optional[Sequence[Optional[float]]] = None, yrange: Optional[tuple[float, float]] = (0, 100)) -> go.Figure:
    fig = go.Figure()
    if ci_low and ci_high and all(v is not None for v in ci_low) and all(v is not None for v in ci_high):
        fig.add_trace(go.Scatter(x=list(x) + list(x)[::-1], y=list(ci_high) + list(ci_low)[::-1], fill="toself", fillcolor="rgba(44,99,242,0.08)",
                                 line=dict(width=0), hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=list(x), y=list(y), mode="lines+markers", line=dict(color=LINE, width=3, shape="spline" if len(y) > 2 else "linear"),
                             marker=dict(size=8, color=COLOR["ink"], line=dict(color=PAPER, width=2)), fill="tozeroy", fillcolor="rgba(44,99,242,0.10)",
                             hovertemplate="%{x}<br>%{y:.1f}<extra></extra>", showlegend=False))
    fig.update_layout(**_base(height))
    fig.update_xaxes(showgrid=False, zeroline=False, tickfont=dict(size=11), type="category")
    fig.update_yaxes(gridcolor=GRID, zeroline=False, title=dict(text=html.escape(y_title), font=dict(size=11)), range=list(yrange) if yrange else None)
    return fig


def bars(labels: Sequence[str], values: Sequence[float], *, height: int = 240, yrange: Optional[tuple[float, float]] = (0, 100), horizontal: bool = False) -> go.Figure:
    colors = [PALETTE[i % len(PALETTE)] for i in range(len(labels))]
    kw = dict(y=list(labels), x=list(values), orientation="h") if horizontal else dict(x=list(labels), y=list(values))
    fig = go.Figure(go.Bar(marker=dict(color=colors, cornerradius=8), hovertemplate="%{x}: %{y:.1f}<extra></extra>" if not horizontal else "%{y}: %{x:.1f}<extra></extra>", **kw))
    fig.update_layout(**_base(height), showlegend=False, bargap=0.5)
    ax_val, ax_cat = ("xaxis", "yaxis") if horizontal else ("yaxis", "xaxis")
    fig.update_layout(**{ax_val: dict(gridcolor=GRID, zeroline=False, range=list(yrange) if yrange else None), ax_cat: dict(showgrid=False)})
    return fig
