"""chunk_markdown(text, size=800, overlap=100): split on ## headings, then blank lines; pack to <= size chars;
overlap by words between consecutive chunks of one section; every chunk keeps its nearest ## heading."""
from __future__ import annotations

import re


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, flags=re.DOTALL)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


def _split_long(par: str, size: int) -> list[str]:
    if len(par) <= size:
        return [par]
    out, cur = [], ""
    for s in re.split(r"(?<=[.!?])\s+", par):
        if cur and len(cur) + 1 + len(s) > size:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return [x[i:i + size] for x in out for i in range(0, len(x), size)]


def _tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return text if overlap > 0 else ""
    t = text[-overlap:]
    sp = t.find(" ")
    return t[sp + 1:] if sp >= 0 else t


def chunk_markdown(text: str, size: int = 800, overlap: int = 100) -> list[dict]:
    """Returns [{"heading": str|None, "text": str, "chunk_index": int}]."""
    sections: list[tuple[str | None, str]] = []
    heading, buf = None, []
    for line in text.splitlines():
        if line.startswith("## "):
            if buf:
                sections.append((heading, "\n".join(buf)))
            heading, buf = line[3:].strip(), []
        elif line.startswith("# ") and heading is None and not buf:
            continue
        else:
            buf.append(line)
    if buf:
        sections.append((heading, "\n".join(buf)))
    chunks: list[dict] = []
    for head, body in sections:
        pars = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        pieces = [x for p in pars for x in _split_long(p, size)]
        cur = ""
        for p in pieces:
            if cur and len(cur) + 2 + len(p) > size:
                chunks.append({"heading": head, "text": cur})
                cur = _tail(cur, overlap) + "\n\n" + p
                if len(cur) > size:
                    cur = p
            else:
                cur = f"{cur}\n\n{p}".strip()
        if cur:
            chunks.append({"heading": head, "text": cur})
    for i, c in enumerate(chunks):
        c["chunk_index"] = i
    return chunks
