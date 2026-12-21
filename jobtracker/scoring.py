import re
import unicodedata

WEIGHTS = {"mandatory_skills": .40, "relevant_experience": .25, "preferred_skills": .15,
           "keywords": .10, "formatting": .05, "qualifications": .05}
ALIASES = {"azure data factory": ["adf"], "adf": ["azure data factory"],
           "amazon web services": ["aws"], "aws": ["amazon web services"],
           "google cloud platform": ["gcp"], "gcp": ["google cloud platform"],
           "structured query language": ["sql"], "sql": ["structured query language"],
           "machine learning": ["ml"], "ml": ["machine learning"]}

TECHNICAL_TERMS = ["python", "sql", "nosql", "java", "javascript", "typescript", "c++", "c#", "go", "golang", "ruby", "scala", "spark", "pyspark", "databricks", "snowflake", "dbt", "airflow", "azure data factory", "adf", "azure synapse", "synapse", "redshift", "aws", "azure", "gcp", "kubernetes", "docker", "jenkins", "postgresql", "mysql", "sql server", "mongodb", "neo4j", "rest api", "fastapi", "flask", "django", "machine learning", "ml", "llm", "rag", "git", "terraform", "power bi", "tableau", "etl", "elt", "data modeling", "data engineering", "ci/cd"]

def normalize(text):
    text = unicodedata.normalize("NFKC", str(text or "")).lower()
    return re.sub(r"[^a-z0-9+#./-]+", " ", text).strip()

def contains_term(text, term):
    haystack, needle = normalize(text), normalize(term)
    if not needle: return False
    for choice in [needle, *ALIASES.get(needle, [])]:
        if re.search(r"(?<![a-z0-9])" + re.escape(normalize(choice)) + r"(?![a-z0-9])", haystack):
            return True
    return False

def extract_requirements(description, company="", role="", location=""):
    lines = [re.sub(r"^[\s•*\-]+", "", x).strip() for x in description.splitlines()]
    lines = [x for x in lines if x]
    mandatory, preferred, qualifications, responsibilities = [], [], [], []
    section = None
    for line in lines:
        low = line.lower()
        if re.search(r"\b(required|requirements?|must.have|minimum.qualifications?)\b", low): section = mandatory
        elif re.search(r"\b(preferred|nice.to.have|bonus|desired)\b", low): section = preferred
        elif re.search(r"\b(responsibilities|what.you.will.do|you.will)\b", low): section = responsibilities
        elif re.search(r"\b(qualifications?|education|degree)\b", low): section = qualifications
        skill_hits = [term for term in TECHNICAL_TERMS if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", low)]
        heading_only = low.endswith(":") and not skill_hits
        if heading_only:
            continue
        explicit = (mandatory if any(k in low for k in ("required", "must have", "minimum", "mandatory"))
                    else preferred if any(k in low for k in ("preferred", "nice to have", "bonus")) else None)
        if explicit is not None and not skill_hits: explicit.append(line)
        elif section is not None and (not skill_hits or section is responsibilities or section is qualifications or re.search(r"\b(?:years?|visa|sponsorship|authorization|clearance|certification|degree|bachelor|master)\b", low)) and (line.startswith(("-", "•", "*")) or len(line) > 18): section.append(line)
        # Extract bounded, known technical terms as scoreable evidence phrases;
        # this avoids treating an entire job bullet as one exact-match requirement.
        for term in skill_hits:
            if term:
                if (section is mandatory or any(x in low for x in ("required", "must have", "minimum", "mandatory"))) and term not in [normalize(x) for x in mandatory]: mandatory.append(term)
                elif (section is preferred or any(x in low for x in ("preferred", "nice to have", "bonus", "desired"))) and term not in [normalize(x) for x in preferred]: preferred.append(term)
    stop = {"and", "with", "for", "the", "you", "will", "from", "this", "that", "your", "are", "our", "have", "years", "experience", "work", "team", "role", "skills", "ability", "strong", "including", "such", "related"}
    seen, keywords = set(), []
    for token in re.findall(r"(?<![\w])(?:[A-Za-z][A-Za-z0-9+#./-]{2,}|SQL|C\+\+|C#)(?![\w])", description):
        key = normalize(token)
        if key not in stop and len(token) > 2 and key not in seen:
            seen.add(key); keywords.append(token)
    return {"frozen": False, "identity": {"company": company, "role": role, "location": location},
            "mandatory": mandatory, "preferred": preferred, "responsibilities": responsibilities,
            "qualifications": qualifications, "keywords": keywords[:60]}

def related_responsibility_match(profile_text, requirement):
    """Technical-topic overlap for discovery estimates, not proof of a claim.

    Keep years, leadership, credentials and qualifications literal. Two or more
    named technologies must all be supported; one broad keyword is insufficient.
    """
    if re.search(r"\d|\b(?:lead|leading|manage|managing|supervise|mentor|hire|hiring|certified|certification|clearance)\b", requirement, re.I):
        return False
    anchors = [term for term in TECHNICAL_TERMS if contains_term(requirement, term)]
    return len(anchors) >= 2 and all(contains_term(profile_text, term) for term in anchors)


def score(requirements, profile_text, resume_text):
    categories = {"mandatory_skills": requirements.get("mandatory", []),
                  "relevant_experience": requirements.get("responsibilities", []),
                  "preferred_skills": requirements.get("preferred", []),
                  "keywords": requirements.get("keywords", []),
                  # Formatting is evaluated from the generated export, not inferred
                  # from career facts, so it is reported as unavailable here.
                  "formatting": [],
                  "qualifications": requirements.get("qualifications", [])}
    details, total_weight, profile_total, resume_total = {}, 0, 0, 0
    for category, items in categories.items():
        distinct, keys = [], set()
        for item in items:
            key = normalize(item)
            if key and key not in keys: distinct.append(item); keys.add(key)
        matched_profile = [x for x in distinct if contains_term(profile_text, x) or category == "relevant_experience" and related_responsibility_match(profile_text, x)]
        matched_resume = [x for x in distinct if contains_term(resume_text, x)]
        if distinct:
            w = WEIGHTS[category]; total_weight += w
            profile_total += w * len(matched_profile) / len(distinct)
            resume_total += w * len(matched_resume) / len(distinct)
        details[category] = {"applicable": len(distinct), "matched_profile": matched_profile,
                             "matched_resume": matched_resume,
                             "profile_topic_matches": [x for x in matched_profile if not contains_term(profile_text, x)],
                             "missing_mandatory": [x for x in distinct if category == "mandatory_skills" and x not in matched_profile]}
    denominator = total_weight or 1
    return {"candidate_fit": round(100 * profile_total / denominator, 1),
            "resume_match": round(100 * resume_total / denominator, 1), "details": details,
            "weights": WEIGHTS, "mandatory_gaps": details["mandatory_skills"]["missing_mandatory"],
            "estimate_notice": "Custom estimate only; it is not an employer or ATS score."}
