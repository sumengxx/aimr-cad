"""Fixed text-to-part benchmark. Local by default. --live uses an existing AI profile.

Run from the project root. No SolidWorks dispatch. Only the prompt is submitted
to the workbench, never an expected tree, measurement or diagram.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import site
import sys
import time
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/workbench_blind_20261213.json"
FIXTURE_SHA = "506bf9197b4f0744ca20d671f486fb17083d05bed686e5dfaf9dc2a54e379a39"
FIXTURE_R2 = ROOT / "tests/fixtures/workbench_blind_r2_20261213.json"
FIXTURE_R2_SHA = "425279ceb37557e95e8a90c3929f4f51e4cfa0e326e020bad6282afb1299892f"
LIMIT = 10
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
sys.path[:0] = [str(ROOT), str(ROOT / "src")]


def resolve_fixture(round_num=1, fixture_path=None, expected_sha=None):
    if fixture_path is not None:
        p = Path(fixture_path).resolve()
        sha = expected_sha
        if not sha:
            if p == FIXTURE.resolve():
                sha = FIXTURE_SHA
            elif p == FIXTURE_R2.resolve():
                sha = FIXTURE_R2_SHA
            else:
                raise ValueError("Specify --fixture-sha for custom fixtures.")
        return p, sha
    if int(round_num) == 2:
        return FIXTURE_R2, FIXTURE_R2_SHA
    return FIXTURE, FIXTURE_SHA


def load_cases(fixture_path=None, expected_sha=None):
    p = Path(fixture_path) if fixture_path is not None else FIXTURE
    sha = expected_sha if expected_sha is not None else FIXTURE_SHA
    content = p.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(content).hexdigest() != sha:
        raise ValueError("The fixed test cases have changed. Use a separate benchmark.")
    return json.loads(content)


def profile_for(source, model_override=None):
    from core.workbench_ai_settings import AISettings, Profile
    if source == "saved":
        profile = AISettings().load()
        if profile is None:
            raise RuntimeError("No saved workbench profile.")
        if model_override:
            return Profile(profile.provider, str(model_override).strip(), profile.key)
        return profile
    if source == "project":
        from core.llm_client import _load_credentials
        key, url, model = _load_credentials()
        if not key or url != "https://api.deepseek.com":
            raise RuntimeError("Project DeepSeek profile not configured.")
        return Profile("deepseek", str(model_override).strip() if model_override else model, key)
    return None


@contextmanager
def count_calls(log, remaining, min_gap, clock):
    """Observe the real transport, including any built-in repair. No replacement replies."""
    from core import part_intake
    send = part_intake._complete

    def counted(*args, **kwargs):
        if log["calls"] >= remaining:
            log["provider_error"] = "budget_limit"
            raise part_intake.ProviderError("Request limit", "budget_limit")
        if clock:
            time.sleep(max(0, min_gap - (time.monotonic() - clock[0])))
        clock[:] = [time.monotonic()]
        log["calls"] += 1
        start = time.perf_counter()
        try:
            reply = send(*args, **kwargs)
            log["responses"].append(reply)
            return reply
        except part_intake.ProviderError as exc:
            log["provider_error"] = exc.code
            cause = exc.__context__
            if isinstance(cause, HTTPError) and cause.code == 429:
                # Keep only bounded category markers. Never persist headers or raw error bodies.
                hint = cause.headers.get("Retry-After", "")
                if hint.isdecimal():
                    log["retry_after_s"] = int(hint)
                try:
                    detail = cause.read(8192).decode("utf-8", errors="replace").casefold()
                except OSError:
                    detail = ""
                log["limit_terms"] = [w for w in (
                    "quota", "tpm", "rpm", "token", "daily", "hour", "minute", "balance",
                    "并发", "余额", "次数", "分钟", "每日", "额度", "频率", "繁忙") if w in detail]
            raise
        finally:
            log["call_seconds"].append(round(time.perf_counter() - start, 3))

    with patch.object(part_intake, "_complete", counted):
        yield


def evaluate(client, case, profile, log, *, verify_repair=False):
    def post(path, payload, ai=False):
        headers = {}
        if ai and profile:
            payload = dict(payload, provider=profile.provider, model=profile.model)
            headers = {"Authorization": profile.authorization, "X-AIMR-AI-Settings": "1"}
        response = client.post("/api/" + path, json=payload, headers=headers)
        log["requests"].append([path, response.status_code])
        if response.status_code != 200:
            log["error"] = response.json().get("detail", "HTTP error")
            return {}
        return response.json()

    if case["kind"] in ("dialog", "route_stop"):
        result = post("workbench/intake", {"text": case["prompt"]}, True)
        if not result:
            return "request_failed"
        log["draft"] = {k: result.get(k) for k in ("family", "family_source", "parsed", "issues", "question")}
        if case["kind"] == "route_stop":
            return "rejected" if result.get("issues") else "unsupported_routed"
        log["route_ok"] = result.get("family") == case["family"] and not result.get("issues")
        log["parsed_ok"] = result.get("parsed") == case["initial"]
        if not log["route_ok"]:
            return "route_failed"
        path = "part-tasks/" + result["task_id"]
        log["questions"] = []
        for field, value in case["answers"].items():
            question = result.get("question") or {}
            log["questions"].append(question.get("field"))
            if question.get("field") != field:
                return "wrong_question"
            result = post(path + "/answer", {"field": field, "answer": f"{value} mm"})
        if not log["parsed_ok"] or result.get("parsed") != {**case["initial"], **case["answers"]} or result.get("question"):
            return "wrong_dims"
        confirmed = post(path + "/confirm", {"parameters": result["parsed"]})
        if not confirmed:
            return "confirm_failed"
        built = post(path + "/occ-build", {"version": confirmed["plan_version"]})
    else:
        result = post("llm", {"text": case["prompt"]}, True)
        if not result:
            return "request_failed"
        log["plan"] = result
        status = result.get("protocol_status")
        ready = (result.get("spec_card") or {}).get("ready_to_build")
        if case["kind"] == "clarify":
            if status == "clarify_required" and ready is False and result.get("instruction") is None:
                reason = " ".join(b["message"] for b in result.get("clarify_blockers", []))
                return "asked" if re.search(case["topic"], reason, re.I) else "unclear_stop"
            return "unsafe_ready" if status == "ready_to_build" or ready else "unclear_stop"
        if not (status == "ready_to_build" and ready is True and result.get("instruction")):
            return "plan_blocked"
        if verify_repair:
            built = post(
                "workbench/occ-build-verify",
                {
                    "instruction": result["instruction"],
                    "requirements_text": case["prompt"],
                    "auto_repair": bool(profile),
                    "max_repair_rounds": 2,
                },
                ai=bool(profile),
            )
        else:
            built = post("workbench/occ-build", {"instruction": result["instruction"]})

    log["build"] = {
        k: built.get(k)
        for k in (
            "accepted", "step", "step_sha256", "dims_mm", "built_ops", "warnings",
            "repaired", "repair_rounds", "acceptance", "initial_attempt", "repair_history",
        )
        if k in built
    }
    if built.get("accepted") is not True or not built.get("step"):
        return "build_failed"
    step = Path(built["step"])
    if not step.resolve().is_relative_to(Path(os.environ["AIMR_DATA_DIR"]).resolve()):
        raise RuntimeError("output outside isolated task directory")
    if hashlib.sha256(step.read_bytes()).hexdigest() != built["step_sha256"]:
        raise RuntimeError("STEP digest mismatch")
    return "exported"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", choices=("saved", "project"), help="Opt in to external calls for the synthetic prompts only.")
    parser.add_argument("--model", default=None, help="Optional model name override for the selected profile.")
    parser.add_argument("--tag", default=None, help="Optional output subfolder name under --out (defaults to source).")
    parser.add_argument("--round", type=int, choices=(1, 2), default=1, help="Frozen blind benchmark round (1 or 2).")
    parser.add_argument("--fixture", type=Path, default=None, help="Optional custom frozen fixture path.")
    parser.add_argument("--fixture-sha", default=None, help="Expected LF SHA-256 for custom fixture.")
    parser.add_argument("--verify-repair", action="store_true", help="Enable post-build STEP acceptance & bounded AI repair loop on free cases.")
    parser.add_argument("--limit", type=int, default=None, help="Override maximum external provider call budget.")
    parser.add_argument("--only", nargs="+", help="Subset of case IDs. Existing results are retained.")
    parser.add_argument("--resume-rate-limit", action="store_true", help="Retry a rate-limited case once, retaining the first record.")
    parser.add_argument("--interval", type=float, default=0, help="Minimum seconds between provider calls.")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    fixture_path, fixture_sha = resolve_fixture(args.round, args.fixture, args.fixture_sha)
    cases = load_cases(fixture_path, fixture_sha)
    call_limit = int(args.limit) if args.limit is not None else (16 if args.verify_repair else LIMIT)
    out_root = args.out or (ROOT / ("output/blind_r2_v442_20261213" if args.round == 2 else "output/blind_v441_20261213"))
    if args.only and set(args.only) - {c["id"] for c in cases}:
        parser.error("Unknown case ID")
    tag = args.tag or (args.live or "local")
    dest = (out_root / tag).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    os.environ["AIMR_DATA_DIR"] = str(dest / "data")
    os.environ["AIMR_OFFLINE"] = "1"  # Disable update checks. Only explicit provider calls below.
    from fastapi.testclient import TestClient
    import run_web
    from core import workbench_version
    profile = profile_for(args.live, model_override=args.model)
    fp = workbench_version.code_fingerprint(ROOT)
    identity = dict(source=args.live or "local", version=run_web.app.version, code=fp, fixture=fixture_sha,
                    provider=profile.provider if profile else None, model=profile.model if profile else None,
                    verify_repair=bool(args.verify_repair))
    used = 0
    clock = []
    paths = {}
    for case in cases:
        path = dest / (case["id"] + ".json")
        paths[case["id"]] = path
        for prior_path in (path, path.with_suffix(".retry.json")):
            if not prior_path.is_file():
                continue
            prior = json.loads(prior_path.read_text("utf-8"))
            if prior["identity"] != identity:
                raise ValueError("Choose a new output directory for a different build or provider")
            used += prior["calls"]
            if args.resume_rate_limit and prior.get("provider_error") == "rate_limit":
                paths[case["id"]] = path.with_suffix(".retry.json")
    print("MODEL", identity["provider"], identity["model"], fp[:12], "round", args.round, "verify_repair", bool(args.verify_repair), "previous calls", used, flush=True)
    with TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50001)) as client:
        for case in cases:
            if not profile and case["kind"] not in ("dialog", "route_stop"):
                continue
            if args.only and case["id"] not in args.only:
                continue
            path = paths[case["id"]]
            if path.exists() or used >= call_limit:
                continue
            log = dict(id=case["id"], identity=identity, calls=0, call_seconds=[], responses=[], requests=[])
            start = time.perf_counter()
            with count_calls(log, call_limit - used if profile else 0, args.interval, clock):
                log["outcome"] = evaluate(client, case, profile, log, verify_repair=bool(args.verify_repair))
            log["seconds"] = round(time.perf_counter() - start, 3)
            used += log["calls"]
            encoded = json.dumps(log, ensure_ascii=False, indent=2)
            if profile and profile.key in encoded:
                raise RuntimeError("Unsafe response rejected")
            with path.open("x", encoding="utf-8") as f:
                f.write(encoded + "\n")
            print("RESULT", case["id"], log["outcome"], log.get("provider_error", "-"),
                  log["calls"], log["seconds"],
                  f"repaired={log.get('build', {}).get('repaired', False)}",
                  f"repair_rounds={log.get('build', {}).get('repair_rounds', 0)}",
                  flush=True)
            if log.get("provider_error") not in (None, "invalid_response"):
                return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
