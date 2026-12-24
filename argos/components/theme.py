"""Cream studio theme: the same palette, radii and shadows as the ARGOS website (src/theme/tokens.ts).

Warm paper canvas, hard ink, hairline borders, soft tactile cards. Colour comes from the four agents (blue / amber / coral /
emerald) and is used sparingly: icon chips, nav icons, a dot beside agent page titles. Never gradients or glow.

All styling lives here. Views and components use the classes below; they do not carry their own colours.
Pure CSS built from the tokens in this file; contains no user data. Transitions only run when the visitor has not asked for
reduced motion.
"""
from __future__ import annotations

import streamlit as st

# ---- tokens (keep in sync with the website's src/theme/tokens.ts) ----------------------------------------------------------
COLOR = {
    "canvas": "#F8F7F4", "canvas-deep": "#EFEDE7", "paper": "#FFFFFF", "sidebar": "#F1EFE9",
    "ink": "#111111", "ink-soft": "#34322F", "ink-muted": "#4B5563", "ink-faint": "#6B7280",
    # text scale that is always forced on (see _HARDEN): readable on every light surface whatever Streamlit's own palette says
    "text": "#141418", "text-2": "#4B5563", "active": "#111827",
    "field-bg": "#FFFFFF", "field-border": "#D1D5DB", "field-text": "#111827", "placeholder": "#6B7280",
    "line": "rgba(17,17,17,0.10)", "line-strong": "rgba(17,17,17,0.20)",
    "ok": "#0B8A5F", "warn": "#B86A00", "bad": "#CF2B47", "focus": "#2457E6",
}

# base = the agent's colour, tint = pale wash for chips, text = darkest readable tone on that tint.
AGENT = {
    "visibility": {"base": "#2C63F2", "tint": "#E6EFFF", "text": "#173A9C"},     # Visibility Agent: soft cobalt
    "competitor": {"base": "#FF8A1F", "tint": "#FFEDD6", "text": "#8F3700"},     # Competitor Crawler: tangerine
    "drift": {"base": "#EF4459", "tint": "#FFE4E7", "text": "#9A1630"},          # Fact Drift Watchdog: coral
    "report": {"base": "#14B788", "tint": "#DDF6EC", "text": "#075C44"},         # Report Compiler: emerald
}

RADIUS = {"sm": "10px", "md": "16px", "lg": "24px", "pill": "999px"}
SHADOW = {
    "soft": "0 1px 2px rgba(17,17,17,0.06), 0 10px 28px -14px rgba(17,17,17,0.22)",
    "lift": "0 2px 4px rgba(17,17,17,0.06), 0 24px 48px -20px rgba(17,17,17,0.30)",
}
FONT_DISPLAY = "'Plus Jakarta Sans','Inter',system-ui,-apple-system,'Segoe UI',sans-serif"
FONT_BODY = "'Inter',system-ui,-apple-system,'Segoe UI',sans-serif"

# Kept so older imports of ``theme.PALETTE`` keep working.
PALETTE = {**{k.replace("-", "_"): v for k, v in COLOR.items()}, **{f"agent_{k}": v["base"] for k, v in AGENT.items()}}


def _root() -> str:
    v = [f"--c-{k}:{val}" for k, val in COLOR.items()]
    for name, t in AGENT.items():
        v += [f"--a-{name}:{t['base']}", f"--a-{name}-tint:{t['tint']}", f"--a-{name}-text:{t['text']}"]
    v += [f"--r-{k}:{val}" for k, val in RADIUS.items()]
    v += [f"--shadow-{k}:{val}" for k, val in SHADOW.items()]
    v += [f"--font-display:{FONT_DISPLAY}", f"--font-body:{FONT_BODY}"]
    # Short aliases used throughout the component CSS (and by any older inline style that still says var(--muted) etc.).
    v += ["--bg:var(--c-canvas)", "--panel:var(--c-paper)", "--panel2:var(--c-paper)", "--line:var(--c-line)", "--text:var(--c-ink)",
          "--muted:var(--c-ink-muted)", "--green:var(--c-ok)", "--red:var(--c-bad)", "--amber:var(--c-warn)"]
    return ":root{" + ";".join(v) + ";}\n"


_FONTS = "@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap');\n"

_BASE = """
html,body,.stApp{font-family:var(--font-body)!important;}
:where(.stApp *:not([data-testid="stIconMaterial"]):not(code):not(pre):not(kbd)){font-family:var(--font-body)!important;}
.stApp :is(h1,h2,h3,h4,.page-head h1,.kpi .num,.argos-logo .name,.card-title .t){font-family:var(--font-display)!important;}
.stApp :is(button,[data-baseweb="tab"],.st-key-nav a) p{font-family:var(--font-display)!important;letter-spacing:-.01em;}
.stApp{background:var(--c-canvas);color:var(--c-ink);-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;}
header[data-testid="stHeader"]{background:transparent;height:0;}
[data-testid="stDecoration"],footer,#MainMenu,[data-testid="stStatusWidget"]{display:none!important;}
.block-container{padding:1.6rem 2.2rem 3rem!important;max-width:1500px;}
@media (max-width: 768px){.block-container{padding:4rem 1rem 2.5rem!important;}}
h1,h2,h3,h4{color:var(--c-ink);font-weight:800;letter-spacing:-.035em;line-height:1.08;}
p,li,label,span,div{color:inherit;}
a{color:var(--c-focus);}
hr{border-color:var(--c-line);}
.stApp :focus-visible{outline:3px solid var(--c-focus);outline-offset:3px;border-radius:6px;}

/* ---------- sidebar ---------- */
[data-testid="stSidebar"]{background:var(--c-sidebar);border-right:1px solid var(--c-line);min-width:272px;max-width:272px;}
[data-testid="stSidebar"] > div:first-child{padding-top:1.1rem;}
[data-testid="stSidebarNav"]{display:none!important;}
.argos-logo{display:flex;align-items:center;gap:.7rem;padding:.2rem .3rem 1rem;}
.argos-logo .mark{display:grid;grid-template-columns:1fr 1fr;gap:3px;width:26px;height:26px;flex:none;}
.argos-logo .mark i{display:block;border-radius:50%;box-shadow:inset -1px -1px 2px rgba(0,0,0,.25),inset 1px 1px 1px rgba(255,255,255,.6);}
.argos-logo .mark i:nth-child(1){background:var(--a-visibility);}
.argos-logo .mark i:nth-child(2){background:var(--a-competitor);}
.argos-logo .mark i:nth-child(3){background:var(--a-drift);}
.argos-logo .mark i:nth-child(4){background:var(--a-report);}
.argos-logo .name{font-weight:800;font-size:1.2rem;letter-spacing:-.04em;line-height:1;}
.argos-logo .sub{font-size:.7rem;color:var(--c-ink-muted);margin-top:.2rem;}
[data-testid="stSidebar"] .stSelectbox label{display:none;}
[data-testid="stSidebar"] [data-baseweb="select"]>div{min-height:46px;}
.st-key-nav a[data-testid="stPageLink-NavLink"]{width:100%;display:flex;align-items:center;gap:.55rem;border:1px solid transparent;background:transparent;
color:var(--c-ink-soft);border-radius:var(--r-pill);padding:.5rem .75rem;min-height:2.75rem;font-weight:600;text-decoration:none;box-shadow:none;}
.st-key-nav a[data-testid="stPageLink-NavLink"] p{font-size:.86rem;margin:0;line-height:1.25;overflow-wrap:anywhere;}
.st-key-nav a[data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"]{color:var(--c-ink-faint);}
.st-key-nav a[data-testid="stPageLink-NavLink"]:hover{background:rgba(17,17,17,.05);color:var(--c-ink);}
.st-key-nav a[data-testid="stPageLink-NavLink"][aria-current="page"]{background:var(--c-paper);color:var(--c-ink);box-shadow:0 0 0 1px var(--c-line),0 2px 6px rgba(17,17,17,.08);}
/* agent accents on the four pages that belong to an agent */
.st-key-nav a[href$="ai-visibility"] [data-testid="stIconMaterial"]{color:var(--a-visibility);}
.st-key-nav a[href$="competitor-intelligence"] [data-testid="stIconMaterial"]{color:var(--a-competitor);}
.st-key-nav a[href$="brand-inventory"] [data-testid="stIconMaterial"]{color:var(--a-drift);}
.st-key-nav a[href$="reports"] [data-testid="stIconMaterial"]{color:var(--a-report);}
.st-key-nav .stElementContainer{margin-bottom:-.35rem;}
.side-card{margin-top:1.2rem;border-radius:var(--r-md);padding:1rem 1rem .9rem;border:1px solid var(--c-line);background:var(--c-paper);box-shadow:var(--shadow-soft);}
.side-card .t{font-size:.82rem;font-weight:700;}
.side-card .d{font-size:.74rem;color:var(--c-ink-muted);margin-top:.25rem;line-height:1.4;}
.side-card .row{display:flex;justify-content:space-between;align-items:baseline;gap:.8rem;font-size:.76rem;color:var(--c-ink-soft);margin-top:.35rem;}
.side-card .row>span{min-width:0;overflow-wrap:anywhere;}
.side-card .row>span:last-child{text-align:right;color:var(--c-ink-muted);}
[data-testid="stSidebar"] .side-card .row>span:last-child{white-space:nowrap;flex:none;}
.block-container .side-card{margin:0 0 1rem;}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:.4rem;}
.dot.on{background:var(--c-ok);}.dot.off{background:var(--c-ink-faint);}

/* ---------- sidebar toggle: plain round buttons (native Streamlit controls, just made easy to see and tap) ---------- */
[data-testid="stSidebarCollapseButton"] button,[data-testid="stExpandSidebarButton"]{width:44px!important;height:44px!important;min-width:44px;border-radius:50%!important;
background:var(--c-paper)!important;border:1px solid var(--c-line)!important;color:var(--c-ink)!important;display:flex;align-items:center;justify-content:center;cursor:pointer;}
[data-testid="stSidebarCollapseButton"] button:hover,[data-testid="stExpandSidebarButton"]:hover{border-color:var(--c-line-strong)!important;}
[data-testid="stSidebarCollapseButton"] button *,[data-testid="stExpandSidebarButton"] *{color:var(--c-ink)!important;font-size:1.4rem;}
[data-testid="stExpandSidebarButton"]{position:fixed!important;top:10px;left:10px;z-index:1000003;box-shadow:var(--shadow-soft);}

/* ---------- headings ---------- */
.page-head{display:flex;align-items:center;gap:.8rem;flex-wrap:wrap;margin-bottom:1rem;}
.page-head h1{font-size:1.75rem;margin:0;font-weight:800;letter-spacing:-.038em;}
.page-head .crumb{color:var(--c-ink-muted);font-size:.82rem;}
.page-head .crumb b{color:var(--c-ink);font-weight:600;}
.page-head .agent-dot{width:12px;height:12px;border-radius:50%;flex:none;box-shadow:inset -1px -1px 2px rgba(0,0,0,.25),inset 1px 1px 1px rgba(255,255,255,.6);}
.agent-dot[data-agent="visibility"]{background:var(--a-visibility);}.agent-dot[data-agent="competitor"]{background:var(--a-competitor);}
.agent-dot[data-agent="drift"]{background:var(--a-drift);}.agent-dot[data-agent="report"]{background:var(--a-report);}
.page-sub{color:var(--c-ink-muted);font-size:.88rem;margin:-.4rem 0 1rem;}

/* ---------- cards ---------- */
[data-testid="stMarkdownContainer"]:has(> :is(.kpi,.card-title,.dt-wrap,.empty,.legend,.page-head,.page-sub,.side-card,.plan-chip,.argos-logo,.card-foot,.hero,.guide)){margin-bottom:0;}
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-kpi"]),[data-testid="stLayoutWrapper"]:has(> [class*="st-key-card"]){flex:1 1 auto;}
[class*="st-key-card"]{background:var(--c-paper);border:1px solid var(--c-line);border-radius:var(--r-lg);padding:1.1rem 1.25rem 1.05rem;box-shadow:var(--shadow-soft);min-width:0;}
[class*="st-key-kpi"]{background:var(--c-paper);border:1px solid var(--c-line);border-radius:var(--r-md);padding:.95rem 1.05rem;min-height:132px;box-shadow:var(--shadow-soft);min-width:0;}
.kpi{display:flex;flex-direction:column;gap:.35rem;--acc:var(--c-ink-soft);--acc-tint:rgba(17,17,17,.06);}
.kpi[data-accent="visibility"]{--acc:var(--a-visibility-text);--acc-tint:var(--a-visibility-tint);}
.kpi[data-accent="competitor"]{--acc:var(--a-competitor-text);--acc-tint:var(--a-competitor-tint);}
.kpi[data-accent="drift"]{--acc:var(--a-drift-text);--acc-tint:var(--a-drift-tint);}
.kpi[data-accent="report"]{--acc:var(--a-report-text);--acc-tint:var(--a-report-tint);}
.kpi .ic{width:30px;height:30px;border-radius:50%;background:var(--acc-tint);color:var(--acc);display:flex;align-items:center;justify-content:center;}
.kpi .lbl{font-size:.82rem;color:var(--c-ink-muted);font-weight:500;margin-top:.45rem;}
.kpi .val{display:flex;align-items:center;gap:.7rem;flex-wrap:wrap;}
.kpi .num{font-size:1.8rem;font-weight:800;letter-spacing:-.04em;line-height:1.1;}
.kpi .sub{font-size:.72rem;color:var(--c-ink-muted);}
.pill{display:inline-flex;align-items:center;gap:.25rem;padding:.14rem .6rem;border-radius:var(--r-pill);font-size:.72rem;font-weight:600;line-height:1.3;border:1px solid transparent;white-space:nowrap;
background:rgba(17,17,17,.06);color:var(--c-ink-soft);}
.pill.up,.pill.q-measured{background:#DDF3E9;color:#0B6E4B;}
.pill.down,.pill.sev-error{background:#FFDDE2;color:#9A1630;}
.pill.flat,.pill.q-unavailable{background:rgba(17,17,17,.06);color:var(--c-ink-muted);}
.pill.q-estimated,.pill.sev-warning{background:#FFEBC8;color:#8A4E00;}
.pill.q-user_provided,.pill.sev-info{background:var(--a-visibility-tint);color:var(--a-visibility-text);}
.card-title{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:.35rem;}
.card-title .t{font-size:1.02rem;font-weight:800;letter-spacing:-.025em;}
.card-title .s{font-size:.78rem;color:var(--c-ink-muted);margin-top:.15rem;}
.card-title .more{color:var(--c-ink-faint);}
.card-foot{font-size:.72rem;color:var(--c-ink-muted);margin-top:.4rem;}
.empty{border:1px dashed var(--c-line-strong);border-radius:var(--r-md);padding:1.4rem 1rem;text-align:center;color:var(--c-ink-muted);font-size:.86rem;background:rgba(255,255,255,.55);}
.empty b{display:block;color:var(--c-ink);font-size:.94rem;margin-bottom:.25rem;}
.legend{display:flex;flex-direction:column;gap:.55rem;font-size:.84rem;padding-bottom:.4rem;}
.legend .r{display:flex;align-items:center;justify-content:space-between;gap:1.2rem;}
.legend .sw{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:.55rem;}
.legend .n{font-weight:700;}
.muted{color:var(--c-ink-muted);}
.quote{border-left:3px solid var(--a-visibility);margin:.4rem 0;padding:.2rem .8rem;color:var(--c-ink-soft);}

/* ---------- tables (wrapped so a wide table scrolls inside its card instead of clipping) ---------- */
.st-key-card_trend,.st-key-card_distribution,.st-key-card_models{min-height:425px;}
.dt-wrap{overflow-x:auto;max-width:100%;}
table.dt{width:100%;border-collapse:collapse;font-size:.84rem;border:none!important;margin:0;}
table.dt th,table.dt td{border-left:none!important;border-right:none!important;border-top:none!important;background:transparent!important;}
table.dt th{color:var(--c-ink-muted);font-weight:600;text-align:left;padding:.55rem .5rem;border-bottom:1px solid var(--c-line)!important;font-size:.76rem;white-space:nowrap;}
table.dt td{padding:.65rem .5rem;border-bottom:1px solid rgba(17,17,17,.06)!important;vertical-align:middle;}
table.dt tr:last-child td{border-bottom:none!important;}
table.dt .sm{display:block;color:var(--c-ink-muted);font-size:.72rem;}
table.dt .avatar{display:inline-flex;width:28px;height:28px;border-radius:50%;background:var(--c-canvas-deep);color:var(--c-ink-soft);align-items:center;justify-content:center;margin-right:.6rem;font-size:.72rem;font-weight:700;vertical-align:middle;}
table.dt .na{color:var(--c-ink-faint);}

/* ---------- widgets ---------- */
.stButton>button,[data-testid="stDownloadButton"] button,[data-testid="stFormSubmitButton"] button{border-radius:var(--r-pill);border:1px solid var(--c-line);background:var(--c-paper);color:var(--c-ink);
font-weight:700;box-shadow:var(--shadow-soft);}
.stButton>button:hover,[data-testid="stDownloadButton"] button:hover,[data-testid="stFormSubmitButton"] button:hover{border-color:var(--c-line-strong);color:var(--c-ink);}
.stButton>button[kind="primary"],[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"],[data-testid="stBaseButton-primary"]{
background:var(--c-ink);border:1px solid transparent;color:#fff;box-shadow:0 1px 0 rgba(255,255,255,.16) inset,0 8px 16px -8px rgba(17,17,17,.6);}
.stButton>button[kind="primary"]:hover,[data-testid="stBaseButton-primary"]:hover{background:#2A2A2A;color:#fff;border-color:transparent;}
.stButton>button[kind="primary"] p,[data-testid="stBaseButton-primary"] p{color:#fff;}
.stButton>button:disabled{opacity:.45;}
.st-key-addwidget button,.st-key-addwidget [data-testid="stPopover"] button{background:var(--c-ink)!important;border:1px solid transparent!important;color:#fff!important;border-radius:var(--r-pill)!important;font-weight:700;}
.st-key-addwidget button p{color:#fff;}
[data-baseweb="input"],[data-baseweb="textarea"],[data-baseweb="select"]>div{background:var(--c-paper)!important;border:1px solid var(--c-line)!important;border-radius:var(--r-sm)!important;}
[data-testid="stTextInputRootElement"]:focus-within,[data-testid="stTextAreaRootElement"]:focus-within,[data-testid="stNumberInputContainer"]:focus-within,
[data-baseweb="input"]:focus-within,[data-baseweb="textarea"]:focus-within,[data-baseweb="select"]:focus-within>div{border-color:var(--c-focus)!important;box-shadow:0 0 0 3px rgba(36,87,230,.16);}
[data-baseweb="base-input"]{background:transparent!important;}
.stTextInput input,.stTextArea textarea,.stNumberInput input{background:transparent!important;border:none!important;color:var(--c-ink)!important;}
[data-baseweb="popover"] [data-baseweb="menu"],[data-baseweb="popover"]>div{background:var(--c-paper);border-radius:var(--r-md);}
[data-baseweb="popover"]>div{border:1px solid var(--c-line);box-shadow:var(--shadow-lift);}
.stTabs [data-baseweb="tab-list"]{gap:.3rem;border-bottom:1px solid var(--c-line);}
.stTabs [data-baseweb="tab"]{background:transparent;color:var(--c-ink-muted);border-radius:var(--r-sm) var(--r-sm) 0 0;padding:.5rem .9rem;}
.stTabs [aria-selected="true"]{color:var(--c-ink);}
.stTabs [data-baseweb="tab-highlight"]{background:var(--c-ink);}
[data-testid="stExpander"]{border:1px solid var(--c-line);border-radius:var(--r-md);background:var(--c-paper);}
[data-testid="stAlert"]{border-radius:var(--r-md);border:1px solid var(--c-line);}
[data-testid="stDataFrame"]{border:1px solid var(--c-line);border-radius:var(--r-md);overflow:hidden;}
[data-testid="stProgress"]>div>div>div{background:var(--c-ink);}
.stCaption,[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] *{color:var(--c-ink-muted)!important;opacity:1;}
[data-testid="stMetric"]{background:var(--c-paper);border:1px solid var(--c-line);border-radius:var(--r-md);padding:.7rem .9rem;box-shadow:var(--shadow-soft);}
[data-testid="stForm"]{background:var(--c-paper);border:1px solid var(--c-line);border-radius:var(--r-lg);padding:1.2rem 1.3rem;box-shadow:var(--shadow-soft);}
[class*="st-key-card"] [data-testid="stForm"]{background:transparent;border:0;padding:0;box-shadow:none;}
[data-testid="stDialog"] :is(h1,h2,h3,p,label,input,textarea,button,div,span:not([data-testid="stIconMaterial"])){font-family:var(--font-body)!important;}
[data-testid="stDialog"] [role="dialog"]{background:var(--c-canvas);border:1px solid var(--c-line);border-radius:var(--r-lg);box-shadow:var(--shadow-lift);}
.stPlotlyChart,[data-testid="stPlotlyChart"]{max-width:100%;}
.js-plotly-plot,.plotly{background:transparent!important;}

/* ---------- plan chip, approval gate ---------- */
.plan-chip{display:inline-flex;align-items:center;gap:.5rem;margin:.1rem 0 .5rem .1rem;font-size:.76rem;color:var(--c-ink-soft);}
.plan-chip .tier{font-weight:700;font-size:.66rem;letter-spacing:.06em;padding:.14rem .55rem;border-radius:var(--r-pill);background:var(--c-ink);color:#fff;}
[class*="st-key-appr_"]{border:1px solid var(--c-line);border-radius:var(--r-md);padding:.8rem 1rem;margin-bottom:.6rem;background:var(--c-paper);box-shadow:var(--shadow-soft);}
[class*="st-key-appr_"]:not([class*="st-key-appr_ag_"]){border-left:4px solid var(--a-competitor);}   /* waiting for a human decision */
[class*="st-key-appr_"] button{min-height:2.75rem;}
.ev{font-size:.82rem;color:var(--c-ink-soft);border-left:2px solid var(--c-line-strong);padding-left:.6rem;margin:.3rem 0;}
/* ---------- mobile quick-jump (hidden on desktop; the sidebar is the navigation there) ---------- */
.st-key-mobilenav{display:none;}
.st-key-grounding_ctl{border:1px solid var(--c-line);border-radius:var(--r-md);padding:.4rem .9rem;background:var(--c-paper);}
.st-key-grounding_ctl label{min-height:2.75rem;align-items:center;}   /* >= 44px touch target */
.st-key-grounding_ctl [data-testid="stCheckbox"] label span,.st-key-grounding_ctl [data-testid="stToggle"] label span{font-size:1rem;}
.state-chip{display:inline-block;font-weight:700;font-size:.78rem;letter-spacing:.02em;padding:.18rem .65rem;border-radius:var(--r-pill);margin-right:.45rem;}
.state-chip.on{background:#DDF3E9;color:#0B6E4B;}
.state-chip.off{background:#FFEBC8;color:#8A4E00;}
@media (max-width: 768px){
  .st-key-mobilenav{display:block;position:sticky;top:3.4rem;z-index:50;margin:-.4rem 0 .6rem;}
  .st-key-mobilenav [data-baseweb="select"]>div{min-height:2.75rem;}
  .st-key-run_buttons button,.st-key-grounding_ctl button{min-height:2.9rem;}
}

/* ---------- welcome screen ---------- */
.hero{max-width:640px;margin:0 auto .4rem;text-align:center;}
.hero .eyebrow{font-size:.72rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--c-ink-muted);}
.hero h1{font-size:clamp(1.7rem,6.5vw,2.6rem);margin:.45rem 0 .5rem;padding:0;}
.hero h1 [data-testid="stHeaderActionElements"]{display:none;}
.hero p{margin:0 0 .9rem;color:var(--c-ink-muted)!important;}
.hero .steps{display:flex;gap:.6rem;list-style:none;padding:0;margin:0 0 .4rem;}
.hero .steps li{flex:1;display:flex;flex-direction:column;align-items:center;gap:.35rem;margin:0;padding:.7rem .4rem;font-size:.78rem;font-weight:600;line-height:1.3;
background:var(--c-paper);border:1px solid var(--c-line);border-radius:var(--r-md);box-shadow:var(--shadow-soft);}
.hero .steps b{display:grid;place-items:center;width:28px;height:28px;border-radius:50%;font-size:.8rem;box-shadow:inset -2px -2px 4px rgba(0,0,0,.08),inset 2px 2px 3px rgba(255,255,255,.8);}
.hero .steps li:nth-child(1) b{background:var(--a-visibility-tint);color:var(--a-visibility-text);}
.hero .steps li:nth-child(2) b{background:var(--a-competitor-tint);color:var(--a-competitor-text);}
.hero .steps li:nth-child(3) b{background:var(--a-report-tint);color:var(--a-report-text);}
.st-key-card_onboard{max-width:640px;margin:0 auto;background:var(--c-paper);border:1px solid var(--c-line);border-radius:var(--r-lg);padding:1.3rem 1.3rem 1.1rem;box-shadow:var(--shadow-lift);}
.stMain [data-testid="stExpander"]:has(.side-card){max-width:640px;margin:0 auto;}
.guide{list-style:none;margin:.2rem 0 .6rem;padding:0;}
.guide li{display:flex;gap:.6rem;align-items:flex-start;margin:0 0 .5rem;font-size:.9rem;}
.guide li i{flex:none;width:22px;height:22px;border-radius:50%;border:1px solid var(--c-line-strong);display:grid;place-items:center;font-style:normal;font-size:.72rem;font-weight:700;}
.guide li.done i{background:var(--c-ok);border-color:var(--c-ok);color:#fff;}
.guide li.done span{color:var(--c-ink-muted);}

/* ---------- motion: only subtle colour/shadow transitions, and none at all when the visitor asked for reduced motion ---------- */
@media (prefers-reduced-motion: no-preference){
  .stButton>button,[data-testid="stDownloadButton"] button,[data-testid="stFormSubmitButton"] button,.st-key-nav a[data-testid="stPageLink-NavLink"],
  [data-testid="stSidebarCollapseButton"] button,[data-testid="stExpandSidebarButton"]{transition:background-color .15s,border-color .15s,color .15s,box-shadow .15s;}
  .stButton>button,[data-testid="stFormSubmitButton"] button{transition:transform .12s,box-shadow .15s,background-color .15s,border-color .15s;}
  .stButton>button:active:not(:disabled),[data-testid="stFormSubmitButton"] button:active{transform:translateY(1px) scale(.985);}
  .hero,.st-key-card_onboard{animation:argos-rise .45s cubic-bezier(.2,.8,.2,1) both;}
  .st-key-card_onboard{animation-delay:.08s;}
  @keyframes argos-rise{from{opacity:0;transform:translateY(10px);}to{opacity:1;transform:none;}}
}
@media (prefers-reduced-motion: reduce){
  *,*::before,*::after{transition-duration:.01ms!important;scroll-behavior:auto!important;}
}
"""

# Streamlit paints native widgets from ITS palette (dark charcoal inputs, white labels when the phone is in dark mode or when
# .streamlit/config.toml did not load). Our surfaces are always light, so every text/field colour is forced here instead of
# trusting that palette. !important is deliberate: it has to beat Streamlit's own generated rules, and it is not scoped to
# .stApp because popovers and dialogs render in portals outside it.
_HARDEN = """
:root,.stApp{color-scheme:light;}
.stApp,[data-testid="stAppViewContainer"],[data-testid="stSidebar"],[data-testid="stMain"]{color:var(--c-text);}
[data-testid="stMarkdownContainer"],[data-testid="stMarkdownContainer"] :is(p,li,strong,em,h1,h2,h3,h4,h5,h6),
[data-testid="stWidgetLabel"],[data-testid="stWidgetLabel"] *,label,label *,:is(h1,h2,h3,h4,h5,h6){color:var(--c-text)!important;}
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] *,.stCaption,
.muted,.page-sub,.page-head .crumb,.card-title .s,.card-foot,.kpi .lbl,.kpi .sub,.side-card .d,.side-card .row,.argos-logo .sub,.legend .r,
[data-testid="stMetricLabel"],[data-testid="stMetricLabel"] *{color:var(--c-text-2)!important;opacity:1;}
.card-title .t,.side-card .t,.argos-logo .name,.kpi .num,.page-head .crumb b,.legend .n,[data-testid="stMetricValue"],[data-testid="stMetricValue"] *{color:var(--c-text)!important;}
[data-testid="stHeader"] *,[data-testid="stToolbar"] *{color:var(--c-text)!important;}

/* sidebar navigation */
.st-key-nav a[data-testid="stPageLink-NavLink"]{color:var(--c-text-2)!important;}
.st-key-nav a[data-testid="stPageLink-NavLink"] p{color:inherit!important;}
.st-key-nav a[data-testid="stPageLink-NavLink"]:hover{color:var(--c-active)!important;}
.st-key-nav a[data-testid="stPageLink-NavLink"][aria-current="page"],.st-key-nav a[data-testid="stPageLink-NavLink"][aria-current="page"] p{color:var(--c-active)!important;}
.st-key-nav a[data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"]{color:var(--c-ink-faint)!important;}
.st-key-nav a[href$="ai-visibility"] [data-testid="stIconMaterial"]{color:var(--a-visibility)!important;}
.st-key-nav a[href$="competitor-intelligence"] [data-testid="stIconMaterial"]{color:var(--a-competitor)!important;}
.st-key-nav a[href$="brand-inventory"] [data-testid="stIconMaterial"]{color:var(--a-drift)!important;}
.st-key-nav a[href$="reports"] [data-testid="stIconMaterial"]{color:var(--a-report)!important;}
.plan-chip{color:var(--c-text-2)!important;}.plan-chip .tier{color:#fff!important;}

/* form fields: clean white studio inputs, 1px grey border, dark text, readable placeholder, clear focus ring */
[data-testid="stTextInputRootElement"],[data-testid="stTextAreaRootElement"],[data-testid="stNumberInputContainer"],
[data-baseweb="input"],[data-baseweb="textarea"],[data-baseweb="select"]>div{background:var(--c-field-bg)!important;border:1px solid var(--c-field-border)!important;border-radius:var(--r-sm)!important;}
[data-baseweb="base-input"],[data-baseweb="select"]>div>div{background:transparent!important;border:0!important;}
input,textarea,[data-baseweb="select"] :is(div,span,input){color:var(--c-field-text)!important;-webkit-text-fill-color:var(--c-field-text)!important;caret-color:var(--c-field-text);}
input,textarea{background:transparent!important;}
input::placeholder,textarea::placeholder{color:var(--c-placeholder)!important;-webkit-text-fill-color:var(--c-placeholder)!important;opacity:1!important;}
[data-baseweb="input"]:focus-within,[data-baseweb="textarea"]:focus-within,[data-baseweb="select"]:focus-within>div{border-color:var(--c-focus)!important;box-shadow:0 0 0 3px rgba(36,87,230,.25)!important;}
[data-testid="stSelectbox"] [role="group"],[data-testid="stMultiSelect"] [role="group"],[data-testid="stDateInput"] [role="group"],
[data-testid="stNumberInput"] [role="group"]{background:var(--c-field-bg)!important;border:1px solid var(--c-field-border)!important;border-radius:var(--r-sm)!important;}
[data-testid="stSelectbox"] [role="group"]:focus-within,[data-testid="stMultiSelect"] [role="group"]:focus-within,[data-testid="stDateInput"] [role="group"]:focus-within,
[data-testid="stNumberInput"] [role="group"]:focus-within{border-color:var(--c-focus)!important;box-shadow:0 0 0 3px rgba(36,87,230,.25)!important;}
[role="group"] button,[role="group"] button svg{color:var(--c-text-2)!important;fill:var(--c-text-2)!important;}
[data-baseweb="select"] svg,[data-testid="stNumberInput"] button svg{fill:var(--c-text-2)!important;color:var(--c-text-2)!important;}
[data-testid="stNumberInput"] button{background:var(--c-field-bg)!important;color:var(--c-field-text)!important;}
[data-baseweb="popover"]>div,[data-baseweb="menu"],[role="listbox"]{background:var(--c-field-bg)!important;}
[role="option"],[data-baseweb="menu"] li{background:var(--c-field-bg)!important;color:var(--c-field-text)!important;}
[role="option"]:hover,[role="option"][aria-selected="true"],[data-baseweb="menu"] li:hover{background:#F3F4F6!important;}
[data-testid="stFileUploaderDropzone"]{background:var(--c-field-bg)!important;border:1px dashed var(--c-field-border)!important;}
[data-testid="stFileUploaderDropzone"] *{color:var(--c-field-text)!important;}

/* buttons */
[data-testid="stBaseButton-secondary"],[data-testid="stDownloadButton"] button,[data-testid="stBaseButton-secondaryFormSubmit"]{background:var(--c-field-bg)!important;color:var(--c-field-text)!important;border:1px solid var(--c-field-border)!important;}
button[data-testid="stBaseButton-secondary"] *,[data-testid="stDownloadButton"] button *,button[data-testid="stBaseButton-secondaryFormSubmit"] *,
button[data-testid="stBaseButton-secondary"] [data-testid="stMarkdownContainer"] p,button[data-testid="stBaseButton-secondaryFormSubmit"] [data-testid="stMarkdownContainer"] p{color:var(--c-field-text)!important;}
[data-testid="stBaseButton-primary"],[data-testid="stBaseButton-primaryFormSubmit"]{background:var(--c-ink)!important;color:#fff!important;border:1px solid transparent!important;}
button[data-testid="stBaseButton-primary"] *,button[data-testid="stBaseButton-primaryFormSubmit"] *,.st-key-addwidget button *,
button[data-testid="stBaseButton-primary"] [data-testid="stMarkdownContainer"] p,button[data-testid="stBaseButton-primaryFormSubmit"] [data-testid="stMarkdownContainer"] p,
.st-key-addwidget button [data-testid="stMarkdownContainer"] p{color:#fff!important;}

/* tabs, expanders, alerts */
.stTabs [data-baseweb="tab"],.stTabs [data-baseweb="tab"] p{color:var(--c-text-2)!important;}
.stTabs [aria-selected="true"],.stTabs [aria-selected="true"] p{color:var(--c-text)!important;}
[data-testid="stExpander"] summary,[data-testid="stExpander"] summary *{color:var(--c-text)!important;}
[data-testid="stExpander"] details{background:var(--c-paper)!important;}
[data-testid="stAlert"] *{color:var(--c-text)!important;}
"""

# Narrow screens, and phones that ask for the desktop site (a ~980px layout): a slimmer sidebar, tighter padding, 44px+ touch
# targets, 16px field text (so iOS does not zoom on focus) and a full-width primary action in forms.
_COMPACT = """
@media (max-width: 1024px){
  [data-testid="stSidebar"]{min-width:260px!important;max-width:260px!important;}
  .block-container{padding:1.2rem 1rem 2.2rem!important;}
  .page-head h1{font-size:1.5rem;}
  [data-testid="stForm"]{padding:1rem;}
  [data-baseweb="input"] input,[data-baseweb="textarea"] textarea{min-height:44px;font-size:16px!important;}
  [data-testid="stFormSubmitButton"],[data-testid="stFormSubmitButton"] button,div:has(> [data-testid="stFormSubmitButton"]),
  [data-testid="stElementContainer"]:has([data-testid="stFormSubmitButton"]){width:100%!important;}
  [data-testid="stFormSubmitButton"] button{min-height:3rem;}
  .side-card[style]{max-width:none!important;}
}
@media (max-width: 1180px){
  [data-testid="stHorizontalBlock"]:has([class*="st-key-card_"]){flex-wrap:wrap;}
  [data-testid="stHorizontalBlock"]:has([class*="st-key-card_"])>[data-testid="stColumn"]{flex:1 1 400px;min-width:min(100%,400px);}
}
@media (max-width: 640px){
  .block-container .side-card .row{flex-direction:column;gap:.1rem;}
  .block-container .side-card .row>span:last-child{text-align:left;}
  [data-testid="stSidebar"]{min-width:min(84vw,300px)!important;max-width:min(84vw,300px)!important;}
  .block-container{padding:3.6rem .8rem 2rem!important;}
}
"""


# Garden intro layer (components/intro.py). The pink is the video's own background so the clip melts into the page; the layer
# fades itself out after the clip has played (6s), then stops catching clicks. Not shown at all for reduced-motion visitors.
_INTRO = """
.st-key-argos_intro{position:fixed;inset:0;z-index:1000020;background:#F9D4D6;display:flex;flex-direction:column;align-items:center;justify-content:center;
gap:0;padding:1rem;animation:argos-intro-out .8s ease 6.2s forwards;}
.st-key-argos_intro [data-testid="stVideo"],.st-key-argos_intro video{width:min(88vw,88vh,640px)!important;height:auto!important;aspect-ratio:1/1;background:#F9D4D6;
border:0;border-radius:0;pointer-events:none;}
.st-key-argos_intro video::-webkit-media-controls,.st-key-argos_intro video::-webkit-media-controls-enclosure{display:none!important;}
.st-key-argos_intro [data-testid="stElementContainer"]{width:auto;}
.st-key-argos_intro .stButton{position:fixed;right:20px;bottom:20px;left:auto;width:auto!important;}
.st-key-argos_intro .stButton button{width:auto!important;min-width:6rem;min-height:2.75rem;padding:0 1.4rem;}
@keyframes argos-intro-out{to{opacity:0;visibility:hidden;}}
@media (prefers-reduced-motion: reduce){.st-key-argos_intro{display:none!important;}}
"""

CSS = _FONTS + _root() + _BASE + _HARDEN + _COMPACT + _INTRO


def active_nav_css(index: int) -> str:
    """Highlight the sidebar link at position ``index``. Streamlit marks the active page link with a hashed class only, so the
    sidebar passes the page's position instead. ``index`` is an int the app computed; nothing user-supplied reaches this CSS."""
    n = max(0, int(index)) + 1
    sel = f'.st-key-nav>:nth-child({n}) a[data-testid="stPageLink-NavLink"]'
    return (f'{sel}{{background:var(--c-paper);color:var(--c-active)!important;box-shadow:0 0 0 1px var(--c-line),0 2px 6px rgba(17,17,17,.08);}}'
            f'{sel} p{{color:var(--c-active)!important;font-weight:700;}}')


def inject() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)
