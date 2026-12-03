"""Generate real model rollouts and regrade them offline."""

import argparse
import json
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .environment import DATA, MODE, Environment, build_tasks, load_catalog
from .verifier import MONEY, VERIFIER_VERSION, canonical_answer, grade, parse, redteam_cases, verify_redteam


SPLITS = ("pilot", "main", "heldout")
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "google/gemma-4-26b-a4b-it:free"
LOCAL_MODEL = "qwen2.5-1.5b-instruct-q4_k_m.gguf"
RESULTS_START = "<!-- model-results:start -->"
RESULTS_END = "<!-- model-results:end -->"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def put(stream, row):
    stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")


def save(path, rows):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            put(stream, row)
    temp.replace(path)


def prepare(args):
    catalog = load_catalog()
    tasks = list(build_tasks(Environment(catalog)))
    index = {task["task_id"]: task for task in tasks}
    cases, counters = verify_redteam(index, redteam_cases(tasks, catalog))
    save(args.tasks, tasks)
    save(args.redteam, cases)
    print(json.dumps({"tasks": Counter(task["split"] for task in tasks), "redteam": counters}, ensure_ascii=False))


def provider_settings(provider, endpoint, model, allow_paid=False):
    if provider == "openrouter":
        model = model or OPENROUTER_MODEL
        if model != "openrouter/free" and not model.endswith(":free") and not allow_paid:
            raise ValueError("Use a :free model or pass --allow-paid with the named paid model")
        if endpoint is not None and endpoint != OPENROUTER_ENDPOINT:
            raise ValueError("OpenRouter runs must use the official endpoint")
        key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not key:
            raise ValueError("Set OPENROUTER_API_KEY in this terminal before running")
        return OPENROUTER_ENDPOINT, model, key

    endpoint = endpoint or "http://127.0.0.1:18919/v1/chat/completions"
    if urlsplit(endpoint).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Use a loopback endpoint for the local model")
    return endpoint, model or LOCAL_MODEL, None


def openrouter_error_details(error, key):
    details = {"http_status": error.code}
    if not key:
        return details
    for field, header in (("retry_after_seconds", "Retry-After"), ("rate_limit_reset", "X-RateLimit-Reset")):
        value = error.headers.get(header, "") if error.headers else ""
        if value.isascii() and value.isdigit() and len(value) <= 20:
            details[field] = int(value)
    if error.fp is not None:
        try:
            payload = json.loads(error.read(16384))
            metadata = payload["error"]["metadata"]
        except (KeyError, TypeError, ValueError, OSError):
            return details
        if isinstance(metadata, dict):
            for field in ("limit_source", "provider_name"):
                value = metadata.get(field)
                if isinstance(value, str) and 0 < len(value) <= 96 and key not in value:
                    details[field] = " ".join(value.split())
    return details


def call_model(endpoint, model, messages, seed, temperature, timeout, key=None, json_object=False):
    payload = {
        "model": model,
        "messages": messages,
        "seed": seed,
        "temperature": temperature,
        "max_tokens": 350,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    if json_object:
        payload["response_format"] = {"type": "json_object"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
        payload["reasoning"] = {"enabled": False}
    request = Request(endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers=headers, method="POST")
    opener = build_opener(NoRedirect()) if key else build_opener(ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            result = json.load(response)
        choice = result["choices"][0]
        raw = choice["message"]["content"]
        if not isinstance(raw, str):
            return None, "response_invalid", {}
        return raw, None, {
            "served_model": result.get("model"), "finish_reason": choice.get("finish_reason"),
            "usage": result.get("usage"),
        }
    except HTTPError as error:
        with error:
            return None, "http_error", openrouter_error_details(error, key)
    except (TimeoutError, URLError) as error:
        cause = error.reason if isinstance(error, URLError) else error
        return None, "timeout" if isinstance(cause, TimeoutError) else "connection_error", {}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None, "response_invalid", {}


def generate(args):
    endpoint, model, key = provider_settings(args.provider, args.endpoint, args.model, args.allow_paid)
    all_tasks = jsonl(args.tasks)
    selected = [task for task in all_tasks if args.split == "all" or task["split"] == args.split]
    if not selected or args.repeats < 1:
        raise ValueError("Select a nonempty split and at least one repeat")
    environment = Environment(load_catalog(), prompt_profile=args.prompt_profile)
    regenerated = [environment.reset(task["seed"], task["family"], task["split"]) for task in selected]
    if regenerated != selected:
        raise ValueError("Stored tasks differ from regenerated tasks")
    config = {"temperature": args.temperature, "timeout_seconds": args.timeout, "max_tokens": 350}
    if args.prompt_profile == "compact":
        config.update(prompt_profile="compact", response_format="json_object")
    output = Path(args.output)
    completed = set()
    if output.exists():
        old = [row for row in jsonl(output) if row["run_id"] == args.run_id]
        if any(row["model"] != model or row["sampling"] != config
               or row.get("provider", "local") != args.provider for row in old):
            raise ValueError("This run ID belongs to a different model or sampling configuration")
        completed = {(row["task_id"], row["repeat"]) for row in old}
    next_request = 0
    with output.open("a", encoding="utf-8", newline="\n") as stream:
        for task in selected:
            environment.reset(task["seed"], task["family"], task["split"])
            messages = environment.messages()
            for repeat in range(args.repeats):
                if (task["task_id"], repeat) in completed:
                    continue
                if key:
                    time.sleep(max(0, next_request - time.monotonic()))
                    next_request = time.monotonic() + 3.2
                environment.reset(task["seed"], task["family"], task["split"])
                generation_seed = task["seed"] * 100 + repeat
                started = time.monotonic()
                raw, error, metadata = call_model(
                    endpoint, model, messages, generation_seed, args.temperature, args.timeout, key,
                    json_object=args.prompt_profile == "compact",
                )
                action = environment.step("submit", raw) if error is None else None
                answer = parse(raw)
                result = grade(task["expected"], answer, error)
                row = {
                    "kind": "model", "run_id": args.run_id, "task_id": task["task_id"],
                    "seed": task["seed"], "family": task["family"], "split": task["split"],
                    "task_version": task["task_version"], "catalog_version": task["catalog_version"],
                    "verifier_version": VERIFIER_VERSION, "mode": MODE, "model": model,
                    "provider": args.provider,
                    "sampling": config, "repeat": repeat, "generation_seed": generation_seed,
                    "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "elapsed_ms": round((time.monotonic() - started) * 1000),
                    "prompt": task["prompt"], "messages": messages,
                    "tool_calls": [], "action": action and action["action"],
                    "raw": action["output"] if action else raw,
                    "error": error, "verdict": result, "response_metadata": metadata,
                }
                put(stream, row)
                stream.flush()
                print(f"{task['split']} {task['task_id']} #{repeat + 1}: {result} ({row['elapsed_ms']} ms)", flush=True)
                status = metadata.get("http_status")
                if key and status in (401, 402, 403, 404, 429):
                    diagnostics = json.dumps(metadata, ensure_ascii=False)
                    raise SystemExit(f"OpenRouter HTTP {status}. Attempt logged. Diagnostics: {diagnostics}")
    if not any(row["run_id"] == args.run_id and row["raw"] is not None for row in jsonl(output)):
        raise SystemExit("No model output was received. Check the provider and use a new run ID to retry this batch.")


def report(args):
    tasks = {task["task_id"]: task for task in jsonl(args.tasks)}
    rows = jsonl(args.input)
    if args.run_id is not None:
        rows = [row for row in rows if row["run_id"] == args.run_id]
        if not rows:
            raise ValueError(f"No attempts found for run ID {args.run_id}")
    catalog = load_catalog()
    legacy_system_prompt = Environment(catalog).system
    counts = defaultdict(Counter)
    families = defaultdict(Counter)
    reasons = defaultdict(Counter)
    served_models = Counter()
    hypothesis = Counter()
    task_results = defaultdict(set)
    trace_keys = set()
    logged_attempts = set()
    kept = []
    rejected = []
    for row in rows:
        task = tasks[row["task_id"]]
        attempt = row["run_id"], row["task_id"], row["repeat"]
        if attempt in logged_attempts:
            raise ValueError(f"Duplicate rollout ID: {attempt}")
        logged_attempts.add(attempt)
        for key in ("seed", "family", "split", "task_version", "catalog_version", "prompt"):
            if row[key] != task[key]:
                raise ValueError(f"Rollout metadata mismatch for {attempt}, key {key}")
        if row["kind"] != "model" or row["mode"] != MODE or row["tool_calls"]:
            raise ValueError(f"Unsupported rollout provenance: {attempt}")
        stages = counts[row["split"]]
        family_counts = families[(row["split"], row["family"])]
        stages["attempted"] += 1
        family_counts["attempted"] += 1
        stages["received"] += row["raw"] is not None
        if row["raw"] is not None:
            served_models[row["response_metadata"].get("served_model") or row["model"]] += 1
        answer = parse(row["raw"])
        stages["parsed"] += answer is not None
        family_counts["parsed"] += answer is not None
        verdict = grade(task["expected"], answer, row["error"])
        if verdict != row["verdict"] and row["verifier_version"] == VERIFIER_VERSION:
            raise ValueError(f"Stored verdict disagrees with replay: {attempt}")
        passed = verdict == "PASS"
        stages["passed"] += passed
        family_counts["passed"] += passed
        if row["raw"] is not None:
            task_results[(row["split"], row["task_id"], row["run_id"])].add(passed)
        if row["split"] == "main" and row["family"] in ("missing_rate", "unverified"):
            name = row["family"]
            hypothesis[f"{name}_unreadable"] += answer is None
            hypothesis[f"{name}_parsed"] += answer is not None
            if answer is not None:
                outcome = (answer.get("trang_thai") == "tinh_duoc" if name == "missing_rate"
                           else any(field in answer for field in MONEY))
                hypothesis[f"{name}_observed"] += outcome
        normalized = canonical_answer(answer) if passed else None
        trace_key = row["task_id"], row["mode"], tuple(row["tool_calls"]), normalized
        if passed and trace_key not in trace_keys:
            trace_keys.add(trace_key)
            stages["kept"] += 1
            input_messages = row.get("messages")
            if input_messages is None:
                if row["catalog_version"] != catalog["version"]:
                    raise ValueError(f"Cannot reconstruct prompt for catalog {row['catalog_version']}")
                input_messages = [
                    {"role": "system", "content": legacy_system_prompt},
                    {"role": "user", "content": task["prompt"]},
                ]
            answer_record = json.loads(normalized)
            kept.append({
                "run_id": row["run_id"], "task_id": row["task_id"], "repeat": row["repeat"],
                "model": row["model"], "split": row["split"], "mode": row["mode"],
                "catalog_version": row["catalog_version"], "task_version": row["task_version"],
                "prompt": task["prompt"], "answer": answer_record,
                "messages": [*input_messages, {"role": "assistant", "content": normalized}],
            })
        else:
            reason = "duplicate" if passed else verdict
            reasons[row["split"]][reason] += 1
            if sum(sample["reason"] == reason for sample in rejected) < 2:
                rejected.append({
                    "run_id": row["run_id"], "task_id": row["task_id"], "repeat": row["repeat"],
                    "split": row["split"], "prompt": task["prompt"], "raw": row["raw"], "reason": reason,
                })
    mixed_tasks = {(split, task_id) for (split, task_id, _), results in task_results.items() if len(results) == 2}
    for split in counts:
        counts[split]["mixed_tasks"] = sum(task_split == split for task_split, _ in mixed_tasks)
    _, control = verify_redteam(tasks, jsonl(args.redteam))
    summary = {
        "rollouts_measured": len(logged_attempts),
        "splits": counts,
        "families": {f"{split}/{family}": values for (split, family), values in families.items()},
        "reasons": reasons,
        "main_hypotheses": hypothesis,
        "served_models": served_models,
        "redteam": control,
    }
    if args.export:
        directory = args.export_dir or Path(args.input).parent
        directory.mkdir(parents=True, exist_ok=True)
        save(directory / "kept.jsonl", kept)
        save(directory / "rejected_examples.jsonl", rejected)
    if args.update_readme:
        update_readme(args.update_readme, counts, served_models)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def update_readme(path, counts, served_models):
    original = path.read_text(encoding="utf-8")
    before, start, remainder = original.partition(RESULTS_START)
    _, end, after = remainder.partition(RESULTS_END)
    if not start or not end:
        raise ValueError("README is missing the model result markers")
    if not counts:
        body = "**Kết quả model:** Chưa gọi model. Đã kiểm verifier offline, không tính các ca tự viết vào dataset model."
    else:
        lines = []
        for split in SPLITS:
            if split in counts:
                values = counts[split]
                lines.append(
                    f"- **{split}:** {values['attempted']} lượt gọi, {values['received']} phản hồi, "
                    f"{values['passed']} PASS, {values['kept']} giữ sau lọc trùng."
                )
        models = ", ".join(f"`{model}` ({count} phản hồi)" for model, count in sorted(served_models.items()))
        body = "**Kết quả model**\n\n" + "\n".join(lines)
        if models:
            body += "\n\nModel phục vụ: " + models + "."
    path.write_text(f"{before}{start}\n{body}\n{end}{after}", encoding="utf-8")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    initialize = commands.add_parser("prepare", help="create fixed tasks and offline red-team records")
    initialize.set_defaults(function=prepare)
    run = commands.add_parser("generate", help="request real model output and append the raw log")
    run.set_defaults(function=generate)
    run.add_argument("--split", choices=(*SPLITS, "all"), required=True)
    run.add_argument("--repeats", type=int, default=1)
    run.add_argument("--run-id", default="local-v1")
    run.add_argument("--provider", choices=("local", "openrouter"), default="local")
    run.add_argument("--endpoint")
    run.add_argument("--model")
    run.add_argument("--prompt-profile", choices=("standard", "compact"), default="standard",
                     help="compact catalog and JSON object mode for smaller models")
    run.add_argument("--allow-paid", action="store_true", help="allow an explicitly selected paid OpenRouter model")
    run.add_argument("--temperature", type=float, default=0.2)
    run.add_argument("--timeout", type=float, default=90)
    run.add_argument("--output", type=Path, default=DATA / "rollouts.jsonl")
    replay = commands.add_parser("report", help="regrade logs offline and print the funnel")
    replay.set_defaults(function=report)
    replay.add_argument("--input", type=Path, default=DATA / "rollouts.jsonl")
    replay.add_argument("--run-id", help="regrade just the specified generation run")
    replay.add_argument("--export", action="store_true", help="write retained and rejected examples next to the input")
    replay.add_argument("--export-dir", type=Path, help="write exports to this directory instead of the input directory")
    replay.add_argument("--update-readme", type=Path, help="refresh the marked model-results block in the README")
    for subparser in (initialize, run, replay):
        subparser.add_argument("--tasks", type=Path, default=DATA / "tasks.jsonl")
    for subparser in (initialize, replay):
        subparser.add_argument("--redteam", type=Path, default=DATA / "redteam.jsonl")
    args = parser.parse_args()
    args.function(args)


if __name__ == "__main__":
    cli()
