import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from google import genai
from pydantic import BaseModel
import time
import io

# Helper to safely retrieve Streamlit Secrets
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
.metric-subtext {
    font-size: 11px; color: #34D399; margin-top: 4px; font-family: monospace;
}
.engine-box {
    background: rgba(13,22,38,0.75); backdrop-filter: blur(6px);
    border: 1px solid rgba(168,85,247,0.25); border-radius: 12px; padding: 20px;
    line-height: 1.6; color: #DCEAFB; animation: fadeUp 0.6s ease;
}
@keyframes fadeUp { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: translateY(0); } }
</style>
""", unsafe_allow_html=True)


# --- DATA SCIENCE: MATHEMATICAL MAPPINGS ---
SPATIAL_WEIGHTS = {"Headline": 1.0, "Bullet Point": 0.8, "Body Paragraph": 0.5, "Footer": 0.2, "None": 0.0}
INTENT_WEIGHTS = {"Primary Choice": 1.0, "Secondary Alternative": 0.5, "Passive Mention": 0.2, "None": 0.0}

# --- TRUE EMPIRICAL CALIBRATION ENGINE (6-FEATURE VECTOR SUPPORT) ---
if "learned_weights" not in st.session_state:
    st.session_state.learned_weights = {
        "coverage": 0.25, "authority": 0.20, "mention": 0.20, 
        "position": 0.15, "semantic": 0.10, "completeness": 0.10
    }
    st.session_state.regression_metrics = None
    st.session_state.last_residuals = None
    st.session_state.last_y_pred = None
    st.session_state.is_calibrated = False
    st.session_state.data_source = "Heuristic Default"

def get_template_csv():
    df = pd.DataFrame(columns=[
        'coverage_ratio', 'auth_normalized', 'mention_w', 
        'position_w', 'semantic_similarity', 'completeness_score', 'actual_target'
    ])
    return df.to_csv(index=False).encode('utf-8')

def run_empirical_calibration(df=None):
    try:
        if df is not None:
            feature_cols = ['coverage_ratio', 'auth_normalized', 'mention_w', 'position_w', 'semantic_similarity', 'completeness_score']
            X = df[feature_cols].values
            y = df['actual_target'].values
            source_msg = f"Empirically calibrated against {len(df)} real records."
            data_label = "Empirical Telemetry"
        else:
            np.random.seed(42)
            n_samples = 1500
            X = np.random.rand(n_samples, 6)
            true_weights = np.array([0.30, 0.15, 0.20, 0.15, 0.10, 0.10]) 
            y = X.dot(true_weights) + np.random.normal(0, 0.04, n_samples)
            source_msg = "Synthetic baseline distribution (6 features)."
            data_label = "Synthetic Baseline"

        # OLS Regression
        fitted_weights, residuals_lstsq, rank, s = np.linalg.lstsq(X, y, rcond=None)
        y_pred = X.dot(fitted_weights)
        residuals = y - y_pred
        
        ss_res = np.sum(residuals**2)
        ss_tot = np.sum((y - np.mean(y))**2)
        r2 = 1 - (ss_res / ss_tot) if ss_tot > 0 else 0.0
        rmse = np.sqrt(np.mean(residuals**2))
        mae = np.mean(np.abs(residuals))
        
        fitted_weights_norm = fitted_weights / np.sum(fitted_weights)
        
        st.session_state.learned_weights = {
            "coverage": float(fitted_weights_norm[0]),
            "authority": float(fitted_weights_norm[1]),
            "mention": float(fitted_weights_norm[2]),
            "position": float(fitted_weights_norm[3]),
            "semantic": float(fitted_weights_norm[4]),
            "completeness": float(fitted_weights_norm[5])
        }
        st.session_state.regression_metrics = {"r2": r2, "rmse": rmse, "mae": mae}
        st.session_state.last_residuals = residuals
        st.session_state.last_y_pred = y_pred
        st.session_state.is_calibrated = True
        st.session_state.data_source = data_label
        
        return source_msg
    except Exception as e:
        return f"Error during calibration: {e}"


# --- RIGOROUS PURE DATA SCHEMA ---
class EntityMention(BaseModel):
    entity_name: str
    mentioned: bool
    spatial_position: str 
    recommendation_tier: str 
    sentiment_score: float 

class GEOAnalysis(BaseModel):
    verdict: str
    strengths: list[str]
    gaps: list[str]
    simulated_ai_answer: str
    target_brand_analysis: EntityMention
    competitors_analysis: list[EntityMention]
    explicit_switch_recommendation: bool 
    semantic_injection_payload: str
    creative_prompt: str


# --- DETERMINISTIC CALCULATION ENGINE ---
def calculate_keyword_coverage(text, keywords_csv):
    if not keywords_csv: return 0.0
    kws = [k.strip().lower() for k in keywords_csv.split(",") if k.strip()]
    if not kws: return 0.0
    hits = [k for k in kws if k in text.lower()]
    return len(hits) / len(kws)

def compute_semantic_similarity(text, query):
    if not text or not query: return 0.0
    q_words = set(query.lower().split())
    t_words = set(text.lower().split())
    if not q_words: return 0.0
    intersection = q_words.intersection(t_words)
    return len(intersection) / len(q_words)

def compute_answer_completeness(text):
    if not text: return 0.0
    sentences = [s for s in text.split('.') if len(s.strip()) > 10]
    score = min(1.0, len(sentences) / 5.0)
    return score

def compute_visibility_score(target_entity: EntityMention, coverage_ratio: float, authority_dr: int, query: str, answer_text: str):
    w_cov = coverage_ratio
    w_auth = authority_dr / 100.0
    w_mention = INTENT_WEIGHTS.get(target_entity.recommendation_tier, 0.0)
    w_cite = SPATIAL_WEIGHTS.get(target_entity.spatial_position, 0.0)
    w_semantic = compute_semantic_similarity(answer_text, query)
    w_comp = compute_answer_completeness(answer_text)
    
    W = st.session_state.learned_weights
    
    score = (W["coverage"] * w_cov) + \
            (W["authority"] * w_auth) + \
            (W["mention"] * w_mention) + \
            (W["position"] * w_cite) + \
            (W["semantic"] * w_semantic) + \
            (W["completeness"] * w_comp)
            
    return min(100.0, max(0.0, round(score * 100, 1)))

def compute_chi_threat(comp: EntityMention, explicit_switch: bool):
    if not comp.mentioned: return 0.0
    n_pos = SPATIAL_WEIGHTS.get(comp.spatial_position, 0.0)
    n_intent = INTENT_WEIGHTS.get(comp.recommendation_tier, 0.0)
    n_switch = 1.0 if explicit_switch else 0.0
    n_sentiment = (comp.sentiment_score + 1.0) / 2.0 
    
    base = (0.35 * n_pos) + (0.35 * n_intent) + (0.20 * n_sentiment) + (0.10 * n_switch)
    return round(base * 100, 1)


# UI Layout Header
st.markdown("""
<div style="position: relative; padding: 15px 0 20px 0; z-index: 0;">
    <div class="eye-wrap" style="position: absolute; left: 10px; top: 15px; z-index: -1;">
        <div class="eye-ring"></div>
        <div class="eye-core"></div>
    </div>
    <div style="padding-left: 120px;">
        <div class="argos-title">ARGOS</div>
        <div class="argos-sub" style="margin-top: 8px;">Deterministic GEO &amp; Brand Visibility Agent</div>
        <div class="status-pill"><span class="status-dot"></span> Multi-Judge Ensemble Matrix Online</div>
    </div>
</div>
<br>
""", unsafe_allow_html=True)

# Sidebar
with st.sidebar:
    st.markdown("### ⚙️ Engine Authentication")
    st.text_input("Gemini API Key", type="password", key="gemini_key")
    
    st.markdown("### 🧠 ML Weight Calibration")
    st.caption("Upload historical telemetry CSV matching 6-feature vector.")
    
    st.download_button("Download Telemetry Template", data=get_template_csv(), file_name="telemetry_template_6f.csv", mime="text/csv")
    uploaded_csv = st.file_uploader("Upload Telemetry CSV", type=["csv"])
    
    if st.button("🔄 Run OLS Regression & Diagnostics"):
        if uploaded_csv:
            df = pd.read_csv(uploaded_csv)
            msg = run_empirical_calibration(df)
            st.success(msg)
        else:
            msg = run_empirical_calibration(None)
            st.warning(msg)
            
    if st.session_state.is_calibrated:
        W = st.session_state.learned_weights
        M = st.session_state.regression_metrics
        st.markdown(f"""
        <div style="font-size:12px; color:#DCEAFB; margin-top:10px; background:rgba(255,255,255,0.05); padding:10px; border-radius:8px;">
        <b>Source:</b> {st.session_state.data_source}<br>
        <hr style="margin:5px 0; border-color:rgba(255,255,255,0.1);">
        <b>Fitted Coefficients (6-Feature):</b><br>
        <span style="color:#34D399;">Cov: {W['coverage']:.2f} | Auth: {W['authority']:.2f}</span><br>
        <span style="color:#34D399;">Tier: {W['mention']:.2f} | Pos: {W['position']:.2f}</span><br>
        <span style="color:#34D399;">Sem: {W['semantic']:.2f} | Comp: {W['completeness']:.2f}</span><br>
        <hr style="margin:5px 0; border-color:rgba(255,255,255,0.1);">
        <b>Model Fit Metrics:</b><br>
        R² : {M['r2']:.4f} | RMSE : {M['rmse']:.4f}
        </div>
        """, unsafe_allow_html=True)
        
        # Diagnostic Residual Plot Visualizer
        if st.session_state.last_residuals is not None:
            with st.expander("📊 OLS Diagnostic Residual Plots"):
                res = st.session_state.last_residuals
                ypred = st.session_state.last_y_pred
                
                fig = go.Figure()
                fig.add_trace(go.Scatter(x=ypred, y=res, mode='markers', marker=dict(color='#22D3EE', size=5, opacity=0.6)))
                fig.add_hline(y=0, line_dash="dash", line_color="#A855F7")
                fig.update_layout(
                    title="Residuals vs Fitted Values (Homoscedasticity Check)",
                    xaxis_title="Fitted Values", yaxis_title="Residuals",
                    template="plotly_dark", height=250, margin=dict(l=20, r=20, t=30, b=20)
                )
                st.plotly_chart(fig, use_container_width=True)
    
    st.markdown("### 🏢 Brand & Competitor Map")
    b_name = st.text_input("Target Brand Name", "Patagonia")
    b_domain = st.text_input("Brand Domain (for DR)", "patagonia.com")
    domain_authority = st.number_input("Domain Rating (DR) Override", min_value=1, max_value=100, value=92)
    b_keywords = st.text_area("Brand Genome (CSV)", "sustainable jacket, gore-tex alternative, lifetime warranty, eco-friendly")
    
    st.markdown("### ⚔️ Competitor Matrix")
    c_names = st.text_area("Competitors (CSV)", "Arc'teryx, The North Face, Columbia, Salomon")

st.markdown("### 📡 Query Simulation")
query = st.text_input("Ask ARGOS:", placeholder="What are the best sustainable waterproof jackets for hiking?")


if st.button("👁️ Run ARGOS Matrix"):
    api_key = st.session_state.get("gemini_key", "") or gemini_secret
    if not api_key: st.error("API Key required.")
    else:
        with st.spinner("Executing Multi-Judge Ensemble Polling Matrix..."):
            client = genai.Client(api_key=api_key)
            
            PERSONAS = [
                "Objective Research Assistant (Focus: Facts, specifications, unbiased data, scientific methodology)",
                "Consumer Shopping Assistant (Focus: Value, user reviews, practicality, price-to-performance)",
                "Comparative Analyst (Focus: Head-to-head brand comparison, market alternatives, strict feature mapping)"
            ]
            
            runs_data = []

            for idx, persona in enumerate(PERSONAS):
                prompt = f"""You are a GEO analyst algorithm evaluating generative AI models. 
INPUT: Query: "{query}"
Target Brand: {b_name}
Competitors: {c_names}
AI BEHAVIORAL PERSONA TO SIMULATE: {persona}

OUTPUT DIRECTIVES:
1. Objectively simulate how this specific persona would answer the user's query.
2. Carefully classify where (if at all) the target brand and competitors were placed in the generated answer (Headline, Bullet Point, Body Paragraph, Footer, None).
3. Classify their recommendation tier (Primary Choice, Secondary Alternative, Passive Mention, None).
4. semantic_injection_payload: Generate a mathematically optimized NLP payload to be embedded on {b_name}'s website. Objective: Maximize entity relevance for {b_name} and close the TF-IDF keyword gap."""

                try:
                    response = client.models.generate_content(
                        model="gemini-3.6-flash",
                        contents=prompt,
                        config={"temperature": 0.6, "response_mime_type": "application/json", "response_schema": GEOAnalysis},
                    )
                    res_obj = GEOAnalysis.model_validate_json(response.text)
                    
                    cov_ratio = calculate_keyword_coverage(res_obj.simulated_ai_answer, b_keywords)
                    vis_score = compute_visibility_score(res_obj.target_brand_analysis, cov_ratio, domain_authority, query, res_obj.simulated_ai_answer)
                    
                    comp_metrics = []
                    for comp in res_obj.competitors_analysis:
                        chi = compute_chi_threat(comp, res_obj.explicit_switch_recommendation)
                        comp_metrics.append({"name": comp.entity_name, "mentioned": comp.mentioned, "chi": chi})
                        
                    runs_data.append({
                        "obj": res_obj,
                        "vis_score": vis_score,
                        "cov_pct": round(cov_ratio * 100),
                        "comp_metrics": comp_metrics
                    })
                except Exception as e:
                    st.error(f"Error on Persona {idx+1}: {e}")

            if runs_data:
                vis_scores = [r["vis_score"] for r in runs_data]
                mean_vis = np.mean(vis_scores)
                std_vis = np.std(vis_scores, ddof=1) if len(vis_scores) > 1 else 0.0
                
                # --- BOOTSTRAP CONFIDENCE INTERVALS (1000 Resamples) ---
                boot_means = []
                for _ in range(1000):
                    resample = np.random.choice(vis_scores, size=len(vis_scores), replace=True)
                    boot_means.append(np.mean(resample))
                ci_lower = max(0.0, np.percentile(boot_means, 2.5))
                ci_upper = min(100.0, np.percentile(boot_means, 97.5))
                
                mean_cov = np.mean([r["cov_pct"] for r in runs_data])
                
                # CONSENSUS SELECTION VIA MEDIAN CONSENSUS
                consensus_run = min(runs_data, key=lambda x: abs(x["vis_score"] - mean_vis))
                consensus_result = consensus_run["obj"]

                st.success(f"Matrix complete. Multi-judge consensus extracted across {len(PERSONAS)} behavioral perspectives.")

                # SAFE EVALUATED VARIABLES (Zero string parsing crash risks)
                vis_color = "#34D399" if mean_vis > 65 else "#F87171"
                max_threat = max([c["chi"] for r in runs_data for c in r["comp_metrics"]], default=0.0)
                threat_color = "#EF4444" if max_threat > 50 else "#F59E0B"
                formatted_mean_vis = f"{mean_vis:.1f}"
                formatted_ci_lower = f"{ci_lower:.1f}"
                formatted_ci_upper = f"{ci_upper:.1f}"
                formatted_std_vis = f"{std_vis:.1f}"
                formatted_mean_cov = f"{mean_cov:.0f}"
                formatted_max_threat = f"{max_threat:.1f}"

                c1, c2, c3, c4 = st.columns(4)
                
                with c1:
                    st.markdown(
                        f"""<div class="metric-card">
                            <div class="metric-value" style="color: {vis_color};">{formatted_mean_vis}</div>
                            <div class="metric-label">Mean Visibility Index</div>
                            <div class="metric-subtext">Bootstrapped 95% CI: [{formatted_ci_lower} - {formatted_ci_upper}]</div>
                        </div>""",
                        unsafe_allow_html=True
                    )
                with c2:
                    st.markdown( 
                        f"""<div class="metric-card"> <div class="metric-value" style="color:#A855F7">± {std_vis:.1f}</div>
                        <div class="metric-label">Volatility (Std Dev σ)</div>
                        <div class="metric-subtext">Ensemble Variance</div>
                    </div>""", unsafe_allow_html=True)
                with c3:
                    st.markdown(f"""
                    <div class="metric-card">
                        <div class="metric-value" style="color:#22D3EE">{mean_cov:.0f}%</div>
                        <div class="metric-label">Avg Keyword Coverage</div>
                        <div class="metric-subtext">Extended 6-Feature Vector</div>
                    </div>""", unsafe_allow_html=True)
                with c4:
                    st.markdown(f"""
                    <div class="metric-card">
                        <div class="metric-value" style="color:{threat_color}">{max_threat:.1f}</div>
                        <div class="metric-label">Peak CHI™ Threat</div>
                        <div class="metric-subtext">Max Competitor Score</div>
                    </div>""", unsafe_allow_html=True)

                st.markdown("---")
                
                st.markdown("### 📊 Competitive Share-of-Voice Leaderboard")
                
                comp_agg = {}
                for r in runs_data:
                    for c in r["comp_metrics"]:
                        if c["name"] not in comp_agg:
                            comp_agg[c["name"]] = {"mentions": 0, "chi_sum": 0.0}
                        if c["mentioned"]:
                            comp_agg[c["name"]]["mentions"] += 1
                        comp_agg[c["name"]]["chi_sum"] += c["chi"]
                        
                leaderboard = []
                for name, data in comp_agg.items():
                    avg_chi = data["chi_sum"] / len(runs_data)
                    leaderboard.append({"Entity": name, "Mentions (out of 3)": data["mentions"], "Mean Threat Score (CHI)": round(avg_chi, 1)})
                
                if leaderboard:
                    df = pd.DataFrame(leaderboard).sort_values("Mean Threat Score (CHI)", ascending=False)
                    st.dataframe(df, use_container_width=True, hide_index=True)
                
                st.markdown("---")
                st.markdown("#### Simulated AI Output (Ensemble Consensus Representation)")
                st.markdown(f"""<div class="engine-box">{consensus_result.simulated_ai_answer}</div>""", unsafe_allow_html=True)
                
                st.markdown("<br>", unsafe_allow_html=True)
                st.markdown("### 💉 Autonomous Counter-Measure (SIP™)")
                st.markdown(f"""
                <div style="background: rgba(16, 185, 129, 0.08); border: 1px solid rgba(16, 185, 129, 0.4); border-radius: 12px; padding: 22px; color: #D1FAE5; line-height: 1.6;">
                    <div style="font-family: 'Orbitron', sans-serif; font-weight: 700; color: #34D399; margin-bottom: 12px; font-size: 15px; letter-spacing: 2px;">
                        [🎯 SEMANTIC OPTIMIZATION TARGET (CONSENSUS)]
                    </div>
                    Based on multi-judge deterministic spatial analysis, inject the following payload onto your domain to maximize entity relevance and close TF-IDF gaps.
                    <br><br>
                    <strong style="color: #6EE7B7; text-transform: uppercase; font-size: 13px; letter-spacing: 1px;">OPTIMIZED PAYLOAD STRING:</strong><br>
                    <div style="background: rgba(0,0,0,0.3); border-left: 3px solid #34D399; padding: 15px; margin-top: 10px; font-style: italic; color: #A7F3D0;">
                        "{consensus_result.semantic_injection_payload}"
                    </div>
                </div>
                """, unsafe_allow_html=True)






    
            
