import argparse, json, re, sys, time
from datetime import datetime, timezone
from typing import List, Dict, Any
from typing import Tuple  


try:
    from langchain_ollama import ChatOllama
except ImportError:
    from langchain_community.chat_models import ChatOllama

from langchain_core.messages import SystemMessage, HumanMessage

# -------------------- Utility Functions --------------------

def parse_json_maybe(s: str) -> Dict:
    s = (s or "").strip()
    try:
        m = re.search(r"\{.*\}", s, flags=re.S)
        if m:
            s = m.group(0).strip()
        return json.loads(s)
    except Exception as e:
        print("\n⚠️ Failed to parse JSON from model output:")
        print(s)
        print("\nError:", e)
        return {}

def enforce_three_tags(tags: List[str]) -> List[str]:
    cleaned, seen = [], set()
    for t in tags or []:
        t = re.sub(r'\s+', ' ', (t or '').strip(' ,.;:!?"\'()[]{}'))
        if t.lower() not in seen:
            seen.add(t.lower())
            cleaned.append(t)
    while len(cleaned) < 3:
        cleaned.append("topic")
    return cleaned[:3]

def finalize_summary(summary: str, limit: int = 25) -> str:
    words = summary.strip().split()
    short = " ".join(words[:limit])
    if short and short[-1] not in ".!?":
        short += "."
    return short

def extract_tags_summary(d: dict) -> Tuple[List[str], str]:
    data = d.get("data", {}) if isinstance(d, dict) else {}
    tags = data.get("tags", [])
    summary = d.get("summary", data.get("summary", ""))
    return tags, summary

def ensure_message(d: Dict) -> Dict:
    d = dict(d)
    msg = d.get("message", "").strip()
    if not msg:
        fallback = d.get("thought") or d.get("summary") or "Output ready."
        d["message"] = finalize_summary(fallback)
    return d

def call_json(llm: ChatOllama, sys_prompt: str, user_prompt: str) -> Dict:
    messages = [SystemMessage(sys_prompt), HumanMessage(user_prompt)]
    response = llm.invoke(messages)
    return parse_json_maybe(response.content)

# -------------------- Prompts --------------------

PLANNER_SYS = """You are the Planner.
Produce exactly THREE topical tags and ONE short summary (<=25 words).
Respond STRICTLY as JSON with EXACT keys and order:
{"thought":"...", "message":"<non-empty>", "data":{"tags":["...","...","..."]}, "summary":"...", "issues":[]}
"""

REVIEWER_SYS = """
You are the Reviewer.

You must return ONLY valid JSON with these EXACT keys:
{
  "thought": "...",
  "message": "...",
  "data": {
    "tags": ["...", "...", "..."]
  },
  "summary": "...",
  "issues": []
}

Rules:
- Do NOT add extra text before/after the JSON.
- Do NOT add fields like 'title', 'end', etc.
- Use double quotes for all keys and values.
- The summary must be a single sentence (≤25 words).
"""


FINALIZER_SYS = """
You are the Finalizer.

Respond ONLY with valid JSON. Use this format:
{
  "thought": "Your reasoning",
  "message": "One concise sentence",
  "data": {
    "tags": ["tag1", "tag2", "tag3"]
  },
  "summary": "One sentence, ≤25 words",
  "issues": []
}

Do NOT add any extra text.
Do NOT add non-JSON content.
Do NOT include 'title', 'reviewer', or 'end_of_output.txt'
"""


# -------------------- Main Pipeline --------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", required=True)
    ap.add_argument("--content", required=True)
    ap.add_argument("--email", required=True)
    ap.add_argument("--model", default="phi3:mini")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    # LLM setup
    planner_llm = ChatOllama(model=args.model, temperature=0.2)
    reviewer_llm = ChatOllama(model=args.model, temperature=0.7)
    finalizer_llm = ChatOllama(model=args.model, temperature=0.2)

    # Planner
    t0 = time.perf_counter()
    planner_raw = call_json(planner_llm, PLANNER_SYS, f"TITLE:\n{args.title}\n\nCONTENT:\n{args.content}")
    planner = ensure_message(planner_raw)
    p_tags, p_sum = extract_tags_summary(planner)
    planner["data"]["tags"] = enforce_three_tags(p_tags)
    planner["summary"] = finalize_summary(p_sum)
    t1 = time.perf_counter()

    # Reviewer
    t2 = time.perf_counter()
    reviewer_raw = call_json(reviewer_llm, REVIEWER_SYS, json.dumps({
        "title": args.title,
        "content": args.content,
        "planner": planner
    }, ensure_ascii=False))
    if not reviewer_raw or "data" not in reviewer_raw:
        print("❌ Reviewer output is invalid. Falling back to Planner tags/summary.")
        reviewer = {
            "thought": "Fallback to planner output due to JSON parse failure.",
            "message": planner["summary_draft"],
            "data": {"tags": planner["tags_draft"]},
            "summary": planner["summary_draft"],
            "issues": ["invalid reviewer output"]
        }
    else:
        reviewer = ensure_message(reviewer_raw)
        r_tags, r_sum = extract_tags_summary(reviewer)
        reviewer["data"]["tags"] = enforce_three_tags(r_tags or p_tags)
        reviewer["summary"] = finalize_summary(r_sum or p_sum)

    r_tags, r_sum = extract_tags_summary(reviewer)
    reviewer["data"]["tags"] = enforce_three_tags(r_tags or p_tags)
    reviewer["summary"] = finalize_summary(r_sum or p_sum)
    t3 = time.perf_counter()

    # Finalizer
    final_raw = call_json(finalizer_llm, FINALIZER_SYS, json.dumps({
        "title": args.title,
        "content": args.content,
        "reviewer": reviewer
    }, ensure_ascii=False))

    try:
        final = ensure_message(final_raw)
        if "data" not in final:
            raise ValueError("Missing 'data' in final output.")
        f_tags, f_sum = extract_tags_summary(final)
        final["data"]["tags"] = enforce_three_tags(f_tags or r_tags or p_tags)
        final["summary"] = finalize_summary(f_sum or r_sum or p_sum)
    except Exception as e:
        print("❌ Finalizer output was invalid. Falling back to Reviewer output.")
        final = {
            "thought": "Finalizer failed, using reviewer output.",
            "message": reviewer["summary"],
            "data": {"tags": reviewer["data"]["tags"]},
            "summary": reviewer["summary"],
            "issues": ["finalizer returned malformed JSON"]
        }

    final["summary"] = finalize_summary(f_sum or r_sum or p_sum)

    # Strict checks
    if args.strict:
        if len(final["data"]["tags"]) != 3 or len(final["summary"].split()) > 25:
            raise SystemExit("STRICT mode failed: final output is invalid.")

    # Output
    print(f"\n=== Planner ({int((t1 - t0)*1000)} ms) ===")
    print(json.dumps(planner, indent=2))

    print(f"\n=== Reviewer ({int((t3 - t2)*1000)} ms) ===")
    print(json.dumps(reviewer, indent=2))

    print("\n=== Finalized output ===")
    print(json.dumps(final, indent=2))

    print("\n=== Publish Package ===")
    print(json.dumps({
        "title": args.title,
        "email": args.email,
        "content": args.content,
        "agents": [
            {"role": "planner", "json": planner},
            {"role": "reviewer", "json": reviewer}
        ],
        "final": {"tags": final["data"]["tags"]},
        "summary": final["summary"],
        "issues": final["issues"],
        "submissionDate": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    }, indent=2))

if __name__ == "__main__":
    main()
