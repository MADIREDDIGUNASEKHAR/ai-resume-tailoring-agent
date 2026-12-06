"""LangChain tools used by the agent.

- extract_job_requirements: LLM-backed structured extraction.
- ats_keyword_score:        deterministic keyword coverage (pure Python).
- skill_gap_check:          deterministic fabrication guardrail (pure Python).

The pure functions (`compute_ats_score`, `find_unsupported_claims`,
`extract_requirements`) hold the logic; the `@tool` wrappers expose them with
LangChain tool schemas.
"""
import re
from typing import Any

from langchain_core.tools import tool

from agent.llm import LLMClient, get_llm_client
from agent.schemas import AtsScore, FabricationReport, JobRequirements

# ══════════════════════════════════════════════════════════════════════════════
# Text normalisation / matching helpers
# ══════════════════════════════════════════════════════════════════════════════


_UNICODE_HYPHENS = re.compile("[‐‑‒–—−]")


def unify_hyphens(text: str) -> str:
    """LLMs often emit non-breaking/en/em hyphens; map them all to ASCII '-'."""
    return _UNICODE_HYPHENS.sub("-", text)


def _normalize(text: str) -> str:
    """Lowercase, treat hyphens/underscores as spaces, collapse whitespace."""
    text = unify_hyphens(text.lower())
    text = re.sub(r"[-_]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def contains_term(text: str, term: str) -> bool:
    """Whole-term, case-insensitive match that copes with C++, C#, Node.js, CI/CD."""
    norm_term = _normalize(term)
    if not norm_term:
        return False
    norm_text = _normalize(text)
    # Singular/plural tolerant: "REST API" matches "REST APIs" and vice versa.
    stem = norm_term[:-1] if len(norm_term) > 3 and norm_term.endswith("s") else norm_term
    pattern = r"(?<![a-z0-9])" + re.escape(stem) + r"(?:s|es)?(?![a-z0-9])"
    if re.search(pattern, norm_text):
        return True
    # Tolerate dotted acronyms / punctuation differences ("B.S." vs "BS").
    compact_term = re.sub(r"[.\s]", "", norm_term)
    compact_text = re.sub(r"[.]", "", _normalize(text))
    pattern = r"(?<![a-z0-9])" + re.escape(compact_term) + r"(?![a-z0-9])"
    return len(compact_term) > 1 and re.search(pattern, compact_text) is not None


def dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        item = item.strip()
        key = _normalize(item)
        if item and key not in seen:
            seen.add(key)
            out.append(item)
    return out


# ══════════════════════════════════════════════════════════════════════════════
# 1. extract_job_requirements (LLM)
# ══════════════════════════════════════════════════════════════════════════════

_EXTRACT_SYSTEM = (
    "You are a precise technical recruiter. Extract structured requirements from "
    "job descriptions. Use short canonical terms (1-3 words, e.g. 'Python', "
    "'PostgreSQL', 'CI/CD', 'REST APIs'). Do not invent requirements that are "
    "not stated or clearly implied."
)


def extract_requirements(job_description: str, llm: LLMClient) -> JobRequirements:
    result = llm.structured(
        JobRequirements,
        _EXTRACT_SYSTEM,
        f"Extract the requirements from this job description:\n\n{job_description}",
    )
    return JobRequirements(
        must_have_skills=dedupe(result.must_have_skills),
        nice_to_have_skills=dedupe(result.nice_to_have_skills),
        keywords=dedupe(result.keywords),
        seniority=result.seniority,
    )


@tool
def extract_job_requirements(job_description: str) -> dict[str, Any]:
    """Analyze a job description and return must-have skills, nice-to-have
    skills, ATS keywords and seniority as structured data."""
    return extract_requirements(job_description, get_llm_client()).model_dump()


# ══════════════════════════════════════════════════════════════════════════════
# 2. ats_keyword_score (deterministic)
# ══════════════════════════════════════════════════════════════════════════════


def compute_ats_score(resume_text: str, keywords: list[str]) -> AtsScore:
    """Percentage of (deduplicated) keywords present in the resume, 0-100.
    An empty keyword list scores 100 (nothing is missing)."""
    unique = dedupe(keywords)
    if not unique:
        return AtsScore(score=100, matched_keywords=[], missing_keywords=[])
    matched = [k for k in unique if contains_term(resume_text, k)]
    missing = [k for k in unique if k not in matched]
    score = round(100 * len(matched) / len(unique))
    return AtsScore(score=score, matched_keywords=matched, missing_keywords=missing)


@tool
def ats_keyword_score(resume_text: str, keywords: list[str]) -> dict[str, Any]:
    """Deterministically score how many ATS keywords appear in a resume.
    Returns score (0-100), matched_keywords and missing_keywords."""
    return compute_ats_score(resume_text, keywords).model_dump()


# ══════════════════════════════════════════════════════════════════════════════
# 3. skill_gap_check (deterministic fabrication guardrail)
# ══════════════════════════════════════════════════════════════════════════════

# Curated vocabulary of common skills (matched case-insensitively).
SKILL_VOCAB: tuple[str, ...] = (
    # languages
    "python", "java", "javascript", "typescript", "golang", "rust", "c++", "c#",
    "ruby", "php", "scala", "kotlin", "swift", "matlab", "perl", "bash", "sql",
    "html", "css", "sass", "dart", "elixir", "haskell", "objective-c",
    # frameworks / libraries
    "django", "flask", "fastapi", "spring boot", "express.js", "node.js", "nodejs",
    "react", "react native", "angular", "vue", "next.js", "nuxt", "svelte", "redux",
    "jquery", "tailwind", ".net", "asp.net", "rails", "laravel", "graphql", "grpc",
    "pandas", "numpy", "scikit-learn", "sklearn", "tensorflow", "pytorch", "keras",
    "spark", "pyspark", "hadoop", "airflow", "dbt", "kafka", "rabbitmq", "celery",
    "langchain", "langgraph", "hugging face", "opencv", "xgboost", "mlflow",
    # data / storage
    "postgresql", "postgres", "mysql", "sqlite", "mongodb", "redis", "elasticsearch",
    "cassandra", "dynamodb", "snowflake", "bigquery", "redshift", "oracle", "firebase",
    # cloud / devops
    "aws", "azure", "gcp", "google cloud", "docker", "kubernetes", "k8s", "terraform",
    "ansible", "helm", "jenkins", "github actions", "gitlab ci", "circleci", "argo cd",
    "prometheus", "grafana", "datadog", "linux", "nginx", "serverless", "aws lambda",
    "ec2", "s3", "cloudformation", "openshift", "istio",
    # practices / misc
    "microservices", "restful", "rest api", "rest apis", "ci/cd", "tdd", "agile", "scrum", "kanban",
    "machine learning", "deep learning", "nlp", "computer vision", "llm", "llms",
    "mlops", "devops", "sre", "etl", "data engineering", "figma", "jira", "git",
    "selenium", "cypress", "jest", "pytest", "junit", "webpack", "vite", "tableau",
    "power bi", "salesforce", "blockchain", "solidity",
)

_DEGREE_PATTERNS: tuple[str, ...] = (
    r"\bbachelor(?:'s|s)?(?:\s+of\s+[a-z]+(?:\s+in\s+[a-z ]+?)?)?\b",
    r"\bmaster(?:'s|s)?(?:\s+of\s+[a-z]+)?\b",
    r"\bph\.?\s?d\.?",
    r"\bdoctorate\b",
    r"\bassociate(?:'s)?\s+degree\b",
    r"\bm\.?b\.?a\.?(?![a-z])",
    r"\bb\.?\s?tech\b",
    r"\bm\.?\s?tech\b",
    r"\bb\.\s?s\.?(?![a-z])|\bbsc\b|\bb\.sc\.?",
    r"\bm\.\s?s\.?(?![a-z])|\bmsc\b|\bm\.sc\.?",
    r"\bb\.\s?e\.(?![a-z])",
    r"\bb\.\s?a\.(?![a-z])",
    r"\bdiploma\b",
)

_CERT_PATTERN = re.compile(
    r"((?:[A-Z][\w+#.\-]*[ \t]+){0,4}Certifi(?:ed|cations?)\b"
    r"(?:[ \t]+(?:in[ \t]+)?[A-Z][\w+#.\-]*){0,5})"
)
_GENERIC_CERT = frozenset({"certified", "certification", "certifications"})
_YEAR_PATTERN = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_DURATION_PATTERN = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b", re.IGNORECASE)

# Tech-looking tokens: Node.js, C++, C#, .NET, PostgreSQL, TypeScript, AWS, GCP …
_TECH_TOKEN = re.compile(
    r"(?<![\w.])("
    r"\.?[A-Za-z][A-Za-z0-9]*(?:[.+#][A-Za-z0-9]*)*[+#]+"   # C++, C#, F#
    r"|\.?[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)+"           # Node.js, ASP.NET
    r"|[A-Z][a-z]+(?:[A-Z][a-z0-9]*)+"                       # TypeScript, GraphQL
    r"|[A-Z]{2,6}[0-9]?s?"                                   # AWS, GCP, SQL, EC2
    r")(?![\w])"
)
_CAPITALIZED = re.compile(r"\b([A-Z][a-zA-Z&'\-]{1,})\b")

# Words that are routinely capitalised in resumes but are not claims.
_IGNORE_WORDS: frozenset[str] = frozenset(
    w.lower()
    for w in (
        # section headings / resume vocabulary
        "summary", "professional", "profile", "objective", "skills", "technical",
        "core", "competencies", "experience", "work", "employment", "history",
        "projects", "project", "education", "certifications", "certification",
        "awards", "publications", "languages", "interests", "contact", "achievements",
        "key", "highlights", "selected", "relevant", "tools", "technologies",
        "frameworks", "libraries", "databases", "cloud", "other", "soft", "personal",
        "present", "current", "remote", "hybrid", "onsite", "intern", "internship",
        "senior", "junior", "lead", "engineer", "developer", "software",
        "email", "phone", "linkedin", "github", "portfolio", "website", "address",
        "gpa", "cgpa", "resume", "cv",
        # months
        "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct",
        "nov", "dec", "january", "february", "march", "april", "june", "july",
        "august", "september", "october", "november", "december",
        # common words that start bullets/sentences or appear in titles
        "the", "a", "an", "and", "or", "for", "with", "in", "on", "of", "to", "at",
        "by", "as", "from", "i", "my", "our", "we", "this", "that", "using", "via",
        "also", "including", "built", "led", "developed", "designed", "implemented",
        "created", "improved", "managed", "delivered", "collaborated", "optimized",
        "automated", "reduced", "increased", "worked", "maintained", "deployed",
        "architected", "engineered", "spearheaded", "drove", "owned", "mentored",
        "results", "driven", "detail", "oriented", "passionate", "experienced",
        "strong", "proven", "skilled", "proficient", "familiar", "expertise",
        "ats", "n/a", "na", "etc", "eg", "ie", "us", "usa", "uk", "it", "api", "apis",
    )
)


def _skill_terms(text: str) -> list[str]:
    found = [s for s in SKILL_VOCAB if contains_term(text, s)]
    found += [m.group(1) for m in _TECH_TOKEN.finditer(text)]
    return dedupe([t for t in found if _normalize(t).strip(".") not in _IGNORE_WORDS])


# Deliberately excludes "|" and "-": "Engineer | Google" must still be checked.
_SENTENCE_BOUNDARY = re.compile(r"[.!?:;]\s*$")


def _at_sentence_start(line: str, pos: int) -> bool:
    """True if the word at *pos* is the first word of the line/bullet or follows
    sentence punctuation, i.e. it is capitalised for grammatical reasons."""
    prefix = line[:pos]
    return not re.search(r"[A-Za-z0-9]", prefix) or bool(_SENTENCE_BOUNDARY.search(prefix))


def _proper_nouns(text: str) -> list[str]:
    nouns: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        # ALL-CAPS lines are headings; tech acronyms are handled by _skill_terms.
        if not stripped or stripped.isupper():
            continue
        for m in _CAPITALIZED.finditer(stripped):
            word = m.group(1)
            low = word.lower()
            if len(word) < 3 or low in _IGNORE_WORDS or word.isupper():
                continue
            if _at_sentence_start(stripped, m.start()):
                continue
            nouns.append(word)
    return dedupe(nouns)


# Equivalent spellings: a tailored term is supported if any alias is in the original.
_ALIASES: dict[str, tuple[str, ...]] = {
    "restful": ("rest",),
    "rest api": ("restful",),
    "rest apis": ("restful",),
    "nodejs": ("node.js", "node"),
    "node.js": ("nodejs", "node"),
    "postgres": ("postgresql",),
    "postgresql": ("postgres",),
    "k8s": ("kubernetes",),
    "kubernetes": ("k8s",),
    "golang": ("go",),
    "js": ("javascript",),
    "ts": ("typescript",),
    "sklearn": ("scikit-learn",),
    "scikit-learn": ("sklearn",),
    "hugging face": ("huggingface",),
    "gcp": ("google cloud",),
    "google cloud": ("gcp",),
}


def _supported(original: str, term: str) -> bool:
    if contains_term(original, term):
        return True
    return any(contains_term(original, alias) for alias in _ALIASES.get(_normalize(term), ()))


def _drop_fragments(skills: list[str]) -> list[str]:
    """Drop tokens that are just parts of another reported term (CI, CD of CI/CD)."""
    parts = {
        p
        for s in skills
        if re.search(r"[/\s]", s)
        for p in re.split(r"[/\s]+", _normalize(s))
        if p
    }
    return [s for s in skills if re.search(r"[/\s]", s) or _normalize(s) not in parts]


# ── Per-entry check: skills moved into a job/project that never used them ────

_ENTRY_SEPARATOR = re.compile(r"\s[|–—•]\s|\s-\s|\s{2,}")
_HEADING_WORDS = frozenset(
    "summary professional profile objective skills technical core competencies experience work "
    "employment history projects personal education certifications certification activities awards "
    "publications languages interests volunteer volunteering relevant selected key achievements "
    "and &".split()
)
_BULLET_PREFIX = re.compile(r"^\s*[-*•]\s")


def _is_heading(line: str) -> bool:
    words = re.sub(r"[:/]", " ", line.lower()).split()
    if not words or len(words) > 4:
        return False
    return all(w in _HEADING_WORDS for w in words) or (line.isupper() and len(words) <= 3)


def _identity(line: str) -> frozenset[str]:
    """Distinctive words of an entry header (no dates, numbers or generic words)."""
    words = re.findall(r"[a-z][a-z0-9.&'+#]*", unify_hyphens(line.lower()))
    return frozenset(w.strip(".") for w in words if len(w) >= 3 and w.strip(".") not in _IGNORE_WORDS)


def _entries(text: str, anchor_test) -> list[tuple[str, frozenset[str], str]]:
    """Split *text* into (header, identity, body) blocks. A block runs from an
    anchor line to the next anchor or section heading; text outside blocks
    (summary, skills list, …) is ignored."""
    blocks: list[tuple[str, frozenset[str], str]] = []
    header, ident, body = "", frozenset(), []  # type: ignore[var-annotated]

    def close() -> None:
        if header:
            blocks.append((header, ident, "\n".join(body)))

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if _is_heading(line):
            close()
            header, ident, body = "", frozenset(), []
        elif anchor_test(line):
            close()
            header, ident, body = line, _identity(line), [line]
        elif header:
            body.append(line)
    close()
    return blocks


def _original_anchor(line: str) -> bool:
    # Entry headers look like "Title | Company" or "Project – description".
    return bool(_ENTRY_SEPARATOR.search(line)) and len(_identity(line)) >= 2 and len(line) <= 160


def find_misattributed_skills(original_resume: str, tailored_resume: str) -> list[str]:
    """Skills that appear under a job/project in the tailored resume although the
    same job/project in the original never mentions them."""
    originals = _entries(original_resume, _original_anchor)
    if not originals:
        return []

    def match(line: str) -> tuple[str, frozenset[str], str] | None:
        if _BULLET_PREFIX.match(line) or len(line.split()) > 15:
            return None
        ident = _identity(line)
        best, best_score = None, 0.0
        for entry in originals:
            shared = len(ident & entry[1])
            score = shared / max(len(ident | entry[1]), 1)
            if shared >= 2 and score > best_score:
                best, best_score = entry, score
        return best if best_score >= 0.5 else None

    flagged: list[str] = []
    for header, _, body in _entries(tailored_resume, lambda ln: match(ln) is not None):
        original = match(header)
        # Skip entries with nothing under their header in the original: that
        # signals broken extraction order, and checking would give false flags.
        if original is None or len(original[2].splitlines()) < 2:
            continue
        seen: set[str] = set()
        for skill in _drop_fragments(_skill_terms(body)):
            key = re.sub(r"[.\s]", "", skill.lower())  # node.js / nodejs are one skill
            if key not in seen and not _supported(original[2], skill):
                seen.add(key)
                flagged.append(f"{skill} → {original[0]}")
    return dedupe(flagged)


def find_unsupported_claims(original_resume: str, tailored_resume: str) -> FabricationReport:
    """Return everything in *tailored_resume* that has no support in *original_resume*:
    skills, proper nouns (employers/schools), degrees, certifications, years and
    'N+ years' durations. Reordering/rephrasing existing content passes."""
    orig = unify_hyphens(original_resume)
    tailored_resume = unify_hyphens(tailored_resume)

    skills = _drop_fragments([s for s in _skill_terms(tailored_resume) if not _supported(orig, s)])

    names = [n for n in _proper_nouns(tailored_resume) if not _supported(orig, n)]
    # Avoid double-reporting a term already listed as a skill.
    skill_keys = {_normalize(s) for s in skills}
    names = [n for n in names if _normalize(n) not in skill_keys]

    degrees: list[str] = []
    low_tailored = tailored_resume.lower()
    for pattern in _DEGREE_PATTERNS:
        for m in re.finditer(pattern, low_tailored):
            phrase = m.group(0).strip()
            if phrase and not contains_term(orig, phrase):
                degrees.append(tailored_resume[m.start():m.end()].strip())

    certifications = [
        phrase
        for phrase in (m.group(1).strip() for m in _CERT_PATTERN.finditer(tailored_resume))
        if _normalize(phrase) not in _GENERIC_CERT and not contains_term(orig, phrase)
    ]

    orig_years = set(_YEAR_PATTERN.findall(orig))
    dates = [y for y in _YEAR_PATTERN.findall(tailored_resume) if y not in orig_years]
    orig_durations = {d for d in _DURATION_PATTERN.findall(orig)}
    dates += [
        m.group(0)
        for m in _DURATION_PATTERN.finditer(tailored_resume)
        if m.group(1) not in orig_durations
    ]

    report = FabricationReport(
        passed=False,
        skills=dedupe(skills),
        names=dedupe(names),
        degrees=dedupe(degrees),
        certifications=dedupe(certifications),
        dates=dedupe(dates),
        misattributed=find_misattributed_skills(orig, tailored_resume),
    )
    report.passed = not report.all_items()
    return report


@tool
def skill_gap_check(original_resume: str, tailored_resume: str) -> dict[str, Any]:
    """List skills, employers/proper nouns, degrees, certifications and dates that
    appear in the tailored resume but are absent from the original resume.
    `passed` is true only when nothing unsupported was found."""
    return find_unsupported_claims(original_resume, tailored_resume).model_dump()
