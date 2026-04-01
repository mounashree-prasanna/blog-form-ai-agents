

import argparse, json, re, sys
from typing import List, Dict, Any

try:
    from ollama import chat
except Exception:
    print("ERROR: 'ollama' package missing? Run: pip install ollama", file=sys.stderr)
    raise

OLLAMA_URL = "http://localhost:11434/api/chat" 
MODEL_NAME = "phi3:mini"

def call_llm(system_prompt: str, user_prompt: str) -> str:
    resp = chat(
        model=MODEL_NAME,
        # url=OLLAMA_URL,
        messages=[
            {"role": "system", "content": system_prompt.strip()},
            {"role": "user", "content": user_prompt.strip()},
        ],
        options={"temperature": 0.4, "num_ctx": 4096}
    )
    return resp["message"]["content"].strip()

def extract_bracketed_list(text: str) -> List[str]:
    m = re.search(r'\[.*?\]', text, flags=re.S)
    if m:
        block = m.group(0)
        try:
            arr = json.loads(block)
            return [str(x).strip() for x in arr]
        except Exception:
            pass
    line = text.splitlines()[0] if text.strip() else ""
    items = [w.strip().strip('"').strip("'") for w in line.split(",")]
    return [i for i in items if i]

def sanitize_tag(tag: str) -> str:
    t = re.sub(r'\s+', ' ', tag.lower().strip())
    return t.strip('[](){}"\'')

def normalize_tags(tags: List[str]) -> List[str]:
    seen, clean = set(), []
    for t in tags:
        st = sanitize_tag(t)
        if st and st not in seen:
            seen.add(st); clean.append(st)
    if len(clean) >= 3:
        return clean[:3]
    while len(clean) < 3 and len(clean) > 0:
        last = clean[-1]
        parts = [p.strip() for p in (last.split("/") if "/" in last else last.split(" - ")) if p.strip()]
        if not parts: break
        for p in parts:
            if p not in clean:
                clean.append(p)
            if len(clean) == 3: break
        if len(parts) == 1: break
    GEN = ["overview", "techniques", "applications"]
    for g in GEN:
        if len(clean) == 3: break
        if g not in clean: clean.append(g)
    return clean[:3]

def enforce_25_words(summary: str) -> str:
    words = re.findall(r"\S+", summary.strip())
    return (" ".join(words) if len(words) <= 25 else " ".join(words[:25]).rstrip(",.;:") + ".")

PLANNER_SYS = """
    You are the Planner agent.

    Read the blog title and blog content provided below.

    Your response MUST start with:

    TAGS: ["tag1", "tag2", "tag3"]
    SUMMARY: <one sentence summary, max 25 words>

    You MUST generate new tags and a new summary based ONLY on the current blog content. Do not reuse prior examples or instructions.

    Example:
    TAGS: ["morning exercise", "energy levels", "mental clarity"]
    SUMMARY: Morning exercise improves energy, mental clarity, and long-term health by promoting consistency and boosting overall well-being.

    Now generate the TAGS and SUMMARY for the blog provided.
"""

REVIEWER_SYS = """
    You are the Reviewer agent.

    Review the Planner’s TAGS and SUMMARY based on the blog title and content.

    TAGS: ["tag1", "tag2", "tag3"]
    SUMMARY: <one sentence, no more than 25 words>

    Do not write anything before the TAGS line.
    Do not provide multiple TAGS/SUMMARY blocks.
    Do not invent extra labels like BAGCTAG.
    Do not restate the blog content.

    After the TAGS and SUMMARY, write no more than two sentences explaining:
    - What (if anything) you changed
    - Why you made those changes

    Respond only to the current blog input — do not use placeholders.
"""


FINALIZER_SYS = """
    You are the Finalizer. Output STRICT JSON only: {"tags":["t1","t2","t3"], "summary":"≤25 words"}.
    Rules: exactly 3 concise tags; summary ≤25 words; faithful to the blog. No extra text.
"""



def run_planner(title: str, content: str) -> Dict[str, Any]:
    user = f"BLOG TITLE:\n{title}\n\nBLOG CONTENT:\n{content}\n\nProvide TAGS and SUMMARY in the Planner format."
    out = call_llm(PLANNER_SYS, user)
    tags = extract_bracketed_list(out)
    summary_line = ""
    for line in out.splitlines():
        if line.strip().lower().startswith("summary:"):
            summary_line = line.split(":", 1)[1].strip(); break
    return {"raw": out, "tags_draft": normalize_tags(tags),
            "summary_draft": enforce_25_words(summary_line) if summary_line else ""}

def run_reviewer(title: str, content: str, planner: Dict[str, Any]) -> Dict[str, Any]:
    user = f"""BLOG TITLE:
{title}

BLOG CONTENT:
{content}

PLANNER DRAFT:
{planner["raw"]}

Return the strict Reviewer block first (TAGS/ SUMMARY), then justification."""
    out = call_llm(REVIEWER_SYS, user)
    tags = extract_bracketed_list(out)
    summary_line = ""
    for line in out.splitlines():
        if line.strip().lower().startswith("summary:"):
            summary_line = line.split(":", 1)[1].strip(); break
    return {"raw": out, "tags_suggested": normalize_tags(tags),
            "summary_suggested": enforce_25_words(summary_line) if summary_line else ""}

def run_finalizer(title: str, content: str, planner: Dict[str, Any], reviewer: Dict[str, Any]) -> Dict[str, Any]:
    final_user = f"""BLOG TITLE:
{title}

BLOG CONTENT:
{content}

PLANNER (parsed):
TAGS: {json.dumps(planner["tags_draft"], ensure_ascii=False)}
SUMMARY: {planner["summary_draft"]}

REVIEWER (parsed):
TAGS: {json.dumps(reviewer["tags_suggested"], ensure_ascii=False)}
SUMMARY: {reviewer["summary_suggested"]}

Output STRICT JSON only: {{"tags":["t1","t2","t3"], "summary":"≤25 words"}}"""
    out = call_llm(FINALIZER_SYS, final_user)

    m = re.search(r'\{.*\}', out.strip(), flags=re.S)
    json_block = m.group(0) if m else out.strip()
    try:
        data = json.loads(json_block)
    except Exception:
        tags = reviewer["tags_suggested"] or planner["tags_draft"]
        summary = reviewer["summary_suggested"] or planner["summary_draft"]
        data = {"tags": normalize_tags(tags), "summary": enforce_25_words(summary)}
    data["tags"] = normalize_tags(data.get("tags", []))
    data["summary"] = enforce_25_words(str(data.get("summary", "")))
    return {"raw": out, "data": data}

def main():
    ap = argparse.ArgumentParser(description="Two tiny agents + finalizer using Ollama (smollm:1.7b).")
    ap.add_argument("--title", required=True)
    ap.add_argument("--content", required=True)
    a = ap.parse_args()

    planner = run_planner(a.title, a.content)

    print("\n--- Planner ---")
    print(json.dumps({
        "thought": "Planner agent read the blog content and generated tags and summary.",
        "message": planner["raw"],
        "data": {
            "tags": planner["tags_draft"],
            "summary": planner["summary_draft"]
        },
        "issues": []
    }, indent=2))

    print("\n[Parsed Planner]")
    print("TAGS_DRAFT:", planner["tags_draft"])
    print("SUMMARY_DRAFT:", planner["summary_draft"])

    reviewer = run_reviewer(a.title, a.content, planner)
    print("\n--- Reviewer ---")
    print(json.dumps({
        "thought": "Reviewer evaluated the Planner's output.",
        "message": reviewer["raw"],
        "data": {
            "tags": reviewer["tags_suggested"],
            "summary": reviewer["summary_suggested"]
        },
        "issues": []
    }, indent=2))

    print("\n[Parsed Reviewer]")
    print("TAGS_SUGGESTED:", reviewer["tags_suggested"])
    print("SUMMARY_SUGGESTED:", reviewer["summary_suggested"])

    finalizer = run_finalizer(a.title, a.content, planner, reviewer)
    print("\n--- Finalized Output ---")
    print(json.dumps({
        "thought": "Finalizer selected the best version of tags and summary.",
        "message": finalizer["raw"],
        "data": finalizer["data"],
        "issues": []
    }, indent=2))

    print("\n--- Publish Package ---")
    print(json.dumps({
        "title": a.title,
        "email": "you@sjsu.edu",
        "content": a.content,
        "agents": [
            {"role": "planner", "content": planner["raw"]},
            {"role": "reviewer", "content": reviewer["raw"]}
        ],
        "final": finalizer["data"]
    }, indent=2))


if __name__ == "__main__":
    main()
