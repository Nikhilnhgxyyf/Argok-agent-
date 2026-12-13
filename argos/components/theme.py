"""Orca-inspired dark theme: near-black navy surfaces, violet/magenta gradients, rounded cards, compact KPI tiles.
Pure CSS; contains no user data."""
from __future__ import annotations

import streamlit as st

PALETTE = {
    "bg": "#07060d", "panel": "#0f0d19", "panel2": "#14111f", "border": "rgba(255,255,255,0.07)", "text": "#f2f0fa", "muted": "#8d89a8",
    "violet": "#7c5cf0", "violet2": "#a78bfa", "magenta": "#c026d3", "pink": "#ec4899", "green": "#34d399", "red": "#f87171", "amber": "#fbbf24",
}

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
:root{--bg:#07060d;--panel:#0f0d19;--panel2:#14111f;--line:rgba(255,255,255,.07);--text:#f2f0fa;--muted:#8d89a8;
--violet:#7c5cf0;--violet2:#a78bfa;--magenta:#c026d3;--pink:#ec4899;--green:#34d399;--red:#f87171;--amber:#fbbf24;}
html,body,.stApp,[class*="css"]{font-family:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif!important;}
.stApp{background:radial-gradient(1200px 600px at 70% -10%,rgba(124,92,240,.10),transparent 60%),var(--bg);color:var(--text);}
header[data-testid="stHeader"]{background:transparent;height:0;}
[data-testid="stToolbar"],[data-testid="stDecoration"],footer,#MainMenu,[data-testid="stStatusWidget"]{display:none!important;}
.block-container{padding:1.6rem 2.2rem 3rem!important;max-width:1500px;}
h1,h2,h3,h4{color:var(--text);letter-spacing:-.01em;font-weight:600;}
p,li,label,span,div{color:inherit;}
a{color:var(--violet2);}
hr{border-color:var(--line);}

/* ---------- sidebar ---------- */
[data-testid="stSidebar"]{background:linear-gradient(180deg,#0c0a15,#09080f);border-right:1px solid var(--line);min-width:272px;max-width:272px;}
[data-testid="stSidebar"] > div:first-child{padding-top:1.1rem;}
[data-testid="stSidebarNav"],[data-testid="stSidebarCollapseButton"]{display:none!important;}
.argos-logo{display:flex;align-items:center;gap:.65rem;padding:.2rem .3rem 1rem;}
.argos-logo .mark{width:34px;height:34px;border-radius:10px;background:linear-gradient(135deg,#8b5cf6,#c026d3);display:flex;align-items:center;justify-content:center;
box-shadow:0 6px 18px rgba(124,92,240,.45);}
.argos-logo .mark svg{color:#fff;}
.argos-logo .name{font-weight:700;font-size:1.15rem;letter-spacing:.06em;}
.argos-logo .sub{font-size:.68rem;color:var(--muted);margin-top:-2px;}
[data-testid="stSidebar"] .stSelectbox label{display:none;}
[data-testid="stSidebar"] [data-baseweb="select"]>div{background:var(--panel2);border:1px solid var(--line);border-radius:12px;min-height:46px;}
.st-key-nav [data-testid="stButton"] button,.st-key-nav button{width:100%;justify-content:flex-start;text-align:left;border:1px solid transparent;
background:transparent;color:#b9b5d1;border-radius:11px;padding:.5rem .8rem;font-weight:500;font-size:.88rem;gap:.7rem;box-shadow:none;}
.st-key-nav button:hover{background:rgba(255,255,255,.04);color:#fff;border-color:var(--line);}
.st-key-nav button[kind="primary"],.st-key-nav button[data-testid="stBaseButton-primary"]{background:linear-gradient(90deg,#6d4de8,#9b6df5 70%,#a97df7);
color:#fff;border:1px solid rgba(255,255,255,.14);box-shadow:0 6px 20px rgba(124,92,240,.35),inset 0 1px 0 rgba(255,255,255,.18);}
.st-key-nav button p{font-size:.88rem;margin:0;text-align:left;}
.st-key-nav button>div,.st-key-nav button [data-testid="stButtonContent"],.st-key-nav button span[data-testid="stMarkdownContainer"]{justify-content:flex-start!important;text-align:left;width:100%;}
.st-key-nav button [data-testid="stIconMaterial"]{margin-right:.2rem;}
.st-key-nav .stElementContainer{margin-bottom:-.35rem;}
.side-card{margin-top:1.2rem;border-radius:16px;padding:1rem 1rem .9rem;border:1px solid rgba(236,72,153,.28);
background:linear-gradient(160deg,rgba(236,72,153,.16),rgba(124,92,240,.10) 55%,rgba(15,13,25,.6));}
.side-card .t{font-size:.82rem;font-weight:600;}.side-card .d{font-size:.74rem;color:#c9c4e3;margin-top:.25rem;line-height:1.35;}
.side-card .row{display:flex;justify-content:space-between;font-size:.74rem;color:#c9c4e3;margin-top:.3rem;}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:.4rem;}
.dot.on{background:var(--green);box-shadow:0 0 8px var(--green);}.dot.off{background:#5b5873;}

/* ---------- headings ---------- */
.page-head{display:flex;align-items:center;gap:1rem;flex-wrap:wrap;margin-bottom:1rem;}
.page-head h1{font-size:1.5rem;margin:0;font-weight:600;}
.page-head .crumb{color:var(--muted);font-size:.82rem;}
.page-head .crumb b{color:var(--text);font-weight:500;}
.page-sub{color:var(--muted);font-size:.85rem;margin:-.4rem 0 1rem;}

/* ---------- cards ---------- */
[class*="st-key-card"]{background:linear-gradient(180deg,rgba(255,255,255,.025),rgba(255,255,255,.01)),var(--panel);border:1px solid var(--line);
border-radius:18px;padding:1.05rem 1.15rem 1rem;box-shadow:0 10px 30px rgba(0,0,0,.28);}
[class*="st-key-kpi"]{border:1px solid var(--line);border-radius:16px;padding:.95rem 1.05rem;min-height:132px;position:relative;overflow:hidden;
background:radial-gradient(130% 120% at 0% 0%,rgba(124,92,240,.20),transparent 60%),radial-gradient(110% 120% at 100% 100%,rgba(192,38,211,.14),transparent 60%),var(--panel);}
[class*="st-key-kpi"].st-key-kpi2{background:radial-gradient(130% 120% at 0% 0%,rgba(124,92,240,.20),transparent 60%),radial-gradient(110% 120% at 100% 100%,rgba(236,72,153,.16),transparent 60%),var(--panel);}
.kpi{display:flex;flex-direction:column;gap:.35rem;}
.kpi .ic{width:30px;height:30px;border-radius:9px;background:rgba(255,255,255,.07);border:1px solid var(--line);display:flex;align-items:center;justify-content:center;color:#d8d3f5;}
.kpi .lbl{font-size:.82rem;color:#d4d0ea;margin-top:.45rem;}
.kpi .val{display:flex;align-items:center;gap:.7rem;}
.kpi .num{font-size:1.75rem;font-weight:600;letter-spacing:-.02em;line-height:1.1;}
.kpi .sub{font-size:.72rem;color:var(--muted);}
.pill{display:inline-flex;align-items:center;gap:.25rem;padding:.14rem .55rem;border-radius:8px;font-size:.72rem;font-weight:600;border:1px solid transparent;white-space:nowrap;}
.pill.up{background:rgba(52,211,153,.16);color:#6ee7b7;border-color:rgba(52,211,153,.3);}
.pill.down{background:rgba(248,113,113,.16);color:#fca5a5;border-color:rgba(248,113,113,.3);}
.pill.flat{background:rgba(255,255,255,.07);color:#c9c4e3;border-color:var(--line);}
.pill.q-measured{background:rgba(52,211,153,.10);color:#6ee7b7;}.pill.q-estimated{background:rgba(251,191,36,.12);color:#fcd34d;}
.pill.q-user_provided{background:rgba(96,165,250,.14);color:#93c5fd;}.pill.q-unavailable{background:rgba(255,255,255,.07);color:#a8a4c4;}
.pill.sev-error{background:rgba(248,113,113,.15);color:#fca5a5;}.pill.sev-warning{background:rgba(251,191,36,.13);color:#fcd34d;}.pill.sev-info{background:rgba(96,165,250,.13);color:#93c5fd;}
.card-title{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:.2rem;}
.card-title .t{font-size:.98rem;font-weight:600;}.card-title .s{font-size:.76rem;color:var(--muted);margin-top:.1rem;}
.card-foot{font-size:.72rem;color:var(--muted);margin-top:.4rem;}
.empty{border:1px dashed rgba(255,255,255,.14);border-radius:14px;padding:1.4rem 1rem;text-align:center;color:var(--muted);font-size:.85rem;}
.empty b{display:block;color:var(--text);font-size:.92rem;margin-bottom:.25rem;}
.legend{display:flex;flex-direction:column;gap:.55rem;font-size:.84rem;}
.legend .r{display:flex;align-items:center;justify-content:space-between;gap:1.2rem;}
.legend .sw{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:.55rem;}
.legend .n{font-weight:600;}

/* ---------- tables ---------- */
.st-key-card_trend,.st-key-card_distribution,.st-key-card_models{min-height:425px;}
.legend{padding-bottom:.4rem;}
table.dt{width:100%;border-collapse:collapse;font-size:.82rem;border:none!important;margin:0;}
table.dt th,table.dt td{border-left:none!important;border-right:none!important;border-top:none!important;background:transparent!important;}
table.dt th{color:var(--muted);font-weight:500;text-align:left;padding:.55rem .5rem;border-bottom:1px solid var(--line)!important;font-size:.74rem;}
table.dt td{padding:.62rem .5rem;border-bottom:1px solid rgba(255,255,255,.045)!important;vertical-align:middle;}
table.dt tr:last-child td{border-bottom:none!important;}
table.dt .sm{display:block;color:var(--muted);font-size:.7rem;}
table.dt .avatar{display:inline-flex;width:28px;height:28px;border-radius:50%;background:rgba(255,255,255,.07);align-items:center;justify-content:center;margin-right:.6rem;font-size:.72rem;font-weight:600;vertical-align:middle;}
table.dt .na{color:#6f6b8a;}

/* ---------- widgets ---------- */
.stButton>button,[data-testid="stDownloadButton"] button,[data-testid="stFormSubmitButton"] button{border-radius:11px;border:1px solid var(--line);background:var(--panel2);color:var(--text);font-weight:500;}
.stButton>button:hover,[data-testid="stDownloadButton"] button:hover{border-color:rgba(167,139,250,.55);color:#fff;}
.stButton>button[kind="primary"],[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"],[data-testid="stBaseButton-primary"]{
background:linear-gradient(90deg,#6d4de8,#9b6df5);border:1px solid rgba(255,255,255,.16);color:#fff;box-shadow:0 6px 20px rgba(124,92,240,.30);}
.st-key-addwidget button,.st-key-addwidget [data-testid="stPopover"] button{background:linear-gradient(90deg,#6d4de8,#a77bf6)!important;border:1px solid rgba(255,255,255,.16)!important;color:#fff!important;border-radius:11px!important;font-weight:600;}
.stTextInput input,.stTextArea textarea,.stNumberInput input{background:var(--panel2)!important;border:1px solid var(--line)!important;border-radius:11px!important;color:var(--text)!important;}
[data-baseweb="select"]>div{background:var(--panel2);border-color:var(--line);border-radius:11px;}
[data-baseweb="popover"] [data-baseweb="menu"],[data-baseweb="popover"]>div{background:#16132a;}
.stTabs [data-baseweb="tab-list"]{gap:.3rem;border-bottom:1px solid var(--line);}
.stTabs [data-baseweb="tab"]{background:transparent;color:var(--muted);border-radius:10px 10px 0 0;padding:.5rem .9rem;}
.stTabs [aria-selected="true"]{color:#fff;}
[data-testid="stExpander"]{border:1px solid var(--line);border-radius:14px;background:rgba(255,255,255,.015);}
[data-testid="stAlert"]{border-radius:12px;border:1px solid var(--line);background:rgba(124,92,240,.08);}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:12px;overflow:hidden;}
[data-testid="stProgress"]>div>div>div{background:linear-gradient(90deg,#7c5cf0,#c026d3);}
.stCaption,[data-testid="stCaptionContainer"]{color:var(--muted);}
[data-testid="stMetric"]{background:var(--panel2);border:1px solid var(--line);border-radius:14px;padding:.7rem .9rem;}
.js-plotly-plot,.plotly{background:transparent!important;}
"""


def inject() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)
