import time

import streamlit as st

from analyzer import TRACKS, AnalysisError, analyze
from logger import log_session
from parser import CVError, extract_cv_text
from payments import PaymentError, create_payment_link, fetch_payment_link_status

MIN_JD_CHARS = 100
MAX_JD_CHARS = 6000
COOLDOWN_SECONDS = 30
MAX_RUNS_PER_SESSION = 5

st.set_page_config(page_title="Career Readiness Report", layout="centered")
st.title("Career Readiness Report")
st.caption("Upload your resume, paste a job description, get a skill-gap roadmap.")

cv_file = st.file_uploader("Resume (text PDF, up to 2 MB)", type=["pdf"])
track = st.selectbox("Target domain / track", TRACKS, index=0)
jd_text = st.text_area("Target job description", height=220, max_chars=MAX_JD_CHARS)
consent = st.checkbox(
    "I understand my resume text is sent to Google's Gemini API on its free tier, "
    "where Google may use it to improve its products. My resume is not stored. This app saves only "
    "the job description and my report for its owner to review."
)
st.caption("Tip: remove your phone number and address from the PDF before uploading.")

st.session_state.setdefault("runs", 0)
st.session_state.setdefault("last_run", 0.0)
st.session_state.setdefault("payment_verified", False)
st.session_state.setdefault("paid_link_id", "")
st.session_state.setdefault("pending_link_id", "")
st.session_state.setdefault("pending_link_url", "")


def _get_return_base_url() -> str:
    app_url = st.secrets.get("APP_URL", "")
    if app_url:
        return str(app_url)
    try:
        return st.context.url or ""
    except Exception:
        return ""


def _verify_and_unlock(client_id: str, client_secret: str, link_id: str) -> str | None:
    """Verify link_id with Cashfree Sandbox; unlock session if PAID, else return status."""
    status = fetch_payment_link_status(client_id, client_secret, link_id)
    if status == "PAID":
        st.session_state.payment_verified = True
        st.session_state.paid_link_id = link_id
        st.session_state.pending_link_id = ""
        st.session_state.pending_link_url = ""
        if "cf_link_id" in st.query_params:
            del st.query_params["cf_link_id"]
        return None
    st.session_state.pending_link_id = link_id
    return status


cf_client_id = st.secrets.get("CASHFREE_CLIENT_ID", "")
cf_client_secret = st.secrets.get("CASHFREE_CLIENT_SECRET", "")

returned_link_id = st.query_params.get("cf_link_id", "")
if returned_link_id and not st.session_state.payment_verified and cf_client_id and cf_client_secret:
    try:
        _verify_and_unlock(cf_client_id, cf_client_secret, returned_link_id)
    except PaymentError as exc:
        st.error(str(exc))

with st.container(border=True):
    if st.session_state.payment_verified:
        st.success(
            f"Cashfree test payment verified (₹1 INR, Link ID: {st.session_state.paid_link_id}). "
            "Analysis is unlocked for this session."
        )
    elif not cf_client_id or not cf_client_secret:
        st.warning(
            "Cashfree Sandbox credentials are not configured. Add `CASHFREE_CLIENT_ID` and "
            "`CASHFREE_CLIENT_SECRET` to `.streamlit/secrets.toml` to enable test payments."
        )
    else:
        st.info("Sandbox payment gate: Complete a ₹1 INR test payment via Cashfree Sandbox to unlock analysis.")
        if st.button("Pay ₹1 (Cashfree Test)", key="cf_create_link"):
            try:
                link = create_payment_link(
                    cf_client_id,
                    cf_client_secret,
                    return_base_url=_get_return_base_url(),
                )
                st.session_state.pending_link_id = link["link_id"]
                st.session_state.pending_link_url = link["link_url"]
            except PaymentError as exc:
                st.error(str(exc))

        if st.session_state.pending_link_id or st.session_state.pending_link_url:
            with st.container(horizontal=True):
                if st.session_state.pending_link_url:
                    st.link_button("Open Cashfree Test Checkout", st.session_state.pending_link_url)
                if st.session_state.pending_link_id and st.button("Verify Payment", key="cf_verify_payment"):
                    try:
                        pending_status = _verify_and_unlock(
                            cf_client_id,
                            cf_client_secret,
                            st.session_state.pending_link_id,
                        )
                        if pending_status is None:
                            st.rerun()
                        else:
                            st.warning(f"Payment status is '{pending_status}'. Finish checkout and verify again.")
                    except PaymentError as exc:
                        st.error(str(exc))


def render(report) -> None:
    st.subheader(report.job_title)
    if not report.requirements:
        st.warning(report.summary)
        return

    st.metric("Match score", f"{report.match_score} / 100")
    st.progress(report.match_score / 100)
    st.caption(
        "How the score works: each must-have requirement counts 2 points and each "
        "nice-to-have counts 1. Met earns full points, partial earns half, missing earns none."
    )
    st.write(report.summary)

    st.markdown("**Requirement by requirement**")
    st.table(
        [
            {
                "Requirement": r.skill,
                "Type": r.category,
                "Importance": r.importance,
                "Status": r.status,
                "Evidence in your resume": r.evidence or "-",
            }
            for r in report.requirements
        ]
    )

    if report.roadmap:
        priority_order = {"high": 0, "medium": 1, "low": 2}
        sorted_roadmap = sorted(report.roadmap, key=lambda item: priority_order.get(item.priority, 3))
        st.markdown("**Learning roadmap**")
        st.table([item.model_dump() for item in sorted_roadmap])
        st.caption("Course suggestions are AI-generated. Search the platform to confirm they exist.")

    if report.resume_tips:
        st.markdown("**Suggested resume improvements**")
        for tip in report.resume_tips:
            st.markdown(f"- {tip}")

    if report.interview_questions:
        st.markdown("**Likely interview questions**")
        for idx, question in enumerate(report.interview_questions, start=1):
            st.markdown(f"{idx}. {question}")

    st.download_button("Download report (JSON)", report.model_dump_json(indent=2), "report.json")


if st.button(
    "Analyze Profile",
    type="primary",
    disabled=not (consent and st.session_state.payment_verified),
):
    if not consent:
        st.warning("Please confirm the consent checkbox first.")
        st.stop()
    if not st.session_state.payment_verified:
        st.warning("Please complete the Cashfree test payment first.")
        st.stop()
    if track not in TRACKS:
        st.error("Invalid target domain selection.")
        st.stop()
    wait = COOLDOWN_SECONDS - (time.time() - st.session_state.last_run)
    if cv_file is None:
        st.warning("Please upload your resume.")
        st.stop()
    if len(jd_text.strip()) < MIN_JD_CHARS:
        st.warning("Please paste the full job description.")
        st.stop()
    if st.session_state.runs >= MAX_RUNS_PER_SESSION:
        st.warning("You have reached the limit for this session.")
        st.stop()
    if wait > 0:
        st.warning(f"Please wait {int(wait) + 1} seconds before the next analysis.")
        st.stop()

    model = st.secrets.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    try:
        cv_text = extract_cv_text(cv_file.getvalue())
        with st.spinner("Analyzing your profile..."):
            report = analyze(cv_text, jd_text.strip(), st.secrets["GEMINI_API_KEY"], model, track=track)
    except (CVError, AnalysisError) as exc:
        st.error(str(exc))
        st.stop()
    except Exception as exc:
        code = getattr(exc, "code", getattr(exc, "status_code", None))
        if code == 429:
            st.error("Today's free AI quota is used up. Please try again tomorrow.")
        else:
            st.error("The AI service is unavailable right now. Please try again shortly.")
        st.stop()

    st.session_state.runs += 1
    st.session_state.last_run = time.time()
    render(report)
    log_session(report, model, jd_text.strip())
