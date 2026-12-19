"""CompanyLens — public, no-key company research interface."""
import html
import streamlit as st

from research import FIELDS, MISSING, ResearchError, research

st.set_page_config(page_title="CompanyLens | Website research", page_icon="🔎", layout="centered", initial_sidebar_state="collapsed")
st.markdown("""
<style>
    .block-container {max-width: 990px; padding-top: 2.1rem; padding-bottom: 3rem;}
    [data-testid="stHeader"] {background: transparent;}
    .brand {display:flex;align-items:center;gap:.85rem;margin-bottom:2.5rem;}
    .brand-mark {width:42px;height:42px;border-radius:12px;background:#146854;color:white;display:grid;place-items:center;font-size:24px;font-weight:800;}
    .brand-name {font-size:1.18rem;font-weight:800;letter-spacing:-.035em;line-height:1.2;}
    .brand-tag {font-size:.77rem;color:#5b746e;margin-top:.25rem;}
    .hero h1 {font-size:clamp(2rem,5vw,3.35rem);font-weight:760;letter-spacing:-.06em;line-height:1.1;margin:0 0 .75rem;}
    .hero p {font-size:1.02rem;line-height:1.6;color:#63746e;max-width:670px;margin-bottom:1.5rem;}
    .section-kicker {font-size:.78rem;font-weight:700;letter-spacing:.09em;text-transform:uppercase;color:#24765f;margin-bottom:.4rem;}
    .summary-body {white-space:normal;line-height:1.8;font-size:1.01rem;}
    .summary-body p {margin:0 0 1.1rem;overflow-wrap:anywhere;}
    .fact-label {font-size:.75rem;font-weight:650;color:#62746d;margin-bottom:.3rem;}
    .fact-value {font-weight:650;line-height:1.45;overflow-wrap:anywhere;}
    .fact-missing {color:#87948f;font-weight:400;font-size:.9rem;}
    div[data-testid="stForm"] {border:1px solid #d9e4df;border-radius:17px;padding:1.15rem;background:rgba(20,104,84,.025);}
    div[data-testid="stVerticalBlockBorderWrapper"] {border-radius:13px;}
    [data-testid="stTextInput"] input {font-size:1rem;}
    [data-testid="stButton"] button, [data-testid="stFormSubmitButton"] button {border-radius:9px;font-weight:650;min-height:44px;}
    [data-testid="stExpander"] details {border-radius:12px;}
    .footnote {font-size:.82rem;color:#71827b;line-height:1.5;margin-top:2rem;}
    @media (prefers-color-scheme: dark) {
        .brand-tag,.hero p,.fact-label,.footnote {color:#98b1a8;}
        .fact-missing {color:#99aba5;}
        div[data-testid="stForm"] {border-color:#43574f;}
    }
</style>
<div class="brand"><div class="brand-mark" aria-hidden="true">◎</div>
<div><div class="brand-name">CompanyLens</div><div class="brand-tag">Public company intelligence · v1.1</div></div></div>
<div class="hero"><div class="section-kicker">Website research</div><h1>Understand the company<br>behind any website.</h1>
<p>Enter a public business URL to discover what the company does, who leads it, when it was founded, how to contact it, and its published customer rating.</p></div>
""", unsafe_allow_html=True)

with st.form("website_form", clear_on_submit=False):
    url = st.text_input("Company website URL", placeholder="https://example.com", max_chars=1000)
    submit = st.form_submit_button("Analyze website", type="primary", use_container_width=True)

st.caption("Free to use · Fresh online research · No account or saved company history")

if not submit:
    st.divider()
    st.subheader("What you can discover")
    for col, title, description in zip(st.columns(3),
        ("Company profile", "People & dates", "Contacts & reputation"),
        ("Company identity, ownership and business activities.", "Founders, co-founders, CEO and establishment date.", "Published phone numbers, email, addresses and rating sources.")):
        with col:
            with st.container(border=True):
                st.markdown(f"**{title}**")
                st.caption(description)
    st.info("Only publicly accessible information is used. Exact dates, names and review ratings are not always disclosed.")
else:
    placeholder = st.empty()
    try:
        with st.spinner("Researching…"):
            report = research(url, progress=lambda message: placeholder.info(message))
        placeholder.empty()
    except ResearchError as exc:
        placeholder.empty()
        st.error(str(exc))
        st.stop()
    except Exception:
        placeholder.empty()
        st.error("The research request could not be completed. Please check the URL or try again later.")
        st.stop()

    st.divider()
    found = sum(bool(report.facts[key]) for key in FIELDS)
    name = report.display("Company name")
    if name == MISSING:
        name = report.site_label or report.resolved or report.submitted
    st.markdown('<div class="section-kicker">Research results</div>', unsafe_allow_html=True)
    st.markdown(f"<h2>{html.escape(name)}</h2>", unsafe_allow_html=True)
    st.text(report.resolved or report.submitted)
    stats = st.columns(3)
    stats[0].metric("Fields reported", f"{found}/{len(FIELDS)}")
    stats[1].metric("Sources read", len(report.pages))
    stats[2].metric("Search leads", len(report.leads))
    st.caption("Research time: " + report.at + " · Reported facts are not a verification of legal ownership.")
    for notice in report.notices:
        st.warning(notice)

    st.subheader("Company overview")
    summary = report.summary()
    paragraphs = "".join("<p>" + html.escape(part) + "</p>" for part in summary.split("\n\n"))
    with st.container(border=True):
        st.markdown('<div class="summary-body">' + paragraphs + "</div>", unsafe_allow_html=True)
        with st.expander("Copy overview"):
            st.code(summary, language=None, wrap_lines=True)

    st.subheader("Company details")
    keys = [k for k in FIELDS if k not in ("Company name", "Business activities")]
    for offset in range(0, len(keys), 2):
        for col, key in zip(st.columns(2), keys[offset:offset+2]):
            with col:
                with st.container(border=True):
                    value = report.display(key)
                    css = "fact-missing" if value == MISSING else "fact-value"
                    st.markdown(f'<div class="fact-label">{html.escape(key)}</div><div class="{css}">{html.escape(value)}</div>', unsafe_allow_html=True)
                    if report.facts[key]:
                        st.caption("See evidence below.")
    st.subheader("Evidence & sources")
    st.caption("Each reported fact is linked to the page it came from. Open the evidence to check its context, especially conflicting entries.")
    for key in FIELDS:
        if not report.facts[key]:
            continue
        with st.expander(key):
            for number, e in enumerate(report.facts[key], 1):
                st.text(e.value)
                st.caption(e.kind)
                st.text(e.excerpt)
                st.link_button(f"Open {key.lower()} source {number}", e.url)
    if report.pages:
        with st.expander(f"All accessible sources ({len(report.pages)})"):
            for i, (link, role) in enumerate(report.pages.items(), 1):
                st.caption(role)
                st.link_button(f"Open page {i}", link)
    if report.leads:
        with st.expander("Additional search leads (not verified facts)"):
            st.caption("These search results may help you research further. Snippets are not used as confirmed company facts.")
            for i, lead in enumerate(report.leads, 1):
                st.text(lead["title"])
                if lead["snippet"]:
                    st.text(lead["snippet"])
                st.link_button(f"Open result {i}", lead["url"])

st.markdown('<div class="footnote">CompanyLens reads public online sources at the time of each request. Information is not permanently stored by the application. Hosting and search providers may retain operational logs. No guaranteed access to restricted or private websites.</div>', unsafe_allow_html=True)
