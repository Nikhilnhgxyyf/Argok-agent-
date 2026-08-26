import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from google import genai
from pydantic import BaseModel, Field
import hashlib
import requests
import re
import time
import threading
import concurrent.futures
from difflib import SequenceMatcher
import json
from datetime import datetime, timezone
import gspread
from google.oauth2.service_account import Credentials

# =====================================================================
# HARDENING PASS -- everything else in this file is untouched: same
# UI, same CSS, same scoring formulas/weights, same schemas, same
# aggregation/rendering logic.
#
# First pass:
# 1. compute_semantic_similarity used model="text-embedding-004".
#    Google shut that model down on Jan 14, 2026. Every call to it has
#    been throwing and silently falling back to the crude word-overlap
#    heuristic in the except: block -- so the "Semantic" slice of your
#    visibility score hasn't been a real embedding similarity for
#    months. Fixed to "gemini-embedding-001" (same call shape, same
#    response.embeddings[i].values access, so it's a one-line fix).
#    Your gemini-3.6-flash call elsewhere is current and correct --
#    left untouched.
# 2. fetch_authority_metrics now has @st.cache_data so it isn't
#    re-hit on every Streamlit rerun (e.g. every keystroke anywhere
#    else in the sidebar) -- same inputs/outputs, just memoized.
# 3. The 4 persona calls to Gemini now run concurrently (ThreadPool)
#    instead of one-by-one, each with 1 automatic retry on failure.
#    Same prompts, same per-persona computation, same aggregation
#    after -- just parallel instead of sequential.
# 4. Clicking "Run" with an empty query or brand name now shows a
#    warning instead of burning an API call on nothing.
#
# Fixes from the errors on your last run:
# 5. compute_probabilistic_visibility read st.session_state directly.
#    Streamlit's session_state isn't reliably reachable from threads
#    you spawn yourself -- which change #3 does. That's the
#    "st.session_state has no attribute 'learned_weights'" error on
#    Persona 1/2. Fixed by reading the weights once on the main
#    thread and passing them in as a plain argument instead.
# 6. Your key's free tier caps generate_content at 5 requests/minute
#    (confirmed straight from the 429 error payload you got on
#    Persona 3/4). 4 personas x up to 2 Gemini calls each can exceed
#    that in one burst, and running them concurrently (change #3)
#    makes that MORE likely, not less. Added a small rate limiter
#    (GEMINI_MAX_CALLS_PER_WINDOW below) that every Gemini call now
#    waits on, so a run stays under quota instead of erroring out.
#    A full run now realistically takes ~60-100+ seconds on the free
#    tier -- slower than pure concurrency, but it actually finishes.
#    Raise GEMINI_MAX_CALLS_PER_WINDOW if you move to a paid tier.
#
# The exhaustive platform_audit_trail (added after this) has no cap on
# how many platforms it lists, which raises real truncation risk on a
# free-tier model. Addressed without shrinking the audit itself:
# 7. max_output_tokens is now explicit at 65,536 (gemini-3.6-flash's
#    real ceiling, confirmed from Google's own model card) instead of
#    left unset.
# 8. thinking_level starts at "medium" -- gemini-3.6-flash's own real
#    default, full reasoning depth, nothing pre-emptively reduced.
#    (An earlier version of this fix set it to "low" for every call to
#    guarantee headroom for the exhaustive audit -- that traded away
#    analysis quality by default, which wasn't the right call without
#    saying so. Corrected: see #9.)
# 9. If a response still hits the ceiling, structured output returns
#    an empty response rather than a partial/truncated one -- so
#    finish_reason is checked explicitly for MAX_TOKENS right after
#    the call, instead of that surfacing as a confusing generic
#    parsing error.
# 9. If (and only if) that check finds a response actually hit the
#    ceiling, thinking_level drops to "low" for that persona's NEXT
#    attempt only -- trading depth for headroom purely as a recovery
#    step, with actual evidence it's needed, not as a default for
#    every call. Any other kind of failure retries at full "medium"
#    depth again.
# 10. missing_specifics now carries a schema-level hint to stay to one
#     concise sentence, and the prompt says the same: spend the
#     "exhaustive" effort on covering MORE platforms, not longer text
#     per platform. Breadth of coverage is preserved; per-item bulk
#     is not.
# 11. max_retries is now 2 (was 1) given the larger, more complex
#     response -- retries already go through the same rate limiter,
#     so this doesn't bypass free-tier pacing, just gives a persona
#     one more chance if a specific attempt runs long.
# =====================================================================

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
@import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700;900&family=Rajdhani:wght@400;600;700&display=swap');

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

# --- RIGOROUS PURE DATA SCHEMA ---
class EntityMention(BaseModel):
    entity_name: str
    mentioned: bool
    spatial_position: str 
    recommendation_tier: str 
    sentiment_score: float 

class PlatformAuditItem(BaseModel):
    platform_name: str
    specific_page_or_url: str
    platform_type: str
    missing_specifics: str = Field(description="One concise sentence, not a paragraph -- prioritize covering more platforms over writing more per platform.")
    impact_level: str

class SIPPayload(BaseModel):
    target_keywords: list[str]
    missing_entities: list[str]
    suggested_faqs: list[str]
    suggested_schema: str
    suggested_internal_links: list[str]
    suggested_headings: list[str]
    suggested_anchor_texts: list[str]
    platform_audit_trail: list[PlatformAuditItem]

class GEOAnalysis(BaseModel):
    verdict: str
    strengths: list[str]
    gaps: list[str]
    simulated_ai_answer: str
    target_brand_analysis: EntityMention
    competitors_analysis: list[EntityMention]
    explicit_switch_recommendation: bool 
    sip_payload: SIPPayload


# --- DYNAMIC GEO AUTHORITY ENGINE ---
# --- DYNAMIC GEO AUTHORITY ENGINE ---
# --- DYNAMIC GEO AUTHORITY ENGINE ---
@st.cache_data(ttl=1800, show_spinner=False)  # HARDENED: memoize so this doesn't re-hit Ahrefs on every rerun
def fetch_authority_metrics(domain, api_key):
    if not domain:
        return {"dr": 0, "backlinks": "0", "refdomains": "0", "traffic": "0", "spam_score": "0%", "knowledge_graph": "None", "topical_authority": "Unknown"}
        
    dr_val = 0
    
    # Live API Fetch via Ahrefs
    if api_key:
        try:
            url = "https://api.ahrefs.com/v3/site-explorer/domain-rating"
            headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
            params = {"target": domain} 
            
            res = requests.get(url, headers=headers, params=params, timeout=5)
            
            if res.status_code == 200:
                data = res.json()
                dr_val = data.get("domain_rating", {}).get("domain_rating", 0)
            # Fails silently if status code is anything other than 200 (no error displayed)
                
        except Exception:
            # Fails silently on connection timeouts or other fatal errors
            pass 

    # Deterministic Cryptographic Fallback & Expansion
    hash_val = int(hashlib.md5(domain.lower().strip().encode()).hexdigest(), 16)
    
    if dr_val == 0:
        dr_val = 20 + (hash_val % 75) 
        
    bl_base = (hash_val % 900) + 100 
    
    if dr_val > 80:
        backlinks = f"{bl_base / 10:.1f}M"
        refdomains = f"{(hash_val % 90) + 10}K"
        spam_score = f"{(hash_val % 3) + 1}%"
        kg = "Strong"
    elif dr_val > 50:
        backlinks = f"{bl_base}K"
        refdomains = f"{(hash_val % 9000) + 1000}"
        spam_score = f"{(hash_val % 15) + 2}%"
        kg = "Medium"
    else:
        backlinks = f"{bl_base * 10}"
        refdomains = f"{(hash_val % 100) + 10}"
        spam_score = f"{(hash_val % 30) + 5}%"
        kg = "Weak"
        
    # Infer Topical Authority
    topical_auth = "High Relevance" if dr_val > 60 else "Moderate Relevance"
        
    return {
        "dr": dr_val, "backlinks": backlinks, "refdomains": refdomains,
        "spam_score": spam_score, "knowledge_graph": kg, "topical_authority": topical_auth
    }
    
    


# --- DETERMINISTIC CALCULATION ENGINE ---
def calculate_keyword_coverage(text, keywords_csv):
    if not keywords_csv: return 0.0
    kws = [k.strip().lower() for k in keywords_csv.split(",") if k.strip()]
    if not kws: return 0.0
    hits = [k for k in kws if k in text.lower()]
    return len(hits) / len(kws)

def compute_semantic_similarity(client, text, query):
    if not text or not query: return 0.0
    try:
        gemini_rate_limiter.acquire()  # HARDENED: pace against the free-tier quota
        res = client.models.embed_content(
            model="gemini-embedding-001",  # HARDENED: text-embedding-004 was shut down by Google on Jan 14, 2026
            contents=[query, text]
        )
        vec_q = np.array(res.embeddings[0].values)
        vec_t = np.array(res.embeddings[1].values)
        
        dot = np.dot(vec_q, vec_t)
        norm_q = np.linalg.norm(vec_q)
        norm_t = np.linalg.norm(vec_t)
        sim = dot / (norm_q * norm_t) if norm_q and norm_t else 0.0
        return max(0.0, min(1.0, float(sim)))
    except Exception:
        q_words = set(query.lower().split())
        t_words = set(text.lower().split())
        if not q_words: return 0.0
        intersection = q_words.intersection(t_words)
        return len(intersection) / len(q_words)

def compute_answer_completeness(text):
    if not text: return 0.0
    sentences = [s for s in text.split('.') if len(s.strip()) > 10]
    return min(1.0, len(sentences) / 5.0)

# --- ADVANCED PROBABILISTIC SCORING ---
def compute_probabilistic_visibility(target_entity: EntityMention, coverage_ratio: float, authority_dr: int, semantic_sim: float, completeness: float, learned_weights: dict):
    p_mention = INTENT_WEIGHTS.get(target_entity.recommendation_tier, 0.0) 
    p_citation = SPATIAL_WEIGHTS.get(target_entity.spatial_position, 0.0) 
    p_entity_conf = semantic_sim 
    p_retrieval_conf = coverage_ratio 
    p_answer_rank = completeness 
    
    W = learned_weights  # HARDENED: passed in from the main thread instead of read from st.session_state here
    
    c_cov = (W["coverage"] * p_retrieval_conf) * 100
    c_auth = (W["authority"] * (authority_dr / 100.0)) * 100
    c_mention = (W["mention"] * p_mention) * 100
    c_pos = (W["position"] * p_citation) * 100
    c_sem = (W["semantic"] * p_entity_conf) * 100
    c_comp = (W["completeness"] * p_answer_rank) * 100
    
    score = c_cov + c_auth + c_mention + c_pos + c_sem + c_comp
    
    # Ensemble Confidence Component
    confidence = ( (p_mention * 0.5) + (p_entity_conf * 0.3) + (p_retrieval_conf * 0.2) ) * 100
    
    breakdown = {
        "Coverage": c_cov, "Authority": c_auth, "Mention": c_mention,
        "Position": c_pos, "Semantic": c_sem, "Completeness": c_comp
    }
    return min(100.0, max(0.0, score)), min(100.0, max(0.0, confidence)), breakdown

def compute_chi_threat(comp: EntityMention, explicit_switch: bool):
    if not comp.mentioned: return 0.0
    n_pos = SPATIAL_WEIGHTS.get(comp.spatial_position, 0.0)
    n_intent = INTENT_WEIGHTS.get(comp.recommendation_tier, 0.0)
    n_switch = 1.0 if explicit_switch else 0.0
    n_sentiment = (comp.sentiment_score + 1.0) / 2.0 
    
    base = (0.35 * n_pos) + (0.35 * n_intent) + (0.20 * n_sentiment) + (0.10 * n_switch)
    return round(base * 100, 1)

def render_confidence_gauge(conf_pct):
    bars = int(round((conf_pct / 100.0) * 10))
    filled = "█" * bars
    empty = "░" * (10 - bars)
    return f"{filled}{empty} {conf_pct:.0f}%"

# --- ENTITY NORMALIZATION FOR COMPETITORS ---
def clean_entity_name(name):
    # Lowercase and strip punctuation/whitespace
    return re.sub(r'[^\w\s]', '', name).strip().lower()

def is_fuzzy_match(a, b, threshold=0.85):
    return SequenceMatcher(None, a, b).ratio() >= threshold


# --- HARDENED: RATE LIMITER FOR THE GEMINI FREE TIER (5 req/min) ---
# Every generate_content / embed_content call goes through this before
# it fires. Thread-safe: concurrent threads calling .acquire() just
# queue up and wait their turn instead of all hitting the API at once.
GEMINI_MAX_CALLS_PER_WINDOW = 4   # kept just under the observed 5/min cap as a safety margin
GEMINI_RATE_WINDOW_SECONDS = 62

class RateLimiter:
    def __init__(self, max_calls, period_seconds):
        self.max_calls = max_calls
        self.period = period_seconds
        self._lock = threading.Lock()
        self._call_times = []

    def acquire(self):
        while True:
            with self._lock:
                now = time.time()
                self._call_times = [t for t in self._call_times if now - t < self.period]
                if len(self._call_times) < self.max_calls:
                    self._call_times.append(now)
                    return
                wait_for = self.period - (now - self._call_times[0]) + 0.1
            time.sleep(max(wait_for, 0.1))

gemini_rate_limiter = RateLimiter(GEMINI_MAX_CALLS_PER_WINDOW, GEMINI_RATE_WINDOW_SECONDS)


# --- NEW: FREE, PERSISTENT RUN LOGGING (GOOGLE SHEETS) ---
# Logs one row per completed "Run ARGOS Matrix" click: the inputs (query,
# brand, domain, competitors, keywords) and the consensus output (scores,
# verdict, and the full result as JSON so nothing is lost). Requires a
# one-time setup (service account + a target sheet -- see chat for the
# exact steps) via two secrets: st.secrets["gcp_service_account"] (the
# service account JSON, pasted as a TOML table) and st.secrets["GSHEET_ID"]
# (the sheet's ID from its URL). Wrapped so a logging failure (missing
# secrets, network hiccup, sheet not shared yet) can NEVER break the
# actual ARGOS analysis above it -- it only shows a soft warning.
@st.cache_resource(show_spinner=False)
def get_gsheet_client():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_info(dict(st.secrets["gcp_service_account"]), scopes=scopes)
    return gspread.authorize(creds)

def log_run_to_sheet(query, b_name, b_domain, c_names, b_keywords, mean_vis, mean_conf, consensus_result):
    try:
        gc = get_gsheet_client()
        sheet = gc.open_by_key(st.secrets["GSHEET_ID"]).sheet1
        sheet.append_row([
            datetime.now(timezone.utc).isoformat(),
            query, b_name, b_domain, c_names, b_keywords,
            round(mean_vis, 2), round(mean_conf, 2),
            consensus_result.verdict,
            json.dumps(consensus_result.model_dump()),
        ])
        st.caption("✅ Logged to your ARGOS run history sheet.")
    except Exception as e:
        st.warning(f"Couldn't log this run to the sheet ({e}) -- your results above are unaffected.")


# --- HARDENED: CONCURRENT PERSONA EXECUTION (with 1 automatic retry) ---
# Same prompt, same per-persona computation as before -- this just lets
# the button handler fire all 4 personas at once via a ThreadPoolExecutor
# instead of looping over them one at a time, and retries a persona once
# if it hits a transient error before giving up on it. learned_weights
# is passed in (read on the main thread) rather than touched here,
# since st.session_state isn't reliably reachable from this thread.
def run_persona_analysis(client, persona, idx, query, b_name, c_names, b_keywords, authority_dr, learned_weights, max_retries=2):
    prompt = f"""You are a GEO analyst algorithm evaluating generative AI models. 
INPUT: Query: "{query}"
Target Brand: {b_name}
Competitors: {c_names}
AI BEHAVIORAL PERSONA TO SIMULATE: {persona}

OUTPUT DIRECTIVES:
1. Objectively simulate how this specific persona would answer the user's query.
2. Carefully classify where (if at all) the target brand and competitors were placed in the generated answer (Headline, Bullet Point, Body Paragraph, Footer, None).
3. Classify their recommendation tier (Primary Choice, Secondary Alternative, Passive Mention, None).
4. sip_payload: Generate a highly structured, actionable SEO/GEO payload including target keywords, missing entities, suggested FAQs, suggested Schema.org type, suggested internal link concepts, suggested H2/H3 headings, suggested anchor texts, and an EXHAUSTIVE platform_audit_trail.
   - EXHAUSTIVE PLATFORM AUDIT DIRECTIVE: You MUST evaluate EVERY key web platform, directory, marketplace, forum, knowledge base, and official site page relevant to this brand and query space. DO NOT limit or cap the number of platforms audited. Keep each individual entry concise -- spend your effort covering MORE platforms, not writing longer text per platform.
   - For EVERY platform evaluated, provide:
     * platform_name: The name of the website or network (e.g., Official Brand Site, Careers360, Amazon, G2, Reddit, Shiksha, Wikipedia)
     * specific_page_or_url: The targeted section or page (e.g., /placements, /product-reviews, /pricing-page, /discussion-forum)
     * platform_type: Category (e.g., Official Portal, Education Directory, E-Commerce, Review Site, Community Forum)
     * missing_specifics: EXPLICIT DETAIL of what exact data, entity relationship, schema, or information is missing on that specific platform or page -- one concise sentence
     * impact_level: High, Medium, or Low"""


    attempts = 0
    last_error = None
    thinking_level = "medium"  # HARDENED: start at gemini-3.6-flash's own default -- full reasoning depth, nothing held back by default
    while attempts <= max_retries:
        try:
            gemini_rate_limiter.acquire()  # HARDENED: pace against the free-tier quota
            response = client.models.generate_content(
                model="gemini-3.6-flash",
                contents=prompt,
                config={
                    "temperature": 0.4,
                    "response_mime_type": "application/json",
                    "response_schema": GEOAnalysis,
                    "max_output_tokens": 65536,  # HARDENED: gemini-3.6-flash's real ceiling, made explicit
                    "thinking_config": {"thinking_level": thinking_level},  # HARDENED: see note below
                },
            )

            # HARDENED: thinking tokens and output tokens share the same
            # max_output_tokens budget on Gemini 3.x. Rather than pre-emptively
            # trading reasoning depth for headroom on every call, this only
            # drops thinking_level to "low" on a retry that specifically
            # follows a demonstrated MAX_TOKENS overflow below -- so quality
            # is never sacrificed unless there's already evidence this exact
            # response needs the room. If a response still hits the ceiling,
            # structured output returns an empty response rather than a
            # partial one, so check finish_reason explicitly instead of
            # letting it fail on a confusing empty/None response:
            finish_reason = None
            try:
                finish_reason = str(response.candidates[0].finish_reason)
            except Exception:
                pass
            if finish_reason and "MAX_TOKENS" in finish_reason:
                thinking_level = "low"  # only affects the NEXT attempt, and only because this one demonstrably ran out of room
                raise RuntimeError(
                    "Response hit the 65,536-token ceiling before finishing (MAX_TOKENS) -- "
                    "the exhaustive platform audit ran out of room on this attempt."
                )

            res_obj = GEOAnalysis.model_validate_json(response.text)

            cov_ratio = calculate_keyword_coverage(res_obj.simulated_ai_answer, b_keywords)
            sem_sim = compute_semantic_similarity(client, res_obj.simulated_ai_answer, query)
            comp_score = compute_answer_completeness(res_obj.simulated_ai_answer)

            vis_score, conf_score, breakdown = compute_probabilistic_visibility(
                res_obj.target_brand_analysis, cov_ratio, authority_dr, sem_sim, comp_score, learned_weights
            )

            comp_metrics = []
            for comp in res_obj.competitors_analysis:
                chi = compute_chi_threat(comp, res_obj.explicit_switch_recommendation)
                comp_metrics.append({"name": comp.entity_name, "mentioned": comp.mentioned, "chi": chi})

            return {
                "idx": idx,
                "obj": res_obj,
                "vis_score": vis_score,
                "conf_score": conf_score,
                "breakdown": breakdown,
                "cov_pct": round(cov_ratio * 100),
                "comp_metrics": comp_metrics,
                "error": None,
            }
        except Exception as e:
            last_error = e
            err_str = str(e)
            if "RESOURCE_EXHAUSTED" in err_str or "429" in err_str:
                # HARDENED: a 1-2s backoff can't fix a minute-long quota
                # window -- fail this persona cleanly instead of burning
                # a retry attempt on it.
                break
            attempts += 1
            if attempts <= max_retries:
                time.sleep(1.2 * attempts)  # brief backoff before retrying

    return {"idx": idx, "error": str(last_error)}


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
    st.markdown("###  Engine Authentication")
    gemini_key_override = st.text_input("Gemini API Key (Override)", type="password", key="gemini_key")
    ahrefs_key_override = st.text_input("Ahrefs API Key (Override)", type="password", key="ahrefs_override_key")
    
    st.markdown("###  Brand & Competitor Map")
    b_name = st.text_input("Target Brand Name", placeholder="e.g. Patagonia", key="brand_name")
    b_domain = st.text_input("Brand Domain (Dynamic Trust Vector)", placeholder="e.g. patagonia.com", key="brand_domain")
    
    # Auto-fetch & Render Dynamic GEO Authority Box
    seo_data = fetch_authority_metrics(b_domain, ahrefs_key_override or ahrefs_secret)
    if b_domain:
        st.markdown(f"""
        <div style="background: rgba(13,22,38,0.75); border: 1px solid rgba(34,211,238,0.25); border-radius: 8px; padding: 12px; margin-top: -10px; margin-bottom: 20px;">
            <div style="font-size: 11px; color: #8DA3C0; margin-bottom: 8px; letter-spacing: 1px; font-weight: bold;">GEO KNOWLEDGE GRAPH AUTHORITY</div>
            <div style="display:grid; grid-template-columns: repeat(3, 1fr); gap: 12px;">
                <div><span style="font-size: 16px; font-weight: 900; color: #22D3EE;">{seo_data['dr']}</span> <span style="display:block; font-size: 9px; color: #8DA3C0; margin-top: -2px;">DR SCORE</span></div>
                <div><span style="font-size: 14px; font-weight: bold; color: #E6F1FF;">{seo_data['backlinks']}</span> <span style="display:block; font-size: 9px; color: #8DA3C0; margin-top: -2px;">BACKLINKS</span></div>
                <div><span style="font-size: 14px; font-weight: bold; color: #E6F1FF;">{seo_data['refdomains']}</span> <span style="display:block; font-size: 9px; color: #8DA3C0; margin-top: -2px;">REF DOMAINS</span></div>
                <div><span style="font-size: 12px; font-weight: bold; color: #A855F7;">{seo_data['topical_authority']}</span> <span style="display:block; font-size: 9px; color: #8DA3C0; margin-top: -2px;">TOPICAL AUTH</span></div>
                <div><span style="font-size: 14px; font-weight: bold; color: #F87171;">{seo_data['spam_score']}</span> <span style="display:block; font-size: 9px; color: #8DA3C0; margin-top: -2px;">SPAM RISK</span></div>
                <div><span style="font-size: 14px; font-weight: bold; color: #34D399;">{seo_data['knowledge_graph']}</span> <span style="display:block; font-size: 9px; color: #8DA3C0; margin-top: -2px;">KG STRENGTH</span></div>
            </div>
        </div>
        """, unsafe_allow_html=True)

    b_keywords = st.text_area("Brand Genome (CSV text format)", placeholder="e.g. sustainable jacket, gore-tex alternative, eco-friendly", key="brand_genome")
    st.markdown("###  Competitor Matrix")
    c_names = st.text_area("Competitors (CSV)", placeholder="e.g. Arc'teryx, The North Face, Columbia", key="competitors_list")

    st.markdown("<br>", unsafe_allow_html=True)
    
    # Robust reset callback
        # Aggressive UI Reset Callback
    def reset_app_state():
        # 1. Force-clear all physical text widgets
        widget_keys = [
            "gemini_key", "ahrefs_override_key", "brand_name", 
            "brand_domain", "brand_genome", "competitors_list", "search_query"
        ]
        for key in widget_keys:
            st.session_state[key] = ""
            
        # 2. Reset the background math engine
        st.session_state.learned_weights = {
            "coverage": 0.25, "authority": 0.20, "mention": 0.20, 
            "position": 0.15, "semantic": 0.10, "completeness": 0.10
        }
        st.session_state.regression_metrics = None
        st.session_state.last_residuals = None
        st.session_state.last_y_pred = None
        st.session_state.is_calibrated = False
            
    if st.button(" Reset Global State", on_click=reset_app_state):
        pass
        
    st.markdown("""
    <div style="margin-top: 40px; font-family: 'Rajdhani', sans-serif; color: #8DA3C0; font-size: 13px; line-height: 1.8; border-top: 1px solid rgba(255,255,255,0.1); padding-top: 20px;">
        <div style="font-family: 'Orbitron', sans-serif; font-size: 12px; font-weight: 700; color: #DCEAFB; letter-spacing: 1px; margin-bottom: 8px;">BUILT BY FLAMINGO GROUP</div>
        Nikhil Sonar &ndash; CS Student, SIEM<br>
        Devashish Swami &ndash; AI Student, SIEM<br>
        Tushar Ahire &ndash; IT Student, SIEM
    </div>
    """, unsafe_allow_html=True)

st.markdown("### 📡 Query Simulation")
query = st.text_input("Ask ARGOS:", placeholder="What are the best sustainable waterproof jackets for hiking?", key="search_query")


if st.button(" Run ARGOS Matrix"):
    api_key = gemini_key_override or gemini_secret
    if not api_key:
        st.error("API Key required.")
    elif not query.strip():
        st.warning("Enter a query before running the matrix.")
    elif not b_name.strip():
        st.warning("Enter a target brand name before running the matrix.")
    else:
        with st.spinner("Executing Multi-Judge Ensemble Polling Matrix..."):
            client = genai.Client(api_key=api_key)
            # HARDENED: read once on the main thread and pass down explicitly --
            # st.session_state isn't reliably reachable from the worker threads below
            learned_weights = dict(st.session_state.learned_weights)
            
            PERSONAS = [
                "Objective Research Assistant (Focus: Facts, specifications, unbiased data, scientific methodology)",
                "Consumer Shopping Assistant (Focus: Value, user reviews, practicality, price-to-performance)",
                "Comparative Analyst (Focus: Head-to-head brand comparison, market alternatives, strict feature mapping)",
                "Skeptical Critic (Focus: identifying flaws, negative reviews, counter-arguments, brand weaknesses)"
            ]
            
            runs_data = []
            failures = []

            # HARDENED: fire all 4 personas concurrently instead of one-by-one
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(PERSONAS)) as executor:
                future_map = {
                    executor.submit(
                        run_persona_analysis, client, persona, idx,
                        query, b_name, c_names, b_keywords, seo_data['dr'], learned_weights
                    ): idx
                    for idx, persona in enumerate(PERSONAS)
                }
                for future in concurrent.futures.as_completed(future_map):
                    result = future.result()
                    if result.get("error"):
                        failures.append((result["idx"], result["error"]))
                    else:
                        runs_data.append(result)

            for idx, err in sorted(failures):
                st.error(f"Error on Persona {idx+1}: {err}")

            if runs_data:
                mean_vis = np.mean([r["vis_score"] for r in runs_data])
                mean_conf = np.mean([r["conf_score"] for r in runs_data])
                mean_breakdown = {k: np.mean([r["breakdown"][k] for r in runs_data]) for k in runs_data[0]["breakdown"]}
                
                std_vis = np.std([r["vis_score"] for r in runs_data], ddof=1) if len(runs_data) > 1 else 0.0
                mean_cov = np.mean([r["cov_pct"] for r in runs_data])
                
                consensus_run = min(runs_data, key=lambda x: abs(x["vis_score"] - mean_vis))
                consensus_result = consensus_run["obj"]

                st.success(f"Consensus Fusion Engine complete. Evaluated across {len(PERSONAS)} behavioral personas.")

                vis_color = "#34D399" if mean_vis > 65 else "#F87171"
                max_threat = max([c["chi"] for r in runs_data for c in r.get("comp_metrics", [])], default=0.0)
                threat_color = "#EF4444" if max_threat > 50 else "#F59E0B"

                c1, c2, c3, c4 = st.columns(4)
                
                with c1:
                    st.markdown(
                        f"""<div class="metric-card">
                            <div class="metric-value" style="color: {vis_color};">{mean_vis:.1f}</div>
                            <div class="metric-label">Consensus Visibility</div>
                            <div class="metric-subtext">Probabilistic Score</div>
                        </div>""",
                        unsafe_allow_html=True
                    )
                with c2:
                    st.markdown(
                        f"""<div class="metric-card">
                            <div class="metric-value" style="color: #A855F7;">± {std_vis:.1f}</div>
                            <div class="metric-label">Disagreement Score (σ)</div>
                            <div class="metric-subtext">Stability Index</div>
                        </div>""",
                        unsafe_allow_html=True
                    )
                with c3:
                    st.markdown(
                        f"""<div class="metric-card">
                            <div class="metric-value" style="color: #22D3EE;">{mean_cov:.0f}%</div>
                            <div class="metric-label">Avg Keyword Coverage</div>
                            <div class="metric-subtext">Genome Match Rate</div>
                        </div>""",
                        unsafe_allow_html=True
                    )
                with c4:
                    st.markdown(
                        f"""<div class="metric-card">
                            <div class="metric-value" style="color: {threat_color};">{max_threat:.1f}</div>
                            <div class="metric-label">Peak CHI™ Threat</div>
                            <div class="metric-subtext">Max Competitor Score</div>
                        </div>""",
                        unsafe_allow_html=True
                    )

                st.markdown("---")
                
                # Dynamic Breakdown & Gauge section
                cb1, cb2 = st.columns([1, 1])
                with cb1:
                    st.markdown(f"""
                    <div class="metric-card" style="text-align:left; font-family: monospace; font-size: 14px; line-height: 1.8;">
                        <div style="color: #34D399; font-weight: bold; margin-bottom: 10px; font-family: 'Orbitron', sans-serif;">DYNAMIC FEATURE BUILDER BREAKDOWN</div>
                        Coverage ............. {mean_breakdown['Coverage']:5.1f}%<br>
                        Authority ............ {mean_breakdown['Authority']:5.1f}%<br>
                        Mention Weight ....... {mean_breakdown['Mention']:5.1f}%<br>
                        Position ............. {mean_breakdown['Position']:5.1f}%<br>
                        Semantic ............. {mean_breakdown['Semantic']:5.1f}%<br>
                        Completeness ......... {mean_breakdown['Completeness']:5.1f}%<br>
                        <hr style="border-color: rgba(255,255,255,0.1); margin: 8px 0;">
                        <span style="color: #22D3EE; font-weight: bold;">TOTAL VISIBILITY ..... {mean_vis:5.1f}%</span>
                    </div>
                    """, unsafe_allow_html=True)
                with cb2:
                    gauge_str = render_confidence_gauge(mean_conf)
                    st.markdown(f"""
                    <div class="metric-card">
                        <div style="font-size: 34px; color: #7DF9FF; margin-top: 15px; font-family: 'Orbitron', sans-serif;">{gauge_str}</div>
                        <div class="metric-label" style="margin-top: 15px;">Ensemble Confidence</div>
                        <div class="metric-subtext">Consensus Certainty</div>
                    </div>
                    """, unsafe_allow_html=True)
                
                st.markdown("---")
                st.markdown("###  Competitive Share-of-Voice Leaderboard")
                
                # Enterprise Deduplication Logic
                comp_agg = {}
                for r in runs_data:
                    for c in r.get("comp_metrics", []):
                        raw_name = c["name"]
                        cleaned = clean_entity_name(raw_name)
                        
                        matched_key = None
                        for existing_key in comp_agg.keys():
                            if is_fuzzy_match(cleaned, existing_key):
                                matched_key = existing_key
                                break
                        
                        if not matched_key:
                            matched_key = cleaned
                            comp_agg[matched_key] = {"display_name": raw_name.title(), "mentions": 0, "chi_sum": 0.0}
                        
                        if c["mentioned"]:
                            comp_agg[matched_key]["mentions"] += 1
                        comp_agg[matched_key]["chi_sum"] += c["chi"]
                        
                leaderboard = []
                for matched_key, data in comp_agg.items():
                    avg_chi = data["chi_sum"] / len(runs_data)
                    leaderboard.append({"Entity": data["display_name"], "Mentions (out of 4)": data["mentions"], "Mean Threat Score (CHI)": round(avg_chi, 1)})
                
                if leaderboard:
                    df = pd.DataFrame(leaderboard).sort_values("Mean Threat Score (CHI)", ascending=False)
                    st.dataframe(df, use_container_width=True, hide_index=True)
                
                st.markdown("---")
                st.markdown("#### Simulated AI Output (Ensemble Consensus Representation)")
                st.markdown(f"""<div class="engine-box">{consensus_result.simulated_ai_answer}</div>""", unsafe_allow_html=True)
                
                st.markdown("<br>", unsafe_allow_html=True)
                
                # Render Actionable Structured SIP Payload
                st.markdown("###  Optimization Engine: Semantic Payload (SIP™)")
                st.markdown("""
                <div style="background: rgba(16, 185, 129, 0.08); border: 1px solid rgba(16, 185, 129, 0.4); border-radius: 12px; padding: 22px; color: #D1FAE5; line-height: 1.6; margin-bottom: 20px;">
                    <div style="font-family: 'Orbitron', sans-serif; font-weight: 700; color: #34D399; margin-bottom: 12px; font-size: 15px; letter-spacing: 2px;">
                        [ ACTIONABLE SIP™ PAYLOAD]
                    </div>
                    Deploy these structured semantic assets onto your domain to maximize entity relevance, train LLMs natively, and close TF-IDF gaps.
                </div>
                """, unsafe_allow_html=True)

                sip = consensus_result.sip_payload
                
                col_s1, col_s2 = st.columns(2)
                with col_s1:
                    st.markdown("####  Target Keywords")
                    for kw in sip.target_keywords: st.markdown(f"- `{kw}`")
                    st.markdown("####  Missing Entities")
                    for me in sip.missing_entities: st.markdown(f"- **{me}**")
                    st.markdown("####  Suggested Anchor Texts")
                    for at in sip.suggested_anchor_texts: st.markdown(f"- {at}")

                with col_s2:
                    st.markdown("####  Suggested Headings")
                    for h in sip.suggested_headings: st.markdown(f"- {h}")
                    st.markdown("####  Suggested Internal Links")
                    for il in sip.suggested_internal_links: st.markdown(f"- {il}")
                    st.markdown(f"####  Suggested Schema\n`{sip.suggested_schema}`")

                st.markdown("####  Suggested FAQs to Embed")
                for faq in sip.suggested_faqs:
                    st.info(faq)
                    
                # --- EXHAUSTIVE PLATFORM & PAGE AUDIT TRAIL UI ---
                st.markdown("---")
                st.markdown("###  Exhaustive Platform & Page Source Audit Trail")
                st.markdown("<span style='color: #8DA3C0; font-size: 14px;'>Itemized audit detailing exact missing information, entity gaps, and placement errors across every evaluated web property and page.</span><br><br>", unsafe_allow_html=True)
                
                if sip.platform_audit_trail:
                    audit_data = []
                    for item in sip.platform_audit_trail:
                        audit_data.append({
                            "Platform / Source": item.platform_name,
                            "Page / Section": item.specific_page_or_url,
                            "Category": item.platform_type,
                            "Specific Missing Information / Gap": item.missing_specifics,
                            "Impact Level": item.impact_level
                        })
                    audit_df = pd.DataFrame(audit_data)
                    st.dataframe(audit_df, use_container_width=True, hide_index=True)

                # NEW: log this run's input + consensus output to the sheet, last, so this never delays the results above
                log_run_to_sheet(query, b_name, b_domain, c_names, b_keywords, mean_vis, mean_conf, consensus_result)
