from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

from .config import Config
from .llm import create_llm, AnthropicLLM, GeminiLLM, OpenAILLM, ScriptedLLM
from .marshal import Marshal
from .runtime import Runtime

DATA = Path(__file__).parent / "data"


def _load(args, llm=None):
    backend = getattr(args, "backend", None) or "auto"
    if backend == "auto":
        import os
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            backend = "gemini"
        elif os.environ.get("ANTHROPIC_API_KEY"):
            backend = "anthropic"
        elif os.environ.get("OPENAI_API_KEY"):
            backend = "openai"
        else:
            backend = "scripted"

    default_model = "claude-sonnet-5-5" if backend == "anthropic" else ""
    chosen_model = getattr(args, "model", None) or os.environ.get("AEOLUS_MODEL", "") or default_model
    chosen_model_hard = getattr(args, "model_hard", None) or os.environ.get("AEOLUS_MODEL_HARD", "") or chosen_model

    cfg = Config(project=args.project, backend=backend,
                 model=chosen_model,
                 model_hard=chosen_model_hard,
                 max_parallel=getattr(args, "parallel", None) or 3,
                 test_runner=getattr(args, "runner", "auto"),
                 sandbox=getattr(args, "sandbox", "subprocess") or "subprocess",
                 git_mode=bool(getattr(args, "git", False)))
    if cfg.git_mode:
        from .git_integration import check_clean_tree
        check_clean_tree(cfg.project)
    rm = Path(args.roadmap) if getattr(args, "roadmap", None) else (cfg.state / "roadmap.json")
    if not rm.exists():
        rm = DATA / "roadmap.json"
    roadmap = json.loads(rm.read_text(encoding="utf-8"))
    if llm is None:
        try:
            llm = create_llm(cfg, backend=backend, model=chosen_model, model_hard=chosen_model_hard)
        except Exception as e:
            sys.exit(f"cannot start: {e}  (set GEMINI_API_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY, or run with --backend scripted)")
    return cfg, Runtime.build(cfg, llm), roadmap


def cmd_init(a):
    cfg = Config(project=a.project)
    shutil.copy(DATA / "roadmap.json", cfg.state / "roadmap.json")
    specs_dir = cfg.project / "specs"
    specs_dir.mkdir(exist_ok=True)
    src_specs = DATA / "specs"
    if src_specs.exists():
        for sp in src_specs.glob("*"):
            if not (specs_dir / sp.name).exists():
                shutil.copy(sp, specs_dir / sp.name)
    print(f"initialised {cfg.state}\nSpecs loaded into {specs_dir}\n"
          f"Edit {cfg.state/'roadmap.json'} if needed, then run: python -m aeolus.cli run --project {cfg.project} --release R0")


def cmd_run(a):
    cfg, rt, roadmap = _load(a)
    m = Marshal(rt, roadmap)
    rels = a.release.split(",") if a.release != "all" else None
    if getattr(a, "resume", False):
        merged_ids = rt.ledger.merged_tickets()
        for mid in merged_ids:
            if mid in m.book.tickets:
                m.book.tickets[mid].status = "merged"
        print(f"Resuming run: {len(merged_ids)} tickets already merged, skipping.")
    while True:
        s = m.run(rels, a.parallel)
        print(json.dumps(s, indent=1))
        print(rt.queue.digest(m.status_header()))
        if not a.watch or s["all_done"]:
            break
        time.sleep(cfg.watch_poll_s)          # --watch: wait for founder decisions, then resume
        m.sync_queue()


def cmd_digest(a):
    cfg, rt, roadmap = _load(a, llm=_NoLLM())
    print(rt.queue.digest(Marshal(rt, roadmap).status_header(), limit=10_000 if a.all else 15))


def _decide(a, ok):
    cfg, rt, roadmap = _load(a, llm=_NoLLM())
    p = rt.queue.resolve(a.id, ok, a.note or "")
    Marshal(rt, roadmap).sync_queue()
    print(f"{p.id} {p.status}: {p.title}")


def cmd_verify(a):
    cfg, rt, _ = _load(a, llm=_NoLLM())
    ok, bad = rt.ledger.verify()
    prob = rt.oracle.verify()
    print("ledger:", "intact" if ok else f"TAMPERED at seq {bad}", "| oracle:", "intact" if not prob else prob)
    sys.exit(0 if ok and not prob else 1)


def cmd_evidence(a):
    cfg, rt, _ = _load(a, llm=_NoLLM())
    print(json.dumps(rt.ledger.evidence_chain(a.requirement), indent=1))


def cmd_sign(a):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    cfg = Config(project=a.project)
    cand = cfg.state / "releases" / a.release / "candidate.json"
    data = cand.read_bytes()
    if json.loads(data)["state"] != "ready":
        sys.exit("candidate is not ready; refusing to sign")
    key = serialization.load_pem_private_key(Path(a.key).read_bytes(), None)
    sig = key.sign(data)
    cand.with_suffix(".sig").write_bytes(sig)
    print(f"signed {cand} -> {cand.with_suffix('.sig')} ({len(sig)} bytes, Ed25519)")


def cmd_verify_sig(a):
    from cryptography.hazmat.primitives import serialization
    cfg = Config(project=a.project)
    cand = cfg.state / "releases" / a.release / "candidate.json"
    pub = serialization.load_pem_public_key(Path(a.pubkey).read_bytes())
    pub.verify(cand.with_suffix(".sig").read_bytes(), cand.read_bytes())
    print("signature valid")


def cmd_playbooks(a):
    cfg, rt, _ = _load(a, llm=_NoLLM())
    for role in sorted(rt.playbooks.charters):
        rules = rt.playbooks.rules(role)
        print(f"{role}: v{rt.playbooks.version(role)}, {len(rules)} learned rule(s)")
        for r in rules:
            print(f"   [{r['tag']}] {r['text']}")


def cmd_demo(a):
    from .demo.run import run_demo
    run_demo(Path(a.dir) if a.dir else None)


def cmd_ui(a):
    from .ui.server import start_ui_server
    start_ui_server(project_dir=a.project, port=a.port, open_browser=not a.no_browser)


def cmd_specs(a):
    if getattr(a, "specs_cmd", None) == "add":
        from .specs import add_spec
        dest_dir = Path(a.project).resolve() / "specs"
        meta = add_spec(a.file, name=a.name, dest_dir=dest_dir)
        print(f"Added specification '{meta['name']}' ({meta['page_count']} pages, {meta['size_bytes']} bytes, sha256={meta['sha256'][:16]}...) to {dest_dir}")


def cmd_doctor(a):
    from .doctor import run_doctor
    rc = run_doctor(a.project)
    sys.exit(rc)


def cmd_cost(a):
    cfg = Config(project=a.project)
    from .cost import CostTracker
    ct = CostTracker(cfg.state)
    s = ct.summary()
    print("=" * 60)
    print(" AEOLUS COST & TOKEN ACCOUNTING")
    print("=" * 60)
    run_spend_str = f"${s['run_usd']:.4f}" if s.get("run_usd") is not None else "cost unknown"
    daily_spend_str = f"${s['daily_usd']:.4f}" if s.get("daily_usd") is not None else "cost unknown"
    lifetime_spend_str = f"${s['lifetime_usd']:.4f}" if s.get("lifetime_usd") is not None else "cost unknown"
    print(f" Run Tokens:      {s['run_tokens']:,}")
    print(f" Run Spend:       {run_spend_str} (Max: ${s['max_run_usd']:.2f})")
    print(f" Daily Spend:     {daily_spend_str} (Max: ${s['max_day_usd']:.2f})")
    print(f" Lifetime Spend:  {lifetime_spend_str} ({s['lifetime_tokens']:,} tokens)")
    print(f" Kill Switch:     {'[ACTIVE]' if s['kill_switch_active'] else '[INACTIVE]'}")
    print("-" * 60)
    if s["by_ticket"]:
        print(" Spend by Ticket:")
        for t, data in sorted(s["by_ticket"].items(), key=lambda x: x[1]["usd"], reverse=True)[:10]:
            print(f"   {t:<20} {data['tokens']:>8,} tok   ${data['usd']:>7.4f}")
    if s["by_role"]:
        print(" Spend by Role:")
        for r, data in sorted(s["by_role"].items(), key=lambda x: x[1]["usd"], reverse=True):
            print(f"   {r:<20} {data['tokens']:>8,} tok   ${data['usd']:>7.4f}")


class _NoLLM:
    def complete(self, *a, **k):
        raise RuntimeError("this command does not call the LLM")


def main(argv=None):
    ap = argparse.ArgumentParser("aeolus", description="Autonomous multi-agent build system for PhantomLayer Research")
    sp = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        p = sp.add_parser(name, **kw)
        p.set_defaults(fn=fn)
        if name not in ("demo",):
            p.add_argument("--project", default=".")
        return p
    add("init", cmd_init)
    p = add("run", cmd_run)
    p.add_argument("--release", default="all", help="R0,R1,... or all")
    p.add_argument("--parallel", type=int, default=3)
    p.add_argument("--backend", default="auto", choices=["auto", "gemini", "anthropic", "openai", "scripted"],
                   help="LLM backend: auto (detects env key), gemini, anthropic, openai, or scripted")
    p.add_argument("--model"); p.add_argument("--model-hard", dest="model_hard")
    p.add_argument("--runner", default="auto", choices=["auto", "pytest", "mini"])
    p.add_argument("--roadmap"); p.add_argument("--watch", action="store_true")
    p.add_argument("--resume", action="store_true", help="Crash-safe resume: skip completed tickets")
    p.add_argument("--git", action="store_true", help="Git mode: branch/worktree per ticket")
    p.add_argument("--sandbox", default="subprocess", choices=["subprocess", "docker", "podman"],
                   help="Sandbox execution environment")
    p = add("digest", cmd_digest); p.add_argument("--all", action="store_true")
    for n, ok in (("approve", True), ("reject", False)):
        p = add(n, lambda a, ok=ok: _decide(a, ok)); p.add_argument("id"); p.add_argument("--note")
    add("verify", cmd_verify)
    add("doctor", cmd_doctor)
    add("cost", cmd_cost)
    p = add("evidence", cmd_evidence); p.add_argument("requirement")
    p = add("sign", cmd_sign); p.add_argument("--release", required=True); p.add_argument("--key", required=True)
    p = add("verify-sig", cmd_verify_sig); p.add_argument("--release", required=True); p.add_argument("--pubkey", required=True)
    add("playbooks", cmd_playbooks)
    p = add("demo", cmd_demo); p.add_argument("--dir")
    p = add("ui", cmd_ui)
    p.add_argument("--port", type=int, default=8080, help="Port to listen on (default: 8080)")
    p.add_argument("--no-browser", action="store_true", help="Do not automatically open browser")
    p_specs = sp.add_parser("specs", help="Specification management")
    p_specs.add_argument("--project", default=".")
    sub_specs = p_specs.add_subparsers(dest="specs_cmd", required=True)
    p_add = sub_specs.add_parser("add", help="Add a PDF or TXT specification")
    p_add.add_argument("file", help="Path to PDF or TXT file")
    p_add.add_argument("--name", required=True, help="Specification identifier name (e.g. IS-GPS-200N)")
    p_add.add_argument("--project", default=".")
    p_specs.set_defaults(fn=cmd_specs)
    a = ap.parse_args(argv)
    for attr in ("roadmap", "model", "model_hard", "runner", "parallel", "backend"):
        if not hasattr(a, attr):
            setattr(a, attr, None)
    a.fn(a)


if __name__ == "__main__":
    main()
