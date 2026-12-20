"""Pure-Python job runtime for the HairDeck Blender extension.

This module deliberately has no dependency on bpy: the Blender side only
snapshots JobManager state from bpy.app.timers, while a worker thread runs the
official HairDeck CLI and collects its output.  It can therefore be tested with
a regular Python interpreter.
"""
from __future__ import annotations

import copy
import json
import os
import re
import statistics
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

EXTENSION_ID = "hairdeck_hair_cards"
JOB_ID_PREFIX = "hd-b"
MAX_SEED = 2147483647


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _expand(value):
    return os.path.expanduser(os.path.expandvars(str(value or "").strip().strip('"')))


def default_repo_root():
    env = os.environ.get("HAIRDECK_REPO")
    if env:
        return env
    if os.name == "nt":
        return r"D:\AI\HairDeck"
    return str(Path.home() / "HairDeck")


def _resolve_inside(base, value):
    p = Path(_expand(value))
    if not p.is_absolute():
        p = Path(base) / p
    return p


def find_managed_blender(repo_root):
    """Return the managed Blender executable shipped by HairDeck, if present."""
    third = Path(repo_root) / "workspace" / "third_party" / "blender"
    if not third.is_dir():
        return ""
    for child in sorted(third.iterdir(), key=lambda p: p.name, reverse=True):
        if not child.is_dir() or not child.name.lower().startswith("blender-"):
            continue
        cand = child / ("blender.exe" if os.name == "nt" else "blender")
        if cand.is_file():
            return str(cand)
    return ""


def normalize_paths(repo_root="", python_exe="", blender_exe="", output_root=""):
    repo = Path(_expand(repo_root or default_repo_root())).resolve()
    if python_exe and str(python_exe).strip():
        python_path = _resolve_inside(repo, python_exe).resolve()
    else:
        venv_py = Path(".venv") / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        python_path = (repo / venv_py).resolve()
    if blender_exe and str(blender_exe).strip():
        blender_path = _resolve_inside(repo, blender_exe).resolve()
    else:
        found = find_managed_blender(repo)
        blender_path = Path(found).resolve() if found else Path("")
    output = (_resolve_inside(repo, output_root) if output_root and str(output_root).strip()
              else repo / "plugin_data" / "blender_jobs").resolve()
    return {
        "repoRoot": str(repo),
        "pythonExe": str(python_path),
        "blenderExe": str(blender_path) if str(blender_path) else "",
        "workspaceRoot": str(repo / "workspace"),
        "outputRoot": str(output),
        "jobsDir": str(output / "jobs"),
    }


def _weight_file(workspace, rel):
    return Path(workspace) / "third_party" / "weights" / rel


def inspect_environment(repo_root="", python_exe="", blender_exe="", output_root=""):
    """Cheap file-existence readiness check (does not import torch)."""
    paths = normalize_paths(repo_root, python_exe, blender_exe, output_root)
    repo = Path(paths["repoRoot"])
    ws = Path(paths["workspaceRoot"])
    p = Path(paths["pythonExe"])

    def one(key, label, path, required=True):
        return {"key": key, "label": label, "path": str(path), "ok": Path(path).is_file(), "required": required}

    checks = [
        one("repo", "HairDeck repository", repo / "scripts" / "image_to_hair.py"),
        one("script", "HairDeck CLI", repo / "scripts" / "image_to_hair.py"),
        one("python", "HairDeck Python", p),
        one("imageModel", "image_model", ws / "ckpt" / "image_model" / "model.safetensors"),
        one("colorModel", "color_model", ws / "ckpt" / "color_model" / "model.safetensors"),
        one("chainModel", "chain_model", ws / "ckpt" / "chain_model" / "model.safetensors"),
        one("cardVae", "card_vae", ws / "ckpt" / "card_vae" / "model.safetensors"),
        one("birefnet", "BiRefNet matting", _weight_file(ws, "birefnet_matting/model.safetensors")),
        one("sam3", "SAM 3", _weight_file(ws, "sam3/sam3.pt")),
        one("dinov3", "DINOv3", _weight_file(ws, "dinov3/model.safetensors")),
    ]
    blender_ok = bool(paths["blenderExe"]) and Path(paths["blenderExe"]).is_file()
    optional_blender = {"key": "blender", "label": "Managed Blender (VRM only)", "path": paths["blenderExe"], "ok": blender_ok, "required": False}
    required_missing = [c["key"] for c in checks if not c["ok"]]
    missing = [c["key"] for c in checks + [optional_blender] if not c["ok"]]
    return {
        "ready": len(required_missing) == 0,
        "missing": missing,
        "missingRequired": required_missing,
        "checks": checks + [optional_blender],
        "paths": paths,
    }


def format_check_report(repo_root="", python_exe="", blender_exe="", output_root=""):
    env = inspect_environment(repo_root, python_exe, blender_exe, output_root)
    p = env["paths"]
    lines = ["HairDeck Blender extension - environment check", "=" * 46,
             "repoRoot:    " + p["repoRoot"],
             "pythonExe:   " + p["pythonExe"],
             "outputRoot:  " + p["outputRoot"], ""]
    for c in env["checks"]:
        lines.append("[%s] %-30s %s" % ("PASS" if c["ok"] else ("MISS" if c["required"] else "OPT "), c["label"], c["path"]))
    probe = probe_python(p["pythonExe"]) if Path(p["pythonExe"]).is_file() else {"ok": False, "version": ""}
    lines += ["", "Python: " + (probe.get("version") or "unavailable"),
              "RESULT: " + ("READY - generation dependencies present" if env["ready"] else "NOT READY - missing: " + ", ".join(env["missingRequired"]))]
    lines.append("Note: the managed Blender/VRM add-on is optional here; this extension only generates and imports GLB.")
    return "\n".join(lines), env


def probe_python(python_exe, timeout=10):
    """Run python --version; no third-party imports."""
    try:
        p = subprocess.run([python_exe, "--version"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text = (p.stdout or b"").decode("utf-8", "replace").strip()
        return {"ok": p.returncode == 0, "version": text}
    except Exception as exc:  # noqa: BLE001 - report as data
        return {"ok": False, "version": "", "error": str(exc)}


def child_environment(workspace_root, fast=False, base=None):
    env = dict(os.environ if base is None else base)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["HAIRDECK_ROOT"] = str(workspace_root)
    env.pop("HAIRDECK_BLENDER", None)   # let HairDeck pick its managed Blender profile
    env.pop("PYTHONPATH", None)
    if fast:
        env["HAIRDECK_FAST"] = "1"
    else:
        env.pop("HAIRDECK_FAST", None)
    return env


def build_cli_args(python_exe, repo_root, image_path, output_dir, seed, variations, steps, cfg,
                   chains=True, colors=True):
    args = [str(python_exe), str(Path(repo_root) / "scripts" / "image_to_hair.py"), str(image_path),
            "--out", str(output_dir), "--seed", str(int(seed)), "--n", str(int(variations)),
            "--steps", str(int(steps)), "--cfg", str(float(cfg))]
    if not chains:
        args.append("--no-chains")
    if not colors:
        args.append("--no-colors")
    return args


def _atomic_write_json(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _log_tail(path, limit=2000):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > limit:
                f.seek(-limit, os.SEEK_END)
            raw = f.read()
        text = raw.decode("utf-8", "replace").strip()
        return text[-limit:]
    except Exception:
        return ""


def _validate_params(seed, variations, steps, cfg):
    try:
        seed = int(seed)
    except Exception as exc:
        raise ValueError("seed 必须是整数") from exc
    if not (0 <= seed <= MAX_SEED):
        raise ValueError("seed 必须在 0..2147483647 之间")
    try:
        variations = int(variations)
    except Exception as exc:
        raise ValueError("variations 必须是整数") from exc
    if not (1 <= variations <= 4):
        raise ValueError("variations 必须在 1..4 之间")
    if seed + variations - 1 > MAX_SEED:
        raise ValueError("seed + variations - 1 超出上限")
    try:
        steps = int(steps)
    except Exception as exc:
        raise ValueError("steps 必须是整数") from exc
    if not (1 <= steps <= 200):
        raise ValueError("steps 必须在 1..200 之间")
    try:
        cfg = float(cfg)
    except Exception as exc:
        raise ValueError("cfg 必须是数字") from exc
    if not (1.0 <= cfg <= 10.0):
        raise ValueError("cfg 必须在 1.0..10.0 之间")
    return seed, variations, steps, cfg


def _files_from_result_dir(result_dir):
    """Return {seed: {...}} for every seed with at least one GLB in result_dir."""
    rd = Path(result_dir)
    out = {}
    for glb in sorted(rd.glob("hair_seed*.glb")):
        m = re.match(r"hair_seed(\d+)(.*)\.glb$", glb.name)
        if not m:
            continue
        seed = int(m.group(1)); suffix = m.group(2)
        out.setdefault(seed, {})[suffix] = str(glb.resolve())
    return out


def collect_generate_outputs(result_dir, base_seed, variations, info=None, summary_record=None):
    """Build the outputs list (one item per requested seed) from disk."""
    rd = Path(result_dir)
    info = info if isinstance(info, dict) else (_read_json(rd / "info.json", {}) or {})
    by_seed = {}
    for sample in info.get("samples") or []:
        try:
            by_seed[int(sample.get("seed"))] = sample
        except Exception:
            pass
    files = _files_from_result_dir(rd)
    outputs = []
    errors = []
    for seed in range(int(base_seed), int(base_seed) + int(variations)):
        sample = by_seed.get(seed, {})
        f = files.get(seed, {})
        item = {"seed": seed}
        if sample.get("n_cards") is not None:
            item["nCards"] = int(sample.get("n_cards"))
        if sample.get("n_chains") is not None:
            item["nChains"] = int(sample.get("n_chains"))
        mapping = [("glb", ""), ("noheadGlb", "_nohead"), ("chainsGlb", "_chains"), ("noheadChainsGlb", "_nohead_chains")]
        for key, suffix in mapping:
            if f.get(suffix):
                item[key] = f[suffix]
        for key, name in [("cardsJson", "cards_seed%d.json" % seed), ("chainsJson", "chains_seed%d.json" % seed), ("prepPng", "prep.png")]:
            p = rd / name
            if p.is_file():
                item[key] = str(p.resolve())
        if not any(item.get(k) for k in ("glb", "noheadGlb", "chainsGlb", "noheadChainsGlb")):
            errors.append("seed %d 没有生成 GLB" % seed)
        outputs.append(item)
    if errors:
        raise RuntimeError("HairDeck 输出不完整：" + "；".join(errors))
    return outputs


def _read_summary_record(result_dir, image_stem):
    summary = _read_json(Path(result_dir).parent / "summary.json", {}) or {}
    rec = summary.get(image_stem) if isinstance(summary, dict) else None
    if rec is None and isinstance(summary, dict) and len(summary) == 1:
        rec = next(iter(summary.values()))
    return rec if isinstance(rec, dict) else {}


def _finish_success(job_id, job_dir, image_stem, params, result_dir):
    rd = Path(result_dir)
    info = _read_json(rd / "info.json", {}) or {}
    summary_rec = _read_summary_record(result_dir, image_stem)
    if summary_rec.get("ok") is False:
        raise RuntimeError("HairDeck 报告生成失败：" + str(summary_rec.get("message") or summary_rec.get("status") or "未给出原因"))
    outputs = collect_generate_outputs(rd, params["seed"], params["variations"], info, summary_rec)
    timings = info.get("timings") or summary_rec.get("timings") or {}
    return outputs, timings


class JobManager:
    """Single active HairDeck job per manager. Never touches bpy or UI state."""

    def __init__(self):
        self._lock = threading.RLock()
        self._job = None
        self._proc = None
        self._thread = None

    # ---- introspection -------------------------------------------------
    def snapshot(self):
        with self._lock:
            return copy.deepcopy(self._job) if self._job is not None else None

    def is_running(self):
        with self._lock:
            return bool(self._job and self._job.get("state") == "running")

    # ---- start ---------------------------------------------------------
    def start(self, *, repo_root="", python_exe="", blender_exe="", output_root="", image_path,
              seed=0, variations=1, steps=50, cfg=2.0, chains=True, colors=True, fast=False,
              include_head_proxy=False, include_chains=True, auto_import=True, scene_name=""):
        seed, variations, steps, cfg = _validate_params(seed, variations, steps, cfg)
        img = Path(_expand(image_path))
        if not str(image_path or "").strip():
            raise ValueError("请先选择人物输入图片")
        if not img.is_absolute():
            img = Path.cwd() / img
        try:
            img = img.resolve()
        except Exception:
            pass
        if not img.is_file():
            raise ValueError("找不到输入图片：" + str(img))
        with self._lock:
            if self._job and self._job.get("state") == "running":
                raise RuntimeError("HairDeck 正忙（任务 %s）。请等待完成或先取消，再启动新任务。" % self._job.get("jobId"))
            env_info = inspect_environment(repo_root, python_exe, blender_exe, output_root)
            if not env_info["ready"]:
                raise RuntimeError("HairDeck 环境未就绪，缺少：" + ", ".join(env_info["missingRequired"]))
            paths = env_info["paths"]
            repo = Path(paths["repoRoot"]); ws = Path(paths["workspaceRoot"]); out_root = Path(paths["outputRoot"])
            jobs_dir = out_root / "jobs"
            jobs_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            job_id = None
            for _ in range(5):
                candidate = "%s-%s-%s" % (JOB_ID_PREFIX, stamp, uuid.uuid4().hex[:6])
                if not (jobs_dir / candidate).exists():
                    job_id = candidate
                    break
            if not job_id:
                raise RuntimeError("无法分配任务目录")
            job_dir = jobs_dir / job_id
            job_dir.mkdir(parents=False, exist_ok=False)
            image_stem = img.stem or "image"
            result_dir = job_dir / image_stem
            log_path = job_dir / "hairdeck.log"
            argv = build_cli_args(paths["pythonExe"], repo, img, job_dir, seed, variations, steps, cfg, chains, colors)
            params = {
                "image": str(img), "seed": seed, "variations": variations, "steps": steps, "cfg": cfg,
                "chains": bool(chains), "colors": bool(colors), "fast": bool(fast),
                "includeHeadProxy": bool(include_head_proxy), "includeChains": bool(include_chains),
                "autoImport": bool(auto_import),
            }
            created = now_iso()
            job = {
                "jobId": job_id, "type": "generate", "state": "running", "sceneName": str(scene_name or ""),
                "createdAt": created, "updatedAt": created, "finishedAt": None, "message": "生成中…",
                "progress": "生成中…", "image": str(img), "imageStem": image_stem, "params": params,
                "jobDir": str(job_dir.resolve()), "resultDir": str(result_dir), "logPath": str(log_path.resolve()),
                "pid": 0, "exitCode": None, "error": None, "timings": None, "outputs": [], "logTail": None,
            }
            _atomic_write_json(job_dir / "job.json", job)
            cmd_line = subprocess.list2cmdline(argv)
            env = child_environment(ws, fast)
            log_file = open(log_path, "ab", buffering=0)
            log_file.write(("[blender-hairdeck] %s job=%s\n[cmd] %s\n" % (created, job_id, cmd_line)).encode("utf-8"))
            try:
                proc = subprocess.Popen(argv, cwd=str(repo), env=env, stdin=subprocess.DEVNULL,
                                        stdout=log_file, stderr=subprocess.STDOUT,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception as exc:
                log_file.write(("[blender-hairdeck] spawn failed: %s\n" % exc).encode("utf-8"))
                log_file.close()
                job["state"] = "failed"; job["message"] = "无法启动 HairDeck 子进程：" + str(exc)
                job["error"] = job["message"]; job["finishedAt"] = now_iso(); job["updatedAt"] = job["finishedAt"]
                _atomic_write_json(job_dir / "job.json", job)
                self._job = job
                raise RuntimeError(job["message"]) from exc
            job["pid"] = proc.pid
            _atomic_write_json(job_dir / "job.json", job)
            thread = threading.Thread(target=self._run_job, args=(job_id, job_dir, proc, log_file),
                                      name="HairDeckJob-" + job_id, daemon=True)
            self._job = job; self._proc = proc; self._thread = thread
            thread.start()
            return copy.deepcopy(job)

    # ---- worker thread -------------------------------------------------
    def _run_job(self, job_id, job_dir, proc, log_file):
        rc = None
        unexpected = None
        try:
            rc = proc.wait()
        except Exception as exc:  # noqa: BLE001
            unexpected = exc
        finally:
            try:
                log_file.close()
            except Exception:
                pass
        with self._lock:
            job = self._job
            if not job or job.get("jobId") != job_id:
                return
            finished = now_iso()
            job["exitCode"] = rc
            job["finishedAt"] = finished
            job["updatedAt"] = finished
            job["progress"] = ""
            try:
                if unexpected is not None:
                    raise RuntimeError("等待 HairDeck 进程失败：" + str(unexpected))
                if job.get("cancelRequested"):
                    job["state"] = "cancelled"
                    job["message"] = "已取消（子进程树已终止）。"
                elif rc == 0:
                    outputs, timings = _finish_success(job_id, job_dir, job["imageStem"], job["params"], job["resultDir"])
                    job["outputs"] = outputs
                    job["timings"] = timings
                    job["state"] = "succeeded"
                    total = timings.get("total") if isinstance(timings, dict) else None
                    job["message"] = "生成完成" + ("（管线 %.1f 秒）" % float(total) if isinstance(total, (int, float)) else "") + "。"
                else:
                    job["state"] = "failed"
                    job["message"] = "HairDeck 生成失败（退出码 %s）。请查看日志末尾或 logPath。" % rc
                    job["error"] = job["message"]
            except Exception as exc:  # noqa: BLE001
                job["state"] = "failed"
                job["message"] = str(exc)
                job["error"] = str(exc)
            if job["state"] != "succeeded":
                job["logTail"] = _log_tail(job.get("logPath"), 2000)
            job["pid"] = 0
            try:
                _atomic_write_json(Path(job_dir) / "job.json", job)
            except Exception:
                pass

    # ---- cancel --------------------------------------------------------
    def cancel(self):
        with self._lock:
            job = self._job
            if not job or job.get("state") != "running":
                return False
            job["cancelRequested"] = True
            job["message"] = "正在取消…"
            job["progress"] = "取消中…"
            job["updatedAt"] = now_iso()
            pid = int(job.get("pid") or 0)
            proc = self._proc
            job_dir = job.get("jobDir")
        try:
            _atomic_write_json(Path(job_dir) / "job.json", job)
        except Exception:
            pass
        try:
            if os.name == "nt" and pid > 0:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            elif proc is not None:
                proc.terminate()
        except Exception:
            try:
                if proc is not None:
                    proc.kill()
            except Exception:
                pass
        return True


def choose_glb(output, include_head_proxy=False, include_chains=True):
    """Pick the requested GLB variant from one outputs item, with safe fallback."""
    preferred = []
    if include_chains:
        preferred.append("chainsGlb" if include_head_proxy else "noheadChainsGlb")
    preferred.append("glb" if include_head_proxy else "noheadGlb")
    preferred += ["chainsGlb", "noheadChainsGlb", "glb", "noheadGlb"]
    for key in preferred:
        value = output.get(key)
        if value and os.path.isfile(value):
            return value
    return ""


def selected_glbs(job, include_head_proxy=False, include_chains=True):
    files = []
    for out in (job or {}).get("outputs") or []:
        p = choose_glb(out, include_head_proxy, include_chains)
        if p:
            files.append(p)
    return files


def seed_from_filename(path):
    m = re.search(r"hair_seed(\d+)", Path(path).name)
    return int(m.group(1)) if m else None


def format_summary(job):
    """Short human-readable result summary for Blender reports."""
    job = job or {}
    outs = job.get("outputs") or []
    parts = []
    for o in outs:
        bits = ["seed %s" % o.get("seed")]
        if o.get("nCards") is not None: bits.append("%s cards" % o.get("nCards"))
        if o.get("nChains") is not None: bits.append("%s chains" % o.get("nChains"))
        parts.append(" / ".join(bits))
    total = (job.get("timings") or {}).get("total")
    suffix = (" — pipeline %.1fs" % float(total)) if isinstance(total, (int, float)) else ""
    return "; ".join(parts) + suffix if parts else ""
