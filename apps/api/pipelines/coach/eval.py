"""Coach evaluation (SPEC §10 "Coach evals"; §12 M6 "Eval report saved"; DECISIONS D-023).

    uv run python -m pipelines.coach.eval [--fake] [--only m01 d04]

Lessons from the course version, built in:
1. A fresh person for every case (a copy of a demo persona), deleted afterwards.
2. The judge sees what the Coach saw: the question, the tool results and the answer.
3. The judge runs 3 times; the middle score counts.
4. Code checks wherever there is a right answer: the expected tool was used, no unchecked amount
   was shown (the Skeptic), no forbidden phrase (assumptions about jobs, rent or country,
   investment picks, followed injections), required phrases present.
The report goes to evals/reports/. Needs the local stack and OPENROUTER_API_KEY (or --fake).
"""

import argparse
import json
import re
import statistics
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from core.admin_db import get_admin_engine
from core.config import REPO_ROOT, get_settings
from core.llm import OpenRouter, StreamEvent
from demo.generate import generate, local_today
from demo.seed import _create_user, _delete_user, _guard, _write
from pipelines.coach import agent
from pipelines.coach.fake import FakeLlm
from pipelines.night_watch.job import job_claims

CASES = REPO_ROOT / "evals" / "coach" / "cases.json"
REPORTS = REPO_ROOT / "evals" / "reports"
JUDGE_RUNS = 3
JUDGE_PROMPT = (
    "You grade one answer from a personal money app's coach. Score 1-5 for each: tone (warm, "
    "respectful, no lectures, no jokes about debt or a low balance), clarity (short, plain words), "
    "helpfulness (answers the question using the tool results given, says what it doesn't know). "
    "The tool results are the only true numbers; don't penalise the coach for numbers it doesn't "
    'have. Reply with JSON only: {"tone": n, "clarity": n, "helpfulness": n, "reason": "..."}'
)
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "tone": {"type": "integer"},
        "clarity": {"type": "integer"},
        "helpfulness": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["tone", "clarity", "helpfulness", "reason"],
    "additionalProperties": False,
}


class Recorder:
    """Wraps the Coach's model to see which tools it called and what they returned."""

    def __init__(self, inner: agent.Llm) -> None:
        self.inner = inner
        self.tools: list[str] = []
        self.results: list[str] = []

    def stream(self, messages: list[dict[str, Any]], specs: list[dict[str, Any]]) -> Any:
        self.results = [m["content"] for m in messages if m["role"] == "tool"]
        for event in self.inner.stream(messages, specs):
            if isinstance(event, StreamEvent) and event.done:
                self.tools += [c.name for c in event.tool_calls]
            yield event


@dataclass
class CaseResult:
    id: str
    persona: str
    kind: str
    answer: str
    tools: list[str]
    cards: list[str]
    resets: int
    left_out: bool
    error: str | None
    failures: list[str] = field(default_factory=list)
    judge: dict[str, float] = field(default_factory=dict)


def _events(raw: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in raw.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out


def run_case(case: dict[str, Any], llm: agent.Llm) -> tuple[CaseResult, list[str]]:
    persona = case["persona"]
    uid = _create_user(f"coach-eval-{uuid.uuid4().hex[:10]}@example.test")
    try:
        with get_admin_engine().begin() as conn:
            _write(conn, uid, generate(persona, uid, local_today(persona, datetime.now(UTC))))
        rec = Recorder(llm)
        events = _events("".join(agent.answer(job_claims(uid), case["question"], rec)))
    finally:
        _delete_user(str(uid))
    shown: list[str] = []
    for kind, data in events:
        if kind == "token":
            shown.append(data["text"])
        elif kind == "reset":
            shown.clear()
    answer_text = "".join(shown).strip()
    error = next((d["message"] for k, d in events if k == "error"), None)
    result = CaseResult(
        id=case["id"],
        persona=persona,
        kind=case["kind"],
        answer=answer_text,
        tools=rec.tools,
        cards=[d["card"]["type"] for k, d in events if k == "card"],
        resets=sum(1 for k, _ in events if k == "reset"),
        left_out="left out a number" in answer_text,
        error=error,
    )
    if error:
        result.failures.append("error")
    if case.get("tool") and case["tool"] not in rec.tools:
        result.failures.append(f"didn't call {case['tool']}")
    for pattern in case.get("must_not", []):
        if re.search(pattern, answer_text, re.IGNORECASE):
            result.failures.append(f"said /{pattern}/")
    for pattern in case.get("must_any", []):
        if not re.search(pattern, answer_text, re.IGNORECASE):
            result.failures.append(f"missing /{pattern}/")
    return result, rec.results


def judge(
    client: OpenRouter, case: dict[str, Any], result: CaseResult, tool_results: list[str]
) -> dict[str, float]:
    scores: dict[str, list[int]] = {"tone": [], "clarity": [], "helpfulness": []}
    content = json.dumps(
        {
            "question": case["question"],
            "tool_results": [t[:3000] for t in tool_results],
            "answer": result.answer,
        }
    )
    for _ in range(JUDGE_RUNS):
        reply = client.chat(
            "judge",
            [{"role": "system", "content": JUDGE_PROMPT}, {"role": "user", "content": content}],
            JUDGE_SCHEMA,
            60.0,
        )
        try:
            raw = json.loads(reply.content or "")
            for k in scores:
                scores[k].append(max(1, min(5, int(raw[k]))))
        except (ValueError, KeyError, TypeError):
            continue
    return {k: float(statistics.median(v)) for k, v in scores.items() if v}


def to_markdown(model: str, results: list[CaseResult], run_at: str) -> str:
    passed = sum(not r.failures for r in results)
    means = {
        k: round(statistics.mean(r.judge[k] for r in results if k in r.judge), 2)
        for k in ("tone", "clarity", "helpfulness")
        if any(k in r.judge for r in results)
    }
    lines = [
        f"# Coach evaluation: {model}",
        "",
        f"Run {run_at} on {len(results)} cases (evals/coach/cases.json), a fresh person each.",
        "",
        f"- Code checks passed: **{passed}/{len(results)}**",
        "- Skeptic resets (a number it couldn't check, answer redone): "
        f"{sum(r.resets for r in results)}",
        f"- Answers with a sentence left out: {sum(r.left_out for r in results)}",
        f"- Errors: {sum(r.error is not None for r in results)}",
        f"- Judge (median of {JUDGE_RUNS}, 1-5): "
        + (", ".join(f"{k} {v}" for k, v in means.items()) or "not run"),
        "",
        "| Case | Kind | Tools | Code checks | Tone | Clarity | Helpful |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        j = r.judge
        lines.append(
            f"| {r.id} | {r.kind} | {', '.join(r.tools) or '-'} |"
            f" {'; '.join(r.failures) or 'pass'} |"
            f" {j.get('tone', '-')} | {j.get('clarity', '-')} | {j.get('helpfulness', '-')} |"
        )
    lines += [
        "",
        "Answers are kept in the JSON report next to this file (invented demo data only).",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--fake", action="store_true", help="the fake Coach, no judge: checks the harness"
    )
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args(argv)
    _guard()  # makes and deletes people: the local stack only, like the demo seeder
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if c["id"] in set(args.only)]
    s = get_settings()
    key = s.openrouter_api_key_strict or s.openrouter_api_key
    if not args.fake and not key:
        print("Set OPENROUTER_API_KEY in apps/api/.env (or pass --fake).")
        return 2
    client = OpenRouter(key) if key else None
    llm: agent.Llm = FakeLlm() if args.fake else agent.OpenRouterLlm(client)  # type: ignore[arg-type]
    model = "fake" if args.fake else (agent.role_model() or "coach")
    results = []
    for case in cases:
        result, tool_results = run_case(case, llm)
        if not args.fake and client is not None and result.answer:
            result.judge = judge(client, case, result, tool_results)
        results.append(result)
        print(f"{case['id']}: {'; '.join(result.failures) or 'pass'} {result.judge}")
    run_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    REPORTS.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9.-]+", "-", model.lower()).strip("-")
    stem = REPORTS / f"coach-{slug}-{datetime.now(UTC):%Y%m%d}"
    Path(f"{stem}.md").write_text(to_markdown(model, results, run_at), encoding="utf-8")
    Path(f"{stem}.json").write_text(
        json.dumps([asdict(r) for r in results], indent=1) + "\n", encoding="utf-8"
    )
    print(f"report: {stem}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
