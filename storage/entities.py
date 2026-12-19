"""Entities: the nodes of FindThat's light knowledge graph.

Every item is linked to the things it mentions (technologies, websites, tags,
colours, names). Items that share an entity are related, even across sources:
a screenshot of a job post and a PDF about the same role both link to
"LangGraph". At search time, words in the query that name an entity pull in
every item linked to it, whatever wording the item uses elsewhere.

Extraction is deterministic and local (no model or cloud call), so it adds
almost nothing to indexing time. The graph lives in two SQLite tables, see
storage/database.py.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from storage.models import Item

MAX_PER_ITEM = 40

# Technologies and topics people search their own memory for. Matching is
# case-insensitive and on whole words; the label is how the result shows it.
TECH_TERMS = (
    "Python", "Java", "JavaScript", "TypeScript", "Go", "Rust", "C++", "C#", "Kotlin",
    "Swift", "SQL", "R", "PHP", "Ruby", "Scala", "Dart", "HTML", "CSS",
    "React", "Next.js", "Vue", "Angular", "Svelte", "Node.js", "Django", "Flask",
    "FastAPI", "Spring", "Streamlit", "Flutter", "Tailwind",
    "LangGraph", "LangChain", "LlamaIndex", "CrewAI", "AutoGen", "n8n", "Zapier",
    "OpenAI", "Gemini", "Claude", "GPT", "LLM", "RAG", "Agents", "Agentic",
    "Machine Learning", "Deep Learning", "NLP", "Computer Vision", "Data Science",
    "AI", "ML", "MLOps", "DevOps", "Generative AI",
    "PyTorch", "TensorFlow", "Keras", "scikit-learn", "Pandas", "NumPy", "Hugging Face",
    "ChromaDB", "Pinecone", "Weaviate", "FAISS", "PostgreSQL", "MySQL", "MongoDB",
    "Redis", "SQLite", "Kafka", "Spark", "Airflow", "dbt", "Snowflake", "BigQuery",
    "Docker", "Kubernetes", "AWS", "Azure", "GCP", "Terraform", "Linux", "Git", "GitHub",
    "Figma", "Excel", "Power BI", "Tableau", "Notion",
    "Regression", "Classification", "Clustering", "Transformer", "Embeddings",
    "Internship", "Hackathon", "Resume", "Interview", "Remote", "Full-time", "Part-time",
)

# Words that are capitalised at the start of titles but name nothing.
_STOP = {
    "the", "a", "an", "and", "or", "of", "for", "to", "in", "on", "at", "by", "with",
    "from", "your", "my", "our", "this", "that", "how", "what", "why", "new", "home",
    "page", "untitled", "screenshot", "document", "notes", "file", "welcome", "about",
    "login", "sign", "search", "results", "is", "are", "be", "it", "we", "you", "i",
}


def _term_pattern(term: str) -> re.Pattern[str]:
    # \b fails next to symbols such as "+" or ".", so use explicit look-arounds.
    return re.compile(rf"(?<![\w.+#-]){re.escape(term)}(?![\w+#-])", re.IGNORECASE)


_TECH = [(term, _term_pattern(term)) for term in TECH_TERMS]
# Case-sensitive short terms: "Go", "R", "AI" etc. only count when written that way.
_CASE_SENSITIVE = {"Go", "R", "AI", "ML", "GPT", "LLM", "RAG", "Agents", "Remote", "Spring", "Spark", "Claude"}
_TECH_CS = [(t, re.compile(rf"(?<![\w.+#-]){re.escape(t)}(?![\w+#-])")) for t in _CASE_SENSITIVE]
_PROPER = re.compile(r"\b[A-Z][a-zA-Z0-9&]+(?:\s+[A-Z][a-zA-Z0-9&]+){0,2}\b")


def site_of(reference: str) -> str:
    """'https://www.Example.com/jobs?id=1' -> 'example.com'; '' if not a web address."""
    if not reference.lower().startswith(("http://", "https://")):
        return ""
    host = (urlparse(reference).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def extract(item: Item) -> list[tuple[str, str]]:
    """[(label, kind)] for one item, most specific first, without duplicates."""
    found: dict[str, tuple[str, str]] = {}

    def add(label: str, kind: str) -> None:
        label = label.strip()
        if 1 <= len(label) <= 60 and label.lower() not in found:
            found[label.lower()] = (label, kind)

    for tag in item.tags:
        add(tag, "tag")
    for attr in item.visual_attributes:
        add(attr, "visual")
    site = site_of(item.original_reference)
    if site:
        add(site, "site")

    text = item.search_text()
    for term, pattern in _TECH:
        if term in _CASE_SENSITIVE:
            continue
        if pattern.search(text):
            add(term, "topic")
    for term, pattern in _TECH_CS:
        if pattern.search(text):
            add(term, "topic")

    # Names (companies, products, people): capitalised phrases. In the title a
    # single word counts; in the body only phrases of two or more words, since
    # every sentence starts with a capital.
    for text_part, min_words in ((item.title, 1), ((item.description + "\n" + item.content)[:3000], 2)):
        for match in _PROPER.finditer(text_part):
            words = [w for w in match.group(0).split() if w.lower() not in _STOP]
            for phrase in _spans(words, min_words):
                if len(phrase) >= 3:
                    add(phrase, "name")

    return list(found.values())[:MAX_PER_ITEM]


def _spans(words: list[str], min_words: int) -> list[str]:
    """The phrase and its shorter runs: "Acme Labs Careers" also gives "Acme Labs"."""
    out = []
    for n in range(len(words), min_words - 1, -1):
        for i in range(len(words) - n + 1):
            out.append(" ".join(words[i:i + n]))
    return out


def query_candidates(text: str, max_words: int = 3) -> list[str]:
    """Every run of 1..max_words words in a query, lower case, to look up as
    entity names ("power bi", "machine learning", "example.com")."""
    words = re.findall(r"[\w.+#&-]+", text.lower())
    words = [w.strip(".") for w in words]
    words = [w for w in words if w]
    out: list[str] = []
    for n in range(1, max_words + 1):
        for i in range(len(words) - n + 1):
            out.append(" ".join(words[i:i + n]))
    return list(dict.fromkeys(out))
