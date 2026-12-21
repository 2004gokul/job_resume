"""Conservative title and experience matching for public job discovery."""
import re
import unicodedata


def _title_tokens(value):
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"([a-z])([A-Z])", r"\1 \2", value)
    value = value.lower().replace("back-end", "backend").replace("back end", "backend")
    value = value.replace("full-stack", "fullstack").replace("full stack", "fullstack")
    value = value.replace("front-end", "frontend").replace("front end", "frontend")
    return re.findall(r"[a-z0-9+#]+", value)


def related_software_role(title, description=""):
    """Recognize adjacent IT roles without treating every engineer as software."""
    tokens = _title_tokens(title)
    text = " ".join(tokens)
    # Keep technical marketing, sales, physical engineering and clinical jobs
    # out even when their descriptions mention a programming language.
    if re.search(r"\b(?:marketing|sales|recruiter|recruiting|social media|creative|civil|mechanical|electrical|power systems|hardware|clinical|nurse)\b", text):
        return False
    if re.search(r"\b(?:software|backend|frontend|fullstack|devops|sre|platform|cloud|database|etl|data|python|java|javascript|typescript|ruby|golang|dotnet|android|ios|mobile|cybersecurity|security|it|ai|network|qa|sdet|machine learning|artificial intelligence|mlops)\b", text) and re.search(r"\b(?:engineer|developer|analyst|scientist|architect|administrator|specialist|tester|programmer|sre|sdet)\b", text):
        return True
    if re.search(r"\b(?:developer|programmer|devops|sre|sdet)\b", text):
        return True
    if re.search(r"\b(?:engineer|architect|administrator|analyst|qa|tester|it)\b", text):
        # Ambiguous titles need clear software/IT context in the posting.
        return bool(re.search(r"\b(?:software development|software engineering|backend|frontend|python|typescript|javascript|sql|kubernetes|linux|cloud infrastructure|automated testing|network administration|llm|langchain|pytorch|tensorflow|machine learning)\b", description, re.I))
    return False


def matches_role(title, selected_roles, description="", related=False):
    if not selected_roles:
        return related_software_role(title, description) if related else True
    tokens = _title_tokens(title)
    # Engineer/developer are common alternatives in these role names. Do not
    # infer a different discipline or match 'engineer' inside 'engineering'.
    interchangeable = {"backend", "frontend", "fullstack", "software", "python"}
    for role in selected_roles:
        wanted = _title_tokens(role)
        if not wanted:
            continue
        variants = [wanted]
        if len(wanted) >= 2 and any(term in interchangeable for term in wanted):
            variants.append(["engineer" if term == "developer" else "developer" if term == "engineer" else term for term in wanted])
        for variant in variants:
            if any(tokens[start:start + len(variant)] == variant for start in range(len(tokens) - len(variant) + 1)):
                return True
            if any(term in {"backend", "frontend", "fullstack"} for term in variant):
                compact = [term for term in tokens if term not in {"product", "application", "applications"} and (term != "software" or "software" in variant)]
                if any(compact[start:start + len(variant)] == variant for start in range(len(compact) - len(variant) + 1)):
                    return True
    return bool(related and related_software_role(title, description))


def required_experience(description):
    """Find candidate experience mentions; ignore company age and preferences.

    Returns separate ranges rather than combining unrelated numbers into an
    invented range such as '7–25 years'. Missing/ambiguous experience stays
    unknown and must not be represented as evidence of junior eligibility.
    """
    text = re.sub(r"<[^>]+>", "\n", description)
    clauses = re.split(r"\n+|(?<=[.!?;])\s+", text)
    pattern = re.compile(r"(?<![\w.])(\d{1,2}(?:\.\d+)?)\s*(?:(?:[-–—]|to)\s*(\d{1,2}(?:\.\d+)?))?\s*(?:\+|or more)?\s*(?:years?|yrs?)\b", re.I)
    ranges, section = [], ""
    for clause in clauses:
        clause = clause.strip()
        low = clause.lower()
        if len(clause) < 100 and re.fullmatch(r"[\s\w&/():+–—-]+", clause) and not pattern.search(clause):
            if re.search(r"preferred|nice.to.have|bonus|desired", low): section = "preferred"
            elif re.search(r"required|requirements|qualifications|what.you.bring|what.we.look.for|must.have", low): section = "required"
            elif re.search(r"benefits|about.us|about.the.company|what.we.offer", low): section = "other"
        for match in pattern.finditer(clause):
            before, after = low[max(0, match.start()-90):match.start()], low[match.end():match.end()+110]
            if re.search(r"\b(?:preferred|ideally|bonus|nice.to.have|desired)\b", before + after):
                continue
            if section == "preferred" and not re.search(r"\b(?:required|must|minimum|at.least)\b", before):
                continue
            if re.match(r"\s*(?:old\b|of\s+(?:combined|company|business)\b)", after):
                continue
            if re.search(r"\b(?:founded|established|our company|our team|we have|we bring|we celebrate|we.ve been|history|anniversary|in business)\b", before):
                continue
            experience_follows = re.match(r"[’'\s]*(?:of\s+)?(?:[a-z+#./-]+\s+){0,5}experience\b", after)
            experience_precedes = re.search(r"\bexperience\b[^.!?;\n]{0,55}$", before)
            requirement_cue = re.search(r"\b(?:requires?|at.least|minimum|must.have|you.have|you.bring)\b", before)
            candidate_activity = re.match(r"\s*(?:of\s+)?(?:in\b|with\b|building\b|developing\b|working\b|writing\b|designing\b)", after)
            if not (experience_follows or experience_precedes or (requirement_cue or section == "required") and candidate_activity):
                continue
            floor = float(match[1]); ceiling = float(match[2] or match[1])
            if floor > ceiling:
                continue
            item = {"min": floor, "max": ceiling, "text": match[0]}
            if not any(row["min"] == floor and row["max"] == ceiling for row in ranges):
                ranges.append(item)
    return ranges
