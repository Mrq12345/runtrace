"""Version-filtered diagnostic runbooks with FastEmbed and persistent Chroma retrieval."""
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from threading import Lock

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

ISSUE_TAG = re.compile(r"^<!-- issue: ([A-Z_]+) -->\s*")
TOKEN = re.compile(r"[a-z0-9_]+|[\u3400-\u9fff]+")
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5"
INDEX_WRITE_LOCK = Lock()


def diagnosis_documents(sections, version=None, simulated=False):
    documents = []
    for section in sections:
        marker = ISSUE_TAG.match(section.text)
        if not marker or (section.scope == "demo" and not simulated):
            continue
        if section.scope != "general" and version not in section.versions:
            continue
        documents.append(Document(
            page_content=section.text[marker.end():],
            metadata={"path": section.path, "title": section.title, "issue": marker.group(1)},
        ))
    return documents


def tokens(text):
    for token in TOKEN.findall(text.casefold()):
        if "\u3400" <= token[0] <= "\u9fff" and len(token) > 1:
            yield from (token[i:i + 2] for i in range(len(token) - 1))
        else:
            yield token


def keywords(query, documents, limit):
    query_tokens = set(tokens(query))
    scores = []
    for document in documents:
        title = set(tokens(document.metadata["title"]))
        content = set(tokens(document.page_content))
        score = 3 * len(title & query_tokens) + len(content & query_tokens)
        if score:
            scores.append((score, document))
    return [doc for _, doc in sorted(scores, key=lambda value: -value[0])[:limit]]


class LocalEmbeddings(Embeddings):
    def __init__(self, model):
        from fastembed import TextEmbedding

        cache = os.getenv("RELAY_EMBEDDING_CACHE", str(Path(__file__).parent.parent / "data" / "embeddings"))
        self.model = TextEmbedding(model, cache_dir=cache, threads=2,
                                   local_files_only=os.getenv("RELAY_EMBEDDING_OFFLINE") == "1")

    def embed_documents(self, texts):
        return [vector.tolist() for vector in self.model.passage_embed(texts)]

    def embed_query(self, text):
        return next(self.model.query_embed(text)).tolist()


@lru_cache(maxsize=1)
def embeddings(model):
    return LocalEmbeddings(model)


@lru_cache(maxsize=4)
def chroma_collection(directory, model):
    from chromadb import PersistentClient

    # Separate vector spaces even when two models have the same dimensions.
    namespace = sha256(model.encode()).hexdigest()[:24]
    return PersistentClient(path=directory).get_or_create_collection(
        name=f"runtrace-runbooks-v1-{namespace}",
        embedding_function=None,
        configuration={"hnsw": {"space": "cosine"}},
    )


def vector_search(query, documents, limit):
    model = os.getenv("RELAY_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
    graph_db = Path(os.getenv("RELAY_GRAPH_DB", Path(__file__).parent.parent / "data" / "diagnosis.sqlite"))
    directory = str(Path(os.getenv("RELAY_CHROMA_DIR", graph_db.parent / "chroma")).resolve())
    eligible = {}
    for doc in documents:
        payload = json.dumps([doc.metadata, doc.page_content], sort_keys=True, ensure_ascii=False)
        eligible[sha256(payload.encode()).hexdigest()] = doc
    ids = list(eligible)
    with INDEX_WRITE_LOCK:
        collection = chroma_collection(directory, model)
        existing = set(collection.get(ids=ids, include=[])["ids"])
        missing = [doc_id for doc_id in ids if doc_id not in existing]
        embedder = embeddings(model)
        if missing:
            texts = [eligible[doc_id].page_content for doc_id in missing]
            collection.upsert(ids=missing, documents=texts,
                              metadatas=[eligible[doc_id].metadata for doc_id in missing],
                              embeddings=embedder.embed_documents(texts))
    # Match only the Markdown sections eligible for this request. Use the original
    # source documents for citations, independently of old versions on disk.
    ranked_ids = collection.query(query_embeddings=[embedder.embed_query(query)],
                                  ids=ids, n_results=min(limit, len(ids)), include=[])["ids"][0]
    return [eligible[doc_id] for doc_id in ranked_ids]


def rank(query, documents, mode="keyword", limit=3):
    if mode not in {"keyword", "vector", "hybrid"}:
        raise ValueError(f"Unsupported retrieval mode: {mode}")
    if not documents:
        return []
    lexical = keywords(query, documents, limit)
    if mode == "keyword":
        return lexical
    semantic = vector_search(query, documents, limit)
    if mode == "vector":
        return semantic
    scores = Counter()
    lookup = {}
    for ranking in (lexical, semantic):
        for position, doc in enumerate(ranking, 1):
            key = (doc.metadata["path"], doc.metadata["title"])
            lookup[key] = doc
            scores[key] += 1 / (60 + position)
    return [lookup[key] for key, _ in scores.most_common(limit)]
