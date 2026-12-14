"""Document chunking, lexical/BM25-style retrieval, and multi-batch summarization helpers."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from app.services.token_manager import estimate_tokens, trim_text_to_tokens

_PAGE_MARKER_RE = re.compile(r"(--- Page \d+ ---)")
_WORD_RE = re.compile(r"[a-z0-9]{2,}")
_PAGE_QUERY_RE = re.compile(r"\b(?:page|p\.?)\s*(\d+)\b", re.IGNORECASE)

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "what", "when", "where", "which", "who",
    "why", "how", "can", "could", "would", "should", "into", "about", "your",
    "you", "our", "all", "any", "use", "using", "used", "does", "did", "will",
    "document", "file", "pdf", "text", "explain", "tell", "give", "please",
}


def chunk_document(
    text: str,
    *,
    chunk_chars: int = 1600,
    overlap_chars: int = 180,
) -> list[dict[str, Any]]:
    """Split extracted document text into overlapping page-aware chunks."""
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        return []

    sections = _split_by_pages(cleaned)
    chunks: list[dict[str, Any]] = []
    chunk_idx = 0

    for page_label, section_text in sections:
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", section_text) if p.strip()]
        if not paragraphs:
            continue

        buf = ""
        for para in paragraphs:
            # Handle abnormally long single paragraphs without line breaks.
            if len(para) > chunk_chars:
                if buf:
                    chunks.append(_make_chunk(chunk_idx, page_label, buf))
                    chunk_idx += 1
                    buf = ""
                for piece in _slice_with_overlap(para, chunk_chars, overlap_chars):
                    chunks.append(_make_chunk(chunk_idx, page_label, piece))
                    chunk_idx += 1
                continue

            candidate = f"{buf}\n\n{para}".strip() if buf else para
            if len(candidate) <= chunk_chars:
                buf = candidate
            else:
                chunks.append(_make_chunk(chunk_idx, page_label, buf))
                chunk_idx += 1
                tail = buf[-overlap_chars:].strip() if overlap_chars and len(buf) > overlap_chars else ""
                buf = f"{tail}\n\n{para}".strip() if tail and len(tail) + len(para) + 2 <= chunk_chars else para

        if buf:
            chunks.append(_make_chunk(chunk_idx, page_label, buf))
            chunk_idx += 1

    return chunks


def _split_by_pages(text: str) -> list[tuple[str, str]]:
    parts = _PAGE_MARKER_RE.split(text)
    if len(parts) == 1:
        return [("Section 1", text)]

    sections: list[tuple[str, str]] = []
    current_label = "Intro"
    for part in parts:
        stripped = part.strip()
        if not stripped:
            continue
        if _PAGE_MARKER_RE.fullmatch(stripped):
            current_label = stripped.strip("- ").strip()
        else:
            sections.append((current_label, stripped))
    return sections or [("Section 1", text)]


def _slice_with_overlap(text: str, size: int, overlap: int) -> list[str]:
    out: list[str] = []
    step = max(200, size - overlap)
    start = 0
    while start < len(text):
        end = start + size
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        if end >= len(text):
            break
        start += step
    return out


def _make_chunk(index: int, page_label: str, content: str) -> dict[str, Any]:
    return {
        "chunk_index": index,
        "page_label": page_label,
        "content": content,
        "token_estimate": estimate_tokens(content),
    }


def _tokenize(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS]


def is_summary_request(query: str) -> bool:
    """Detect broad summarization/overview questions across a full document."""
    return bool(
        re.search(
            r"\b(summar(y|ize|ise)|overview|tl;?dr|key\s+(points|takeaways|findings)|"
            r"main\s+(points|ideas|themes)|what\s+is\s+this\s+(document|pdf|file)\s+about)\b",
            query,
            re.IGNORECASE,
        )
    )


def retrieve_relevant_chunks(
    query: str,
    chunks: list[dict[str, Any]],
    *,
    max_tokens: int = 2000,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Retrieve the highest-relevance chunks for a query within a strict token budget."""
    if not chunks or max_tokens <= 0:
        return []

    total_tokens = sum(int(c.get("token_estimate") or estimate_tokens(c["content"])) for c in chunks)
    if total_tokens <= max_tokens and len(chunks) <= top_k + 2:
        return list(chunks)

    query_terms = _tokenize(query)
    page_hints = {f"Page {num}".lower() for num in _PAGE_QUERY_RE.findall(query)}

    # Document frequencies across chunks for BM25-like IDF weighting
    doc_freq: Counter[str] = Counter()
    chunk_tokens: list[list[str]] = []
    for c in chunks:
        toks = _tokenize(c["content"])
        chunk_tokens.append(toks)
        doc_freq.update(set(toks))

    n_docs = len(chunks)
    avg_len = max(1.0, sum(len(t) for t in chunk_tokens) / n_docs)

    scored: list[tuple[float, int, dict[str, Any]]] = []
    query_lower = query.lower().strip()

    for idx, chunk in enumerate(chunks):
        toks = chunk_tokens[idx]
        tf = Counter(toks)
        score = 0.0
        dl = len(toks)

        for term in query_terms:
            freq = tf.get(term, 0)
            if freq == 0:
                continue
            df = doc_freq.get(term, 0)
            idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
            k1 = 1.4
            b = 0.75
            score += idf * ((freq * (k1 + 1)) / (freq + k1 * (1 - b + b * (dl / avg_len))))

        # Boost exact phrase fragments and explicit page mentions
        content_lower = chunk["content"].lower()
        for i in range(max(0, len(query_terms) - 1)):
            bigram = f"{query_terms[i]} {query_terms[i + 1]}"
            if bigram in content_lower:
                score += 1.5

        page_label = str(chunk.get("page_label") or "").lower()
        if page_label and page_label in page_hints:
            score += 8.0
        if len(query_lower) >= 8 and query_lower in content_lower:
            score += 4.0

        scored.append((score, idx, chunk))

    scored.sort(key=lambda item: (-item[0], item[1]))
    positive = [item for item in scored if item[0] > 0]

    chosen: list[tuple[int, dict[str, Any]]] = []
    chosen_indices: set[int] = set()
    used_tokens = 0

    candidates = positive if positive else [
        (0.0, i, chunks[i])
        for i in _spread_indices(len(chunks), top_k)
    ]

    # Ensure balanced coverage across multiple attached documents when positive hits span files
    doc_names = {c.get("filename") for c in chunks if c.get("filename")}
    if len(doc_names) > 1 and positive:
        seen_docs: set[str] = set()
        for _score, idx, chunk in positive:
            if len(chosen) >= top_k:
                break
            fname = str(chunk.get("filename") or "")
            if fname in seen_docs:
                continue
            tok = int(chunk.get("token_estimate") or estimate_tokens(chunk["content"]))
            if used_tokens + tok <= max_tokens:
                chosen.append((idx, chunk))
                chosen_indices.add(idx)
                seen_docs.add(fname)
                used_tokens += tok

    for _score, idx, chunk in candidates:
        if len(chosen) >= top_k:
            break
        if idx in chosen_indices:
            continue
        tok = int(chunk.get("token_estimate") or estimate_tokens(chunk["content"]))
        if used_tokens + tok <= max_tokens:
            chosen.append((idx, chunk))
            chosen_indices.add(idx)
            used_tokens += tok
        elif not chosen:
            trimmed = dict(chunk)
            trimmed["content"] = trim_text_to_tokens(chunk["content"], max_tokens)
            trimmed["token_estimate"] = estimate_tokens(trimmed["content"])
            chosen.append((idx, trimmed))
            break

    chosen.sort(key=lambda pair: pair[0])
    return [chunk for _idx, chunk in chosen]


def _spread_indices(total: int, count: int) -> list[int]:
    if total <= count:
        return list(range(total))
    step = (total - 1) / max(1, count - 1)
    return sorted({round(i * step) for i in range(count)})


def batch_chunks_for_summary(
    chunks: list[dict[str, Any]],
    *,
    batch_token_limit: int = 1800,
) -> list[list[dict[str, Any]]]:
    """Group chunks into bounded token batches for safe multi-step summarization."""
    batches: list[list[dict[str, Any]]] = []
    current_batch: list[dict[str, Any]] = []
    current_tokens = 0

    for chunk in chunks:
        tok = int(chunk.get("token_estimate") or estimate_tokens(chunk["content"]))
        if tok > batch_token_limit:
            clipped = dict(chunk)
            clipped["content"] = trim_text_to_tokens(chunk["content"], batch_token_limit)
            clipped["token_estimate"] = estimate_tokens(clipped["content"])
            tok = clipped["token_estimate"]
            chunk_to_add = clipped
        else:
            chunk_to_add = chunk

        if current_batch and (current_tokens + tok > batch_token_limit):
            batches.append(current_batch)
            current_batch = [chunk_to_add]
            current_tokens = tok
        else:
            current_batch.append(chunk_to_add)
            current_tokens += tok

    if current_batch:
        batches.append(current_batch)
    return batches
