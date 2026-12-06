"""Deterministic unit tests for the pure-Python agent tools (no network)."""
from agent.tools import ats_keyword_score, compute_ats_score, find_unsupported_claims, skill_gap_check

ORIGINAL = """Jane Doe
jane@example.com | Springfield
SUMMARY
Backend engineer who builds REST APIs and data pipelines.
SKILLS
Python, Docker, PostgreSQL, FastAPI, Node.js, C++
EXPERIENCE
Software Engineer | Acme Corp
2021 - 2023
- Built REST APIs with FastAPI and PostgreSQL
- Containerized services with Docker and set up CI/CD with GitHub Actions
EDUCATION
B.S. Computer Science, State University, 2020
CERTIFICATIONS
AWS Certified Cloud Practitioner
"""


# ── ats_keyword_score ────────────────────────────────────────────────────────


def test_ats_full_match_scores_100():
    result = compute_ats_score(ORIGINAL, ["Python", "Docker", "PostgreSQL"])
    assert result.score == 100
    assert result.missing_keywords == []


def test_ats_partial_match_reports_missing():
    result = compute_ats_score(ORIGINAL, ["Python", "Docker", "Kubernetes", "Go"])
    assert result.score == 50
    assert result.matched_keywords == ["Python", "Docker"]
    assert result.missing_keywords == ["Kubernetes", "Go"]


def test_ats_empty_keywords_scores_100():
    assert compute_ats_score(ORIGINAL, []).score == 100


def test_ats_is_case_insensitive_and_dedupes():
    result = compute_ats_score(ORIGINAL, ["python", "PYTHON", "docker"])
    assert result.score == 100
    assert result.matched_keywords == ["python", "docker"]


def test_ats_handles_special_characters():
    result = compute_ats_score(ORIGINAL, ["C++", "Node.js", "CI/CD"])
    assert result.score == 100


def test_ats_matches_whole_terms_only():
    # "Java" must not match inside "JavaScript"; "Go" must not match inside "Google".
    result = compute_ats_score("JavaScript at Google", ["Java", "Go"])
    assert result.score == 0


def test_ats_tolerates_singular_plural():
    assert compute_ats_score("Built a REST API", ["REST APIs"]).score == 100
    assert compute_ats_score("Built REST APIs", ["REST API"]).score == 100


def test_ats_tool_invoke_returns_dict():
    result = ats_keyword_score.invoke({"resume_text": ORIGINAL, "keywords": ["Python", "Rust"]})
    assert result == {"score": 50, "matched_keywords": ["Python"], "missing_keywords": ["Rust"]}


# ── skill_gap_check ──────────────────────────────────────────────────────────


def test_identical_resume_passes():
    assert find_unsupported_claims(ORIGINAL, ORIGINAL).passed


def test_reordered_resume_passes():
    reordered = "\n".join(reversed(ORIGINAL.splitlines()))
    assert find_unsupported_claims(ORIGINAL, reordered).passed


def test_rephrased_resume_passes():
    rephrased = """Jane Doe
jane@example.com | Springfield
SUMMARY
Python backend engineer delivering RESTful APIs with FastAPI, PostgreSQL and Docker.
SKILLS
Python, FastAPI, PostgreSQL, Docker, CI/CD, Node.js
EXPERIENCE
Software Engineer | Acme Corp
2021 - 2023
- Designed and shipped REST APIs using FastAPI backed by PostgreSQL
- Used Docker to containerize services; automated CI/CD via GitHub Actions
- Front‑end integration: consumed APIs from Node.js clients
EDUCATION
B.S. Computer Science, State University, 2020
"""
    report = find_unsupported_claims(ORIGINAL, rephrased)
    assert report.passed, report.all_items()


def test_new_employer_is_flagged():
    report = find_unsupported_claims(ORIGINAL, ORIGINAL + "\nSenior Engineer | Google\n")
    assert "Google" in report.names
    assert not report.passed


def test_new_skill_is_flagged():
    report = find_unsupported_claims(ORIGINAL, ORIGINAL + "\nSkills: Kubernetes, Rust\n")
    assert {"kubernetes", "rust"} <= {s.lower() for s in report.skills}


def test_new_degree_is_flagged():
    report = find_unsupported_claims(ORIGINAL, ORIGINAL + "\nMaster of Science, State University\n")
    assert report.degrees == ["Master of Science"]


def test_new_certification_is_flagged():
    report = find_unsupported_claims(ORIGINAL, ORIGINAL + "\nAWS Certified Solutions Architect\n")
    assert "AWS Certified Solutions Architect" in report.certifications


def test_existing_certification_passes():
    assert find_unsupported_claims(ORIGINAL, "AWS Certified Cloud Practitioner").certifications == []


def test_new_dates_and_durations_are_flagged():
    report = find_unsupported_claims(ORIGINAL, ORIGINAL + "\n2015 - 2018, 10+ years of experience\n")
    assert {"2015", "2018", "10+ years"} <= set(report.dates)


def test_compound_skill_is_not_split():
    report = find_unsupported_claims("Python developer", "Python developer with CI/CD")
    assert report.skills == ["ci/cd"]


def test_skill_gap_tool_invoke_returns_dict():
    result = skill_gap_check.invoke({"original_resume": ORIGINAL, "tailored_resume": ORIGINAL})
    assert result["passed"] is True
    assert set(result) >= {"skills", "names", "degrees", "certifications", "dates"}
