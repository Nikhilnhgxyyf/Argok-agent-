import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from google import genai
from pydantic import BaseModel
from urllib.parse import urlparse
import requests


# Helper to safely retrieve Streamlit Secrets (Works locally, in Colab, and on Cloud)
def get_secret(key_name):
    try:
        return st.secrets.get(key_name, "")
    except Exception:
        return ""


gemini_secret = get_secret("GEMINI_API_KEY")
ahrefs_secret = get_secret("AHREFS_TOKEN")


st.set_page_config(page_title="ARGOS | GEO Intelligence Agent", page_icon="👁️", layout="wide")

# Futuristic Cyberpunk Styling
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700;900&family=Rajdhani:wght@400;600&display=swap');

html, body, [data-testid="stAppViewContainer"], [data-testid="stMarkdownContainer"] {
    font-family: 'Rajdhani', sans-serif;
}

[data-testid="stAppViewContainer"] {
    background:
        radial-gradient(circle at 15% 0%, rgba(34,211,238,0.08), transparent 40%),
        radial-gradient(circle at 85% 100%, rgba(168,85,247,0.10), transparent 40%),
        repeating-linear-gradient(0deg, rgba(34,211,238,0.035) 0px, rgba(34,211,238,0.035) 1px, transparent 1px, transparent 42px),
        repeating-linear-gradient(90deg, rgba(34,211,238,0.035) 0px, rgba(34,211,238,0.035) 1px, transparent 1px, transparent 42px),
        #05070D;
}
[data-testid="stHeader"] { background: rgba(0,0,0,0); }
[data-testid="stSidebar"] { background: #0A0F1A; border-right: 1px solid rgba(34,211,238,0.15); }

h1, h2, h3, h4 { font-family: 'Orbitron', sans-serif !important; color: #E6F1FF; }

.argos-title {
    font-family: 'Orbitron', sans-serif; font-size: 54px; font-weight: 900; letter-spacing: 6px;
    background: linear-gradient(90deg, #22D3EE, #A855F7);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    margin-bottom: -8px; line-height: 1;
}
.argos-sub {
    font-family: 'Rajdhani', sans-serif; color: #8DA3C0; letter-spacing: 3px;
    font-size: 15px; text-transform: uppercase;
}
.status-pill {
    display:inline-flex; align-items:center; gap:8px; font-size:13px; color:#34D399;
    letter-spacing:2px; text-transform:uppercase; margin-top:10px;
}
.status-dot {
    width:8px; height:8px; border-radius:50%; background:#34D399;
    box-shadow:0 0 8px #34D399; animation: blink 1.6s ease-in-out infinite;
}
@keyframes blink { 0%,100%{opacity:1;} 50%{opacity:0.3;} }

.eye-wrap { position: relative; width: 88px; height: 88px; display:flex; align-items:center; justify-content:center; }
.eye-ring {
    position: absolute; width: 88px; height: 88px; border-radius: 50%;
    border: 2px solid transparent; border-top-color: #22D3EE; border-right-color: #A855F7;
    animation: spin 3.5s linear infinite;
}
.eye-core {
    width: 44px; height: 44px; border-radius: 50%;
    background: radial-gradient(circle at 35% 35%, #7DF9FF, #22D3EE 45%, #0B4A57 100%);
    box-shadow: 0 0 18px 4px rgba(34,211,238,0.65), 0 0 40px 10px rgba(168,85,247,0.25);
    animation: pulse 2.2s ease-in-out infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes pulse {
    0%, 100% { transform: scale(1); box-shadow: 0 0 18px 4px rgba(34,211,238,0.65), 0 0 40px 10px rgba(168,85,247,0.25); }
    50% { transform: scale(1.08); box-shadow: 0 0 26px 8px rgba(34,211,238,0.9), 0 0 55px 16px rgba(168,85,247,0.4); }
}

.stButton>button {
    background: linear-gradient(90deg, #0EA5B7, #7C3AED); color: #F5FBFF; border: none;
    border-radius: 8px; padding: 14px 24px; font-family: 'Orbitron', sans-serif;
    font-weight: 700; letter-spacing: 2px; width: 100%; transition: all 0.25s ease;
}
.stButton>button:hover { box-shadow: 0 0 24px rgba(34,211,238,0.6); transform: translateY(-2px); }

.fetch-btn>button {
    background: rgba(255, 136, 0, 0.15) !important;
    border: 1px solid rgba(255, 136, 0, 0.5) !important;
    color: #FFB366 !important; padding: 10px 20px;
}
.fetch-btn>button:hover { background: rgba(255, 136, 0, 0.3) !important; box-shadow: 0 0 15px rgba(255, 136, 0, 0.4) !important; }

.reset-btn>button {
    background: rgba(239, 68, 68, 0.2) !important;
    border: 1px solid rgba(239, 68, 68, 0.5) !important;
    color: #FCA5A5 !important;
}
.reset-btn>button:hover {
    background: rgba(239, 68, 68, 0.4) !important;
    box-shadow: 0 0 15px rgba(239, 68, 68, 0.5) !important;
}

.metric-card {
    background: rgba(13,22,38,0.75); backdrop-filter: blur(6px);
    border: 1px solid rgba(34,211,238,0.25); border-radius: 14px; padding: 22px;
    text-align: center; box-shadow: 0 0 20px rgba(34,211,238,0.08); animation: fadeUp 0.5s ease;
}
.metric-value {
    font-family:'Orbitron',sans-serif; font-size: 34px; font-weight: 900;
    text-shadow: 0 0 12px rgba(34,211,238,0.5);
}
.metric-label {
    font-size: 12px; color: #8DA3C0; text-transform: uppercase;
    letter-spacing: 2px; font-weight: 600; margin-top: 6px;
}
.engine-box {
    background: rgba(13,22,38,0.75); backdrop-filter: blur(6px);
    border: 1px solid rgba(168,85,247,0.25); border-radius: 12px; padding: 20px;
    line-height: 1.6; color: #DCEAFB; animation: fadeUp 0.6s ease;
}
@keyframes fadeUp { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: translateY(0); } }

.sidebar-credit {
    font-size: 12px; color: #5B7290; line-height: 1.8;
    border-top: 1px solid rgba(255,255,255,0.08); padding-top: 14px; margin-top: 18px;
}
</style>
""", unsafe_allow_html=True)


# Helper Functions
def clean_domain_name(url_or_domain):
    if not url_or_domain: return ""
    val = url_or_domain.strip().lower()
    if not val.startswith(("http://", "https://")): val = "https://" + val
    parsed = urlparse(val)
    domain = parsed.netloc or parsed.path
    return domain.replace("www.", "").split('/')[0]


def calculate_free_domain_authority(domain_input, brand_name):
    if not domain_input and not brand_name: return 65
    clean_dom = clean_domain_name(domain_input) if domain_input else brand_name.lower().replace(" ", "")
    top_tier = ["patagonia", "nike", "apple", "adidas", "amazon", "columbia", "arcteryx", "northface", "salomon", "rei", "flipkart"]
    if any(t in clean_dom for t in top_tier): return 92
    score = 60
    if ".org" in clean_dom or ".gov" in clean_dom: score += 20
    elif ".edu" in clean_dom: score += 25
    elif ".com" in clean_dom: score += 10
    return min(max(score, 15), 95)


def fetch_ahrefs_dr(domain, token=""):
    if not domain: return None
    url = "https://api.ahrefs.com/v3/public/domain-rating-free"
    headers = {"Accept": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    try:
        res = requests.get(url, headers=headers, params={"target": domain}, timeout=4)
        if res.status_code == 200:
            data = res.json()
            return int(data.get("domain_rating", {}).get("domain_rating", 0))
    except Exception:
        pass
    return None


# Session State Initialization
if "dr_slider" not in st.session_state: st.session_state.dr_slider = 65
if "status_msg" not in st.session_state: st.session_state.status_msg = None


# Callbacks for Buttons
def reset_callback():
    for key in ["gemini_key", "ahrefs_token", "b_name", "b_domain", "b_keywords", "c_name", "c_domain", "u_query"]:
        st.session_state[key] = ""
    st.session_state.dr_slider = 65
    st.session_state.history = []
    st.session_state.status_msg = ("info", "All inputs cleared successfully.")


def fetch_dr_callback():
    domain = st.session_state.get("b_domain", "")
    token = st.session_state.get("ahrefs_token", "") or ahrefs_secret
    brand = st.session_state.get("b_name", "")
    
    if domain:
        clean_dom = clean_domain_name(domain)
        score = fetch_ahrefs_dr(clean_dom, token)
        if score is not None:
            st.session_state.dr_slider = score
            st.session_state.status_msg = ("success", f"Pulled Ahrefs DR {score} for {clean_dom}")
        else:
            fallback_score = calculate_free_domain_authority(clean_dom, brand)
            st.session_state.dr_slider = fallback_score
            st.session_state.status_msg = ("info", f"Calculated DR {fallback_score} for {clean_dom}")
    else:
        st.session_state.status_msg = ("warning", "Please enter a Brand Website first.")


# UI Layout Header (FIXED OVERLAP ISSUE)
st.markdown("""
<div style="position: relative; padding: 15px 0 20px 0; z-index: 0;">
    <div class="eye-wrap" style="position: absolute; left: 10px; top: 15px; z-index: -1;">
        <div class="eye-ring"></div>
        <div class="eye-core"></div>
    </div>
    <div style="padding-left: 120px;">
        <div class="argos-title">ARGOS</div>
        <div class="argos-sub" style="margin-top: 8px;">Autonomous GEO &amp; Brand Visibility Agent</div>
        <div class="status-pill"><span class="status-dot"></span> System Online</div>
    </div>
</div>
<br>
""", unsafe_allow_html=True)


# Sidebar Controls
with st.sidebar:
    st.markdown("### ⚙️ Engine Authentication")
    if gemini_secret:
        st.caption("🟢 System Gemini Key Loaded")
    st.text_input("Gemini API Key (Override)", type="password", key="gemini_key", placeholder="Optional override key...")

    st.markdown("### 📊 Ahrefs DR Integration")
    if ahrefs_secret:
        st.caption("🟢 System Ahrefs Token Loaded")
    st.text_input("Ahrefs API Token (Override)", type="password", key="ahrefs_token", help="Paste Ahrefs bearer token if available.", placeholder="Optional override token...")

    st.markdown("### 🏢 Brand Setup")
    st.text_input("Target Brand Name", key="b_name", placeholder="e.g. EcoGear")
    st.text_input("Target Brand Website / URL", key="b_domain", placeholder="e.g. ecogear.com")
    
    st.markdown('<div class="fetch-btn">', unsafe_allow_html=True)
    st.button("📡 Fetch Live DR Score", on_click=fetch_dr_callback)
    st.markdown('</div><br>', unsafe_allow_html=True)
    
    st.text_area("Brand Genome (comma-separated keywords)", key="b_keywords", placeholder="e.g. sustainable, waterproof")
    st.text_input("Top Competitor", key="c_name", placeholder="e.g. Patagonia")
    st.text_input("Competitor Website / URL", key="c_domain", placeholder="e.g. patagonia.com")

    st.markdown("---")
    keyword_weight = st.slider("Keyword-Match Weight", 0.0, 1.0, 0.65, help="Weight given to keyword occurrences in response.")
    domain_authority = st.slider("Citation Authority Index (0-100)", 0, 100, key="dr_slider")

    st.markdown("---")

    st.markdown('<div class="reset-btn">', unsafe_allow_html=True)
    st.button("🔄 Reset All Inputs", on_click=reset_callback)
    st.markdown('</div>', unsafe_allow_html=True)

    st.markdown("""
    <div class="sidebar-credit">
    BUILT BY FLAMINGO GROUP<br>
    Nikhil Sonar — CS Student, SIEM<br>
    Devashish Swami — AI Student, SIEM
    </div>
    """, unsafe_allow_html=True)

# Display status notifications if triggered by buttons
if st.session_state.status_msg:
    msg_type, msg_text = st.session_state.status_msg
    if msg_type == "success": st.success(msg_text)
    elif msg_type == "info": st.info(msg_text)
    elif msg_type == "warning": st.warning(msg_text)
    st.session_state.status_msg = None


st.markdown("### 📡 Query Simulation")
st.text_input("Ask ARGOS how an AI engine would answer:", key="u_query", placeholder="e.g. What are the best sustainable waterproof jackets for hiking?")


# Pydantic Schema - INCLUDES PATENTABLE METRIC
class GEOAnalysis(BaseModel):
    visibility_score: int
    verdict: str
    strengths: list[str]
    gaps: list[str]
    simulated_ai_answer: str
    creative_prompt: str
    mentions_competitor: bool
    competitor_share_of_voice: float # NEW FOR PDI ALGORITHM


def keyword_coverage(text, keywords_csv):
    if not keywords_csv: return 0, []
    kws = [k.strip().lower() for k in keywords_csv.split(",") if k.strip()]
    if not kws: return 0, []
    text_lower = text.lower()
    hits = [k for k in kws if k in text_lower]
    return round(100 * len(hits) / len(kws)), hits


def score_color(score):
    if score >= 70: return "#34D399"
    if score >= 40: return "#FBBF24"
    return "#F87171"

def pdi_color(score): # UNIQUE COLOR LOGIC FOR PATENT METRIC (Lower is better)
    if score >= 50: return "#EF4444" 
    if score >= 20: return "#F59E0B"
    return "#10B981"


# Main Scan Execution
if st.button("👁️ Run ARGOS Scan"):
    api_key = st.session_state.get("gemini_key", "") or gemini_secret
    b_name = st.session_state.get("b_name", "")
    query = st.session_state.get("u_query", "")

    if not api_key:
        st.error("Gemini API Key is required. Please enter a key in the sidebar or configure st.secrets.")
    elif not b_name or not query:
        st.warning("Please fill in Target Brand Name and Query Simulation to proceed.")
    else:
        with st.spinner("Scanning the generative web..."):
            try:
                client = genai.Client(api_key=api_key)
                b_domain = st.session_state.get("b_domain", "")
                kws = st.session_state.get("b_keywords", "")
                c_name = st.session_state.get("c_name", "")

                prompt = f"""You are a Generative Engine Optimization (GEO) analyst evaluating search engine visibility in modern generative AI systems (SearchGPT, Perplexity, Gemini Overviews).

### INPUT DATA
- Consumer Query: "{query}"
- Target Brand: {b_name} (Domain: {b_domain if b_domain else 'N/A'})
- Brand Genome Keywords: {kws if kws else 'N/A'}
- Top Competitor: {c_name if c_name else 'N/A'}
- Evaluated Citation Authority Index (Ahrefs DR equivalent): {domain_authority}/100

### REALISTIC GEO EVALUATION DIRECTIVES
1. **Unbiased AI Modeling**: Function as a strictly objective AI assistant. Do NOT artificially mention {b_name} unless its domain authority ({domain_authority}/100) and keyword genome legitimately merit a recommendation for this exact user query.
2. **Authority Penalties**: If Citation Authority is low (<40), heavily penalize the brand's visibility score.
3. **Semantic Fit**: Check if the consumer query matches the brand's primary value proposition and core keywords.
4. **Required Output**:
   - Visibility Score (0-100) representing organic probability of surfacing in an AI search result.
   - One-line executive verdict on brand positioning.
   - Up to 3 concrete strengths and up to 3 competitive gaps vs {c_name if c_name else 'the competitor'}.
   - The exact 3-5 sentence answer an unbiased AI search engine would return to this user.
   - Boolean stating if {c_name if c_name else 'the competitor'} organically appears in the AI answer.
   - competitor_share_of_voice: A float (0.0 to 1.0) indicating the percentage of the simulated answer that focuses on the competitor instead of the target brand.
   - One creative text prompt for generating a companion conceptual graphic."""

                response = client.models.generate_content(
                    model="gemini-3.6-flash",
                    contents=prompt,
                    config={"response_mime_type": "application/json", "response_schema": GEOAnalysis},
                )

                result = GEOAnalysis.model_validate_json(response.text)
                coverage_pct, hits = keyword_coverage(result.simulated_ai_answer, kws)
                
                # STANDARD METRIC
                blended = round(result.visibility_score * (1 - keyword_weight) + coverage_pct * keyword_weight)
                
                # NOVEL PROPRIETARY METRIC (Parasitic Displacement Index™)
                # Calculates how severely a competitor hijacked the prompt based on their AI share of voice vs your missing keywords.
                pdi_score = round(result.competitor_share_of_voice * (1 - (coverage_pct / 100)) * 100)

                st.success("Analysis complete")

                # CHANGED TO 4 COLUMNS TO FIT THE NEW PATENTABLE METRIC
                c1, c2, c3, c4 = st.columns(4)
                with c1:
                    st.markdown(f"""<div class="metric-card"><div class="metric-value" style="color:{score_color(blended)}">{blended}</div><div class="metric-label">Blended Visibility Index</div></div>""", unsafe_allow_html=True)
                with c2:
                    st.markdown(f"""<div class="metric-card"><div class="metric-value" style="color:#22D3EE">{coverage_pct}%</div><div class="metric-label">Keyword Coverage</div></div>""", unsafe_allow_html=True)
                    st.caption(("Matched: " + ", ".join(hits)) if hits else "No direct keyword matches")
                with c3:
                    comp_disp = c_name if c_name else "Competitor"
                    mentioned = "Yes" if result.mentions_competitor else "No"
                    st.markdown(f"""<div class="metric-card"><div class="metric-value" style="color:#A855F7">{mentioned}</div><div class="metric-label">{comp_disp} Mentioned</div></div>""", unsafe_allow_html=True)
                with c4:
                    # RENDER THE NEW PROPRIETARY PDI SCORE
                    st.markdown(f"""<div class="metric-card"><div class="metric-value" style="color:{pdi_color(pdi_score)}">{pdi_score}</div><div class="metric-label">PDI™ (Hijack Risk)</div></div>""", unsafe_allow_html=True)

                st.markdown(f"#### Verdict: {result.verdict}")

                cs, cg = st.columns(2)
                with cs:
                    st.markdown("**Strengths**")
                    for s in result.strengths: st.markdown(f"- {s}")
                with cg:
                    comp_hdr = c_name if c_name else "Competitor"
                    st.markdown(f"**Gaps vs {comp_hdr}**")
                    for g in result.gaps: st.markdown(f"- {g}")

                st.markdown("#### Simulated AI Answer")
                st.markdown(f"""<div class="engine-box">{result.simulated_ai_answer}</div>""", unsafe_allow_html=True)

                with st.expander("🎨 Companion visual prompt"):
                    st.code(result.creative_prompt, language="text")

                if "history" not in st.session_state: st.session_state.history = []
                st.session_state.history.append({"query": query[:40], "score": blended})
                
                if len(st.session_state.history) > 1:
                    st.markdown("#### 📈 Session Trend")
                    hist_df = pd.DataFrame(st.session_state.history)
                    fig = go.Figure()
                    fig.add_trace(go.Scatter(
                        y=hist_df["score"], mode="lines+markers",
                        line=dict(color="#22D3EE", width=3), marker=dict(color="#A855F7", size=8),
                        fill="tozeroy", fillcolor="rgba(34,211,238,0.08)",
                    ))
                    fig.update_layout(
                        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                        font_color="#8DA3C0", margin=dict(l=10, r=10, t=10, b=10), height=220,
                        xaxis=dict(showgrid=False, title="Run"),
                        yaxis=dict(showgrid=True, gridcolor="rgba(255,255,255,0.06)", title="Score", range=[0, 100]),
                    )
                    st.plotly_chart(fig, use_container_width=True)

            except Exception as e:
                st.error(f"System Error: {e}")
