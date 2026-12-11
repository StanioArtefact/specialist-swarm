"""
Job Search Swarm: local MVP interface (Streamlit).

Run:  uv run streamlit run app/streamlit_app.py

Five steps: criteria, CV (consent + anonymization + validation), search,
applications (review gate), tracking. All human decision points are enforced
by `app.pipeline.Pipeline`; this file only displays and collects.

All personal files live under JOB_SWARM_HOME (default: current directory):
.vault/, criteria.json, suivi.csv. They are git-ignored.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

import tools.vault as vault_mod  # noqa: E402
from app.backends import DEMO_POSTINGS, SAMPLE_RAW_CV, BackendError, FakeBackend, ManagedBackend  # noqa: E402
from app.pipeline import Pipeline, PipelineError  # noqa: E402
from tools.config import CONTRACT_TYPES, JOBSPY_WARNING, SENIORITY_LEVELS, ConfigError, Criteria  # noqa: E402
from tools.pii_check import PIIDetected  # noqa: E402
from tools.review_gate import ReviewError, format_changes_table, open_blocking  # noqa: E402
from tools.tracker import Tracker  # noqa: E402
from tools.vault import ConsentRequired, VaultError  # noqa: E402

HOME = Path(os.environ.get("JOB_SWARM_HOME") or Path.cwd())
load_dotenv(HOME / ".env")  # API keys; never committed
CONSENT_TEXT = (
    "I authorize the analysis (parsing) of my CV. It is stored encrypted on this computer; "
    "my name, email, phone, address and profile links are replaced by placeholders before "
    "anything is sent to an AI service."
)


def split(text: str) -> list[str]:
    return [p.strip() for p in text.split(",") if p.strip()]


def get_vault():
    return vault_mod.Vault(HOME / ".vault", key_provider=vault_mod.keyring_key_provider)


def load_sample() -> None:
    """Callback: runs before the widgets are drawn, so it may set their values."""
    st.session_state["cv_text"] = SAMPLE_RAW_CV
    st.session_state["cv_name"] = "Jane Doe"


st.set_page_config(page_title="Job Search Swarm", layout="wide")
S = st.session_state
S.setdefault("criteria", None)
S.setdefault("pipe", None)
S.setdefault("anonymized", None)
S.setdefault("deliverables", {})

# ---------------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("Job Search Swarm")
    mode = st.radio("Mode", ["Demo", "Live"], help="Demo uses fictional data and makes no API call.")
    if mode == "Demo":
        st.warning("DEMO: fictional postings and simulated agents. Nothing is sent anywhere.")
    else:
        st.info("LIVE: needs ANTHROPIC_API_KEY, .coordinator_id, .environment_id and job API keys in .env.")
    st.caption("This tool never sends an application. You review, choose and send yourself.")
    st.divider()
    if st.button("Delete all my data", help="Removes the encrypted CV, mapping and tracking file."):
        n = get_vault().delete_all()
        for f in ("suivi.csv", "criteria.json"):
            (HOME / f).unlink(missing_ok=True)
        for k in ("criteria", "pipe", "anonymized", "deliverables"):
            S.pop(k, None)
        st.success(f"Deleted {n} vault item(s), tracking and criteria. Reload the page.")
        st.stop()

tab_criteria, tab_cv, tab_search, tab_apps, tab_track = st.tabs(
    ["1. Criteria", "2. CV", "3. Search", "4. Applications", "5. Tracking"])

# --------------------------------------------------------------- 1. criteria
with tab_criteria:
    with st.form("criteria_form"):
        c1, c2 = st.columns(2)
        roles = c1.text_input("Target role(s), comma-separated", "Data Scientist", key="f_roles")
        seniority = c2.selectbox("Seniority", sorted(SENIORITY_LEVELS), index=sorted(SENIORITY_LEVELS).index("senior"), key="f_sen")
        locations = c1.text_input("Location(s)", "Lyon", key="f_loc")
        mobility = c2.text_input("Mobility", "", key="f_mob")
        remote = c1.checkbox("Remote work accepted", True, key="f_remote")
        contracts = c2.multiselect("Contract type(s)", sorted(CONTRACT_TYPES), default=["CDI"], key="f_contracts")
        salary = c1.number_input("Minimum gross annual salary (EUR, 0 = none)", 0, step=1000, key="f_salary")
        languages = c2.text_input("Languages", "French", key="f_lang")
        pref = c1.text_input("Preferred sectors", "", key="f_pref")
        excl = c2.text_input("Excluded sectors", "", key="f_excl")
        employers = c1.text_input("Excluded employers", "", key="f_emp")
        deal = c2.text_input("Dealbreakers", "on-call duty", key="f_deal")
        maxd = c1.number_input("Max applications per run", 1, 50, 10, key="f_max")
        min_score = c2.number_input("Minimum score", 0, 100, 40 if mode == "Demo" else 70, key="f_min")
        age = c1.number_input("Max posting age (days)", 1, 120, 30, key="f_age")
        st.caption(f"JobSpy (LinkedIn, Indeed) is off by default. Warning: {JOBSPY_WARNING}")
        jobspy = st.checkbox("I read the warning and enable JobSpy", False, key="f_jobspy")
        saved = st.form_submit_button("Save criteria")
    if saved:
        try:
            S.criteria = Criteria(
                roles=split(roles), seniority=seniority, locations=split(locations), remote_ok=remote, mobility=mobility,
                contract_types=contracts, min_salary_eur=int(salary) or None, preferred_sectors=split(pref),
                excluded_sectors=split(excl), excluded_employers=split(employers), dealbreakers=split(deal),
                languages=split(languages), max_dossiers=int(maxd), min_score=int(min_score), max_age_days=int(age),
                jobspy_enabled=jobspy).validate()
            S.criteria.save(HOME / "criteria.json")
            S.pipe = None
            st.success("Criteria saved.")
        except ConfigError as exc:
            st.error(str(exc))

# --------------------------------------------------------------------- 2. CV
with tab_cv:
    if not S.criteria:
        st.info("Save your criteria first.")
    else:
        name = st.text_input("Your full name (used only locally, to anonymize your CV)", key="cv_name")
        if mode == "Demo":
            st.button("Load a sample CV", key="load_sample", on_click=load_sample)
        raw = st.text_area("Paste your CV", height=260, key="cv_text")
        consent = st.checkbox(CONSENT_TEXT, key="cv_consent")
        if st.button("Analyze my CV", key="cv_go"):
            try:
                if S.pipe is None:
                    backend = FakeBackend() if mode == "Demo" else ManagedBackend(S.criteria.languages[0])
                    collector = (lambda c: DEMO_POSTINGS) if mode == "Demo" else None
                    kwargs = {"collector": collector} if collector else {}
                    S.pipe = Pipeline(get_vault(), backend, S.criteria, known_identity=[name],
                                      tracker=Tracker(HOME / "suivi.csv"), **kwargs)
                S.anonymized = S.pipe.ingest_cv(raw, consent)
            except ConsentRequired:
                st.error("Without your explicit consent the CV is not read.")
            except (PipelineError, PIIDetected, VaultError, BackendError) as exc:
                st.error(str(exc))
        if S.anonymized:
            st.subheader("Master CV (anonymized): check it before validating")
            st.text_area("What the agents will see", S.anonymized, height=260, disabled=True, key="cv_anon")
            st.caption("Placeholders such as [NAME] or [EMAIL] are put back locally in your final documents.")
            if S.pipe.master_cv_validated:
                st.success("Master CV validated.")
            elif st.button("The master CV is correct: validate", key="cv_validate"):
                S.pipe.validate_master_cv()
                st.rerun()

# ------------------------------------------------------------------- 3. search
with tab_search:
    pipe = S.pipe
    if not pipe or not pipe.master_cv_validated:
        st.info("Validate your master CV first.")
    else:
        if st.button("Search and score offers", key="search_go"):
            try:
                with st.spinner("Collecting, scoring, selecting..."):
                    pipe.search()
            except (PipelineError, PIIDetected, BackendError) as exc:
                st.error(str(exc))
        if pipe.digest:
            st.subheader("Selected offers")
            for d in pipe.digest:
                st.markdown(f"**{d['rank']}. {d['title']}**, {d['company']} ({d['location']}): "
                            f"**{d['total']}/100**  \n{d['justification']}  \n[Open the posting]({d['url']})"
                            + (f"  \nUnknown: {', '.join(d['unknowns'])}" if d["unknowns"] else ""))
        elif pipe.postings:
            st.warning("No offer passed the filters.")
        if pipe.eliminated:
            with st.expander(f"Eliminated offers ({len(pipe.eliminated)}), with the reason"):
                for e in pipe.eliminated:
                    title = pipe.postings.get(e["id"], {}).get("title", e["id"])
                    st.write(f"- {title}: {e['reason']}")

# -------------------------------------------------------------- 4. applications
with tab_apps:
    pipe = S.pipe
    if not pipe or not pipe.digest:
        st.info("Run a search first.")
    for d in (pipe.digest if pipe else []):
        oid = d["offer_id"]
        with st.expander(f"{d['rank']}. {d['title']}, {d['company']} ({d['total']}/100)"):
            if oid not in pipe.applications:
                if st.button("Prepare the application", key=f"prep_{oid}"):
                    try:
                        with st.spinner("Company brief, 3 CV versions, critic check..."):
                            pipe.prepare(oid)
                        st.rerun()
                    except (PipelineError, PIIDetected, BackendError) as exc:
                        st.error(str(exc))
                continue

            app = pipe.applications[oid]
            critic = app.get("critic", {})
            # 1) risks first
            if app.get("questions_for_user"):
                st.markdown("**Questions for you (not guessed)**")
                for q in app["questions_for_user"]:
                    st.write(f"- {q}")
            if app.get("watch_points"):
                st.markdown("**Watch points**")
                for w in app["watch_points"]:
                    st.write(f"- {w}")
            for label in "ABC":
                res = critic.get(label, {})
                for b in open_blocking(res):
                    st.error(f"Critic, version {label}, BLOCKING: {b.get('problem', '')}")
                for dbt in res.get("doubts_for_user", []):
                    st.warning(f"Critic, version {label}: {dbt}")
            with st.expander("Company brief"):
                for k, v in (app.get("brief", {}).get("brief") or {}).items():
                    src = v.get("source") or "no source"
                    st.write(f"- **{k}**: {v.get('text', 'not found')} ({src})")
            # 2) then the change tables
            vtabs = st.tabs([f"Version {l}" for l in "ABC"])
            for label, vt in zip("ABC", vtabs):
                with vt:
                    st.markdown("**Changes against the master CV**")
                    st.markdown(format_changes_table(app["versions"][label]["changes"]))
                    st.text_area("CV (anonymized)", app["versions"][label]["cv"], height=220, disabled=True,
                                 key=f"cvtxt_{oid}_{label}")
            st.text_area("Cover message", app.get("cover_message", ""), height=100, disabled=True, key=f"msg_{oid}")
            # 3) only then the choice
            label = st.radio("Version to use", list("ABC"), horizontal=True, key=f"pick_{oid}")
            blocked = bool(open_blocking(critic.get(label)) or critic.get(label, {}).get("verdict") == "ESCALATE")
            override = st.checkbox("Use it anyway (OVERRIDE the critic's blocking issue)", key=f"ovr_{oid}") if blocked else False
            confirmed = st.checkbox("I have read the change table of this version", key=f"conf_{oid}")
            if st.button("Choose this version", key=f"choose_{oid}"):
                try:
                    S.deliverables[oid] = pipe.choose(oid, label, confirmed=confirmed, override=override)
                except ReviewError as exc:
                    st.error(str(exc))
            out = S.deliverables.get(oid)
            if out:
                st.success("Ready. Review it, then send it yourself: this tool sends nothing.")
                st.download_button("Download the CV", out["cv"], f"cv_{oid}.txt", key=f"dl_cv_{oid}")
                st.download_button("Download the cover message", out["cover_message"], f"message_{oid}.txt", key=f"dl_msg_{oid}")
                if st.button("I sent this application", key=f"sent_{oid}"):
                    pipe.mark_applied(oid)
                    st.rerun()

# ------------------------------------------------------------------- 5. tracking
with tab_track:
    tracker = Tracker(HOME / "suivi.csv")
    rows = tracker.rows()
    if not rows:
        st.info("Nothing tracked yet.")
    else:
        st.dataframe(rows, use_container_width=True)
        due = tracker.due_follow_ups()
        if due:
            st.warning("Follow-ups due: " + ", ".join(f"{r['title']} ({r['company']})" for r in due))
