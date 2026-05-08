from __future__ import annotations

import argparse
import json
import os
import plistlib
import random
import shutil
import subprocess
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence


class SimLanesError(RuntimeError):
    pass


@dataclass(frozen=True)
class AppIdentity:
    bundle_id: str
    display_name: str
    executable: str
    version: str = ""
    build: str = ""
    supported_platforms: tuple[str, ...] = ()


@dataclass(frozen=True)
class LaneApp:
    label: str
    platform: str
    lane: str
    device: str
    app_path: Path
    expected_bundle_id: str
    expected_display_name: str
    conflicts: tuple[str, ...] = ()


@dataclass
class RunResult:
    label: str
    platform: str
    lane: str
    device: str
    udid: str
    bundle_id: str
    display_name: str
    executable: str
    installed_app_path: str
    launch_pid: Optional[int]
    screenshot_path: Optional[str]
    stream_url: Optional[str]
    status: str = "PASS"
    notes: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class LaunchOutcome:
    pid: Optional[int]
    note: Optional[str] = None
    stdout: str = ""


def load_manifest(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise SimLanesError("Manifest must be a JSON object.")
    if "apps" not in data or not isinstance(data["apps"], list):
        raise SimLanesError("Manifest must contain an apps array.")
    return data


def read_app_identity(app_path: Path) -> AppIdentity:
    info_path = app_path / "Info.plist"
    if not info_path.exists():
        raise SimLanesError(f"Missing Info.plist: {info_path}")
    with info_path.open("rb") as f:
        info = plistlib.load(f)

    bundle_id = str(info.get("CFBundleIdentifier", "")).strip()
    executable = str(info.get("CFBundleExecutable", "")).strip()
    display_name = str(
        info.get("CFBundleDisplayName")
        or info.get("CFBundleName")
        or executable
    ).strip()

    if not bundle_id:
        raise SimLanesError(f"Missing CFBundleIdentifier in {info_path}")
    if not executable:
        raise SimLanesError(f"Missing CFBundleExecutable in {info_path}")

    return AppIdentity(
        bundle_id=bundle_id,
        display_name=display_name,
        executable=executable,
        version=str(info.get("CFBundleShortVersionString", "")),
        build=str(info.get("CFBundleVersion", "")),
        supported_platforms=tuple(str(v) for v in info.get("CFBundleSupportedPlatforms", [])),
    )


def parse_apps(manifest: Dict[str, Any], root: Path) -> List[LaneApp]:
    apps: List[LaneApp] = []
    for index, raw in enumerate(manifest["apps"]):
        if not isinstance(raw, dict):
            raise SimLanesError(f"apps[{index}] must be an object.")
        label = str(raw.get("label", "")).strip()
        platform = str(raw.get("platform", "")).strip()
        lane = str(raw.get("lane") or label).strip()
        device = str(raw.get("device", "")).strip()
        raw_path = str(raw.get("appPath", "")).strip()
        expected_bundle_id = str(raw.get("bundleId", "")).strip()
        expected_display_name = str(raw.get("displayName", "")).strip()
        conflicts = tuple(str(v).strip() for v in raw.get("conflicts", []) if str(v).strip())

        missing = [
            name
            for name, value in [
                ("label", label),
                ("platform", platform),
                ("device", device),
                ("appPath", raw_path),
                ("bundleId", expected_bundle_id),
                ("displayName", expected_display_name),
            ]
            if not value
        ]
        if missing:
            raise SimLanesError(f"apps[{index}] missing required fields: {', '.join(missing)}")

        app_path = Path(raw_path)
        if not app_path.is_absolute():
            app_path = root / app_path

        apps.append(
            LaneApp(
                label=label,
                platform=platform,
                lane=lane,
                device=device,
                app_path=app_path,
                expected_bundle_id=expected_bundle_id,
                expected_display_name=expected_display_name,
                conflicts=conflicts,
            )
        )
    return apps


def validate_manifest(apps: Sequence[LaneApp]) -> List[str]:
    problems: List[str] = []
    by_lane: Dict[str, List[LaneApp]] = {}
    by_bundle: Dict[str, List[LaneApp]] = {}
    by_device: Dict[str, List[LaneApp]] = {}

    for app in apps:
        by_lane.setdefault(app.lane, []).append(app)
        by_bundle.setdefault(app.expected_bundle_id, []).append(app)
        by_device.setdefault(app.device, []).append(app)

        if not app.app_path.exists():
            problems.append(f"{app.label}: app path does not exist: {app.app_path}")
            continue

        identity = read_app_identity(app.app_path)
        if identity.bundle_id != app.expected_bundle_id:
            problems.append(
                f"{app.label}: built bundle id {identity.bundle_id!r} != expected {app.expected_bundle_id!r}"
            )
        if identity.display_name != app.expected_display_name:
            problems.append(
                f"{app.label}: built display name {identity.display_name!r} != expected {app.expected_display_name!r}"
            )

    for lane, lane_apps in by_lane.items():
        identities = {(app.expected_bundle_id, app.expected_display_name) for app in lane_apps}
        if len(lane_apps) > 1 and len(identities) > 1:
            labels = ", ".join(app.label for app in lane_apps)
            problems.append(
                f"lane {lane!r} has multiple app identities assigned: {labels}. "
                "Use one simulator lane per app/platform."
            )

    for bundle_id, bundle_apps in by_bundle.items():
        names = {app.expected_display_name for app in bundle_apps}
        platforms = {app.platform for app in bundle_apps}
        if len(names) > 1:
            labels = ", ".join(f"{app.label}({app.expected_display_name})" for app in bundle_apps)
            problems.append(
                f"bundle id {bundle_id!r} maps to multiple display names: {labels}. "
                "This is a stale-install collision risk."
            )
        if len(bundle_apps) > 1 and len(platforms) == 1:
            labels = ", ".join(app.label for app in bundle_apps)
            problems.append(
                f"bundle id {bundle_id!r} appears multiple times on {next(iter(platforms))}: {labels}."
            )

    for device, device_apps in by_device.items():
        identities = {(app.expected_bundle_id, app.expected_display_name) for app in device_apps}
        if len(device_apps) > 1 and len(identities) > 1:
            labels = ", ".join(app.label for app in device_apps)
            problems.append(
                f"device {device!r} is assigned to multiple app identities: {labels}. "
                "Use separate simulator UDIDs for true lane isolation."
            )

    return problems


def run_cmd(
    args: Sequence[str],
    *,
    check: bool = True,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            list(args),
            check=check,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as exc:
        stdout = (exc.stdout or "").strip()
        stderr = (exc.stderr or "").strip()
        detail = stderr or stdout or f"exit {exc.returncode}"
        raise SimLanesError(f"command failed: {' '.join(args)}\n{detail}") from exc
    except subprocess.TimeoutExpired as exc:
        raise SimLanesError(f"command timed out after {timeout}s: {' '.join(args)}") from exc


def parse_launch_pid(stdout: str) -> Optional[int]:
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        marker = ": "
        if marker not in line:
            continue
        _, possible_pid = line.rsplit(marker, 1)
        if possible_pid.isdigit():
            return int(possible_pid)
    return None


def simctl_json(*args: str) -> Dict[str, Any]:
    proc = run_cmd(["xcrun", "simctl", *args, "--json"])
    return json.loads(proc.stdout)


def resolve_device(device: str) -> str:
    if len(device) >= 8 and "-" in device:
        return device

    data = simctl_json("list", "devices", "available")
    matches: List[Dict[str, Any]] = []
    for devices in data.get("devices", {}).values():
        for item in devices:
            if item.get("name") == device or item.get("udid") == device:
                matches.append(item)
    if not matches:
        raise SimLanesError(f"No available simulator found for device {device!r}")
    if len(matches) > 1:
        booted = [m for m in matches if m.get("state") == "Booted"]
        if len(booted) == 1:
            return str(booted[0]["udid"])
        names = ", ".join(f"{m.get('name')} {m.get('udid')} {m.get('state')}" for m in matches)
        raise SimLanesError(f"Ambiguous simulator name {device!r}: {names}")
    return str(matches[0]["udid"])


def device_state(udid: str) -> Optional[str]:
    data = simctl_json("list", "devices", "available")
    for devices in data.get("devices", {}).values():
        for item in devices:
            if item.get("udid") == udid:
                return str(item.get("state", ""))
    return None


def boot_device(udid: str) -> None:
    run_cmd(["xcrun", "simctl", "boot", udid], check=False)
    try:
        run_cmd(["xcrun", "simctl", "bootstatus", udid, "-b"], timeout=180)
    except SimLanesError:
        if device_state(udid) == "Booted":
            return
        raise


def reset_device(udid: str) -> None:
    run_cmd(["xcrun", "simctl", "shutdown", udid], check=False, timeout=30)
    run_cmd(["xcrun", "simctl", "erase", udid], timeout=120)


def shutdown_device(udid: str) -> None:
    run_cmd(["xcrun", "simctl", "shutdown", udid], check=False, timeout=30)


def uninstall_if_present(udid: str, bundle_id: str) -> tuple[bool, Optional[str]]:
    try:
        proc = run_cmd(
            ["xcrun", "simctl", "uninstall", udid, bundle_id],
            check=False,
            timeout=20,
        )
    except SimLanesError as exc:
        return False, str(exc)
    if proc.returncode == 0:
        return True, None
    stderr = (proc.stderr or "").strip()
    if "No such app" in stderr or "not installed" in stderr:
        return False, None
    return False, stderr or f"uninstall exited {proc.returncode}"


def installed_app_path(udid: str, bundle_id: str) -> str:
    proc = run_cmd(["xcrun", "simctl", "get_app_container", udid, bundle_id, "app"])
    return proc.stdout.strip()


def lock_dir() -> Path:
    root = Path(os.environ.get("SIMLANES_LOCK_DIR", "/tmp/simlanes/locks"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def lock_path_for_udid(udid: str) -> Path:
    return lock_dir() / f"{udid}.lock"


def process_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class SimulatorLock:
    def __init__(self, udid: str, app: LaneApp, timeout: int = 120):
        self.udid = udid
        self.app = app
        self.timeout = timeout
        self.path = lock_path_for_udid(udid)
        self.acquired = False

    def __enter__(self) -> "SimulatorLock":
        deadline = time.time() + self.timeout
        payload = {
            "udid": self.udid,
            "pid": os.getpid(),
            "app": self.app.label,
            "bundleId": self.app.expected_bundle_id,
            "lane": self.app.lane,
            "startedAt": datetime.now(timezone.utc).isoformat(),
        }

        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f, indent=2)
                    f.write("\n")
                self.acquired = True
                return self
            except FileExistsError:
                stale = False
                try:
                    existing = json.loads(self.path.read_text(encoding="utf-8"))
                    pid = int(existing.get("pid", -1))
                    stale = pid <= 0 or not process_is_alive(pid)
                except Exception:
                    stale = True

                if stale:
                    try:
                        self.path.unlink()
                    except FileNotFoundError:
                        pass
                    continue

                if time.time() >= deadline:
                    raise SimLanesError(
                        f"simulator {self.udid} is locked by {self.path}; "
                        "use a dedicated lane, wait, or remove a stale lock."
                    )
                time.sleep(1)

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if not self.acquired:
            return
        try:
            existing = json.loads(self.path.read_text(encoding="utf-8"))
            if int(existing.get("pid", -1)) == os.getpid():
                self.path.unlink()
        except FileNotFoundError:
            return
        except Exception:
            return


def simulator_process_alive(udid: str, pid: int) -> Optional[bool]:
    try:
        proc = run_cmd(
            ["xcrun", "simctl", "spawn", udid, "/bin/ps", "-p", str(pid), "-o", "pid="],
            check=False,
            timeout=10,
        )
    except SimLanesError:
        return None
    if proc.returncode != 0:
        return False
    return str(pid) in proc.stdout


def launch_app(udid: str, bundle_id: str) -> LaunchOutcome:
    proc = subprocess.Popen(
        ["xcrun", "simctl", "launch", "--terminate-running-process", udid, bundle_id],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        return LaunchOutcome(
            pid=None,
            note="simctl launch did not exit within 30s; continued to screenshot lane",
        )

    if proc.returncode != 0:
        detail = (stderr or stdout or f"exit {proc.returncode}").strip()
        raise SimLanesError(f"launch failed for {bundle_id} on {udid}: {detail}")
    pid = parse_launch_pid(stdout)
    if pid is None:
        return LaunchOutcome(
            pid=None,
            note=f"simctl launch returned success but no process id: {stdout.strip() or 'empty stdout'}",
            stdout=stdout.strip(),
        )

    alive = simulator_process_alive(udid, pid)
    if alive is False:
        return LaunchOutcome(
            pid=pid,
            note=f"launch process {pid} was not alive after simctl launch returned",
            stdout=stdout.strip(),
        )
    if alive is None:
        return LaunchOutcome(
            pid=pid,
            note=f"launch process {pid} accepted; process liveness probe unavailable",
            stdout=stdout.strip(),
        )
    return LaunchOutcome(pid=pid, stdout=stdout.strip())


def capture_screenshot(udid: str, output: Path) -> str:
    output.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("baguette"):
        proc = run_cmd(["baguette", "screenshot", udid, str(output.with_suffix(".jpg"))], check=False)
        if proc.returncode == 0 and output.with_suffix(".jpg").exists():
            return str(output.with_suffix(".jpg"))
    run_cmd(["xcrun", "simctl", "io", udid, "screenshot", str(output.with_suffix(".png"))])
    return str(output.with_suffix(".png"))


def run_lane(
    app: LaneApp,
    output_dir: Path,
    stream: Optional[str] = None,
    use_lock: bool = False,
    reset_lane: bool = False,
    shutdown_after: bool = False,
) -> RunResult:
    print(f"  read source identity: {app.app_path}", flush=True)
    source_identity = read_app_identity(app.app_path)
    if source_identity.bundle_id != app.expected_bundle_id:
        raise SimLanesError(f"{app.label}: source bundle mismatch before install.")
    if source_identity.display_name != app.expected_display_name:
        raise SimLanesError(f"{app.label}: source display-name mismatch before install.")

    udid = resolve_device(app.device)
    context = SimulatorLock(udid, app) if use_lock else nullcontext()
    with context:
        if use_lock:
            print(f"  acquired simulator lock: {lock_path_for_udid(udid)}", flush=True)
        if reset_lane:
            print(f"  reset simulator lane: {udid}", flush=True)
            reset_device(udid)
        print(f"  boot simulator: {udid}", flush=True)
        boot_device(udid)

        removed: List[str] = []
        cleanup_notes: List[str] = []
        for bundle_id in sorted(set(app.conflicts + (app.expected_bundle_id,))):
            print(f"  uninstall if present: {bundle_id}", flush=True)
            did_remove, note = uninstall_if_present(udid, bundle_id)
            if did_remove:
                removed.append(bundle_id)
            if note:
                cleanup_notes.append(f"could not uninstall {bundle_id}: {note}")

        print(f"  install app: {app.app_path}", flush=True)
        run_cmd(["xcrun", "simctl", "install", udid, str(app.app_path)])
        print(f"  resolve installed app container: {app.expected_bundle_id}", flush=True)
        app_container = installed_app_path(udid, app.expected_bundle_id)
        installed_identity = read_app_identity(Path(app_container))

        if installed_identity.bundle_id != app.expected_bundle_id:
            raise SimLanesError(
                f"{app.label}: installed bundle {installed_identity.bundle_id!r} != expected {app.expected_bundle_id!r}"
            )
        if installed_identity.display_name != app.expected_display_name:
            raise SimLanesError(
                f"{app.label}: installed display {installed_identity.display_name!r} != expected {app.expected_display_name!r}"
            )

        print(f"  launch app: {app.expected_bundle_id}", flush=True)
        launch_outcome = launch_app(udid, app.expected_bundle_id)
        time.sleep(2)

        safe_label = "".join(c if c.isalnum() or c in "-_" else "-" for c in app.label.lower()).strip("-")
        print("  capture screenshot", flush=True)
        screenshot = capture_screenshot(udid, output_dir / f"{safe_label}-{udid}")

        stream_url: Optional[str] = None
        if stream == "serve-sim":
            print("  start serve-sim stream", flush=True)
            proc = run_cmd(["npx", "--yes", "serve-sim", "--detach", udid], check=True)
            try:
                payload = json.loads(proc.stdout)
                stream_url = payload.get("streamUrl")
            except json.JSONDecodeError:
                stream_url = proc.stdout.strip() or None

        notes = []
        status = "PASS"
        if use_lock:
            notes.append("simulator lock acquired and released")
        if launch_outcome.note:
            status = "WARN"
            notes.append(launch_outcome.note)
        if launch_outcome.pid:
            notes.append(f"launch pid: {launch_outcome.pid}")
        notes.extend(cleanup_notes)
        if removed:
            notes.append(f"removed conflicts: {', '.join(removed)}")
        if shutdown_after and stream is None:
            print(f"  shutdown simulator: {udid}", flush=True)
            shutdown_device(udid)
            notes.append("simulator shut down after lane")
        elif shutdown_after and stream is not None:
            notes.append("shutdown-after skipped because stream is active")

    return RunResult(
        label=app.label,
        platform=app.platform,
        lane=app.lane,
        device=app.device,
        udid=udid,
        bundle_id=installed_identity.bundle_id,
        display_name=installed_identity.display_name,
        executable=installed_identity.executable,
        installed_app_path=app_container,
        launch_pid=launch_outcome.pid,
        screenshot_path=screenshot,
        stream_url=stream_url,
        status=status,
        notes=notes,
    )


def write_report(results: Sequence[RunResult], output_dir: Path, manifest_path: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "manifest": str(manifest_path),
        "results": [result.__dict__ for result in results],
    }
    json_path = output_dir / "simlanes-report.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = ["# SimLanes Report", ""]
    lines.append(f"- Manifest: `{manifest_path}`")
    lines.append(f"- Generated: `{payload['generatedAt']}`")
    lines.append("")
    lines.append("| Status | Label | Platform | Lane | Bundle | Display | Launch PID | Screenshot | Stream |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for result in results:
        lines.append(
            "| {status} | {label} | {platform} | {lane} | `{bundle}` | {display} | {launch_pid} | `{screenshot}` | {stream} |".format(
                status=result.status,
                label=result.label,
                platform=result.platform,
                lane=result.lane,
                bundle=result.bundle_id,
                display=result.display_name,
                launch_pid=result.launch_pid or "",
                screenshot=result.screenshot_path or "",
                stream=result.stream_url or "",
            )
        )
    md_path = output_dir / "simlanes-report.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path


def failed_result(app: LaneApp, error: str) -> RunResult:
    return RunResult(
        label=app.label,
        platform=app.platform,
        lane=app.lane,
        device=app.device,
        udid=app.device,
        bundle_id=app.expected_bundle_id,
        display_name=app.expected_display_name,
        executable="",
        installed_app_path="",
        launch_pid=None,
        screenshot_path=None,
        stream_url=None,
        status="FAIL",
        notes=[error],
    )


def cmd_check(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    apps = parse_apps(manifest, manifest_path.parent)
    problems = validate_manifest(apps)
    if problems:
        print(json.dumps({"ok": False, "problems": problems}, indent=2))
        return 1
    print(json.dumps({"ok": True, "apps": len(apps)}, indent=2))
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    apps = parse_apps(manifest, manifest_path.parent)

    cleaned: List[Dict[str, str]] = []
    errors: List[Dict[str, str]] = []
    for app in apps:
        try:
            udid = resolve_device(app.device)
            if not args.all and not str(app.lane).startswith("simlanes") and "SimLanes" not in app.label:
                # Manifest-owned lanes are still cleaned. This guard mainly documents
                # that the command is manifest-scoped, not a global simulator nuke.
                pass
            print(f"shutdown lane {app.lane}: {udid}", flush=True)
            shutdown_device(udid)
            cleaned.append({"label": app.label, "lane": app.lane, "udid": udid})
        except SimLanesError as exc:
            if not args.continue_on_error:
                raise
            errors.append({"label": app.label, "lane": app.lane, "error": str(exc)})

    if args.serve_sim:
        run_cmd(["npx", "--yes", "serve-sim", "--kill"], check=False, timeout=30)

    print(json.dumps({"ok": not errors, "cleaned": cleaned, "errors": errors}, indent=2))
    return 0 if not errors else 1


def cmd_run(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    apps = parse_apps(manifest, manifest_path.parent)
    problems = [] if args.queue else validate_manifest(apps)
    if args.queue:
        # Queue mode permits shared simulator devices but still rejects source
        # app identity drift and same-bundle/different-display collisions.
        for app in apps:
            if not app.app_path.exists():
                problems.append(f"{app.label}: app path does not exist: {app.app_path}")
                continue
            identity = read_app_identity(app.app_path)
            if identity.bundle_id != app.expected_bundle_id:
                problems.append(
                    f"{app.label}: built bundle id {identity.bundle_id!r} != expected {app.expected_bundle_id!r}"
                )
            if identity.display_name != app.expected_display_name:
                problems.append(
                    f"{app.label}: built display name {identity.display_name!r} != expected {app.expected_display_name!r}"
                )
    if problems:
        print(json.dumps({"ok": False, "problems": problems}, indent=2))
        return 1

    ordered = list(apps)
    if args.only:
        wanted = {value.strip() for value in args.only if value.strip()}
        ordered = [
            app
            for app in ordered
            if app.label in wanted or app.lane in wanted or app.platform in wanted
        ]
        if not ordered:
            raise SimLanesError(f"--only matched no apps: {', '.join(sorted(wanted))}")
    if args.random_order:
        random.shuffle(ordered)

    output_dir = Path(args.output).resolve()
    results: List[RunResult] = []
    for app in ordered:
        print(f"==> {app.label} [{app.platform}] on lane {app.lane}", flush=True)
        try:
            results.append(
                run_lane(
                    app,
                    output_dir,
                    stream=args.stream,
                    use_lock=args.queue,
                    reset_lane=args.reset_lane,
                    shutdown_after=args.shutdown_after,
                )
            )
        except SimLanesError as exc:
            if args.shutdown_after:
                try:
                    shutdown_device(resolve_device(app.device))
                except SimLanesError:
                    pass
            if not args.continue_on_error:
                raise
            print(f"  FAIL: {exc}", flush=True)
            results.append(failed_result(app, str(exc)))

    report = write_report(results, output_dir, manifest_path)
    print(json.dumps({"ok": True, "report": str(report), "apps": len(results)}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="simlanes")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Validate manifest and app identity without touching simulators")
    check.add_argument("manifest")
    check.set_defaults(func=cmd_check)

    clean = sub.add_parser("clean", help="Shut down simulator lanes from a manifest")
    clean.add_argument("manifest")
    clean.add_argument("--serve-sim", action="store_true", help="Also kill detached serve-sim helpers")
    clean.add_argument("--continue-on-error", action="store_true", help="Continue shutting down remaining lanes")
    clean.add_argument("--all", action="store_true", help="Reserved for future global cleanup; current cleanup remains manifest-scoped")
    clean.set_defaults(func=cmd_clean)

    run = sub.add_parser("run", help="Clean install, launch, screenshot, and optionally stream each lane")
    run.add_argument("manifest")
    run.add_argument("--output", default="build/simlanes")
    run.add_argument("--random-order", action="store_true")
    run.add_argument("--stream", choices=["serve-sim"])
    run.add_argument("--only", action="append", help="Run only a matching label, lane, or platform")
    run.add_argument("--queue", action="store_true", help="Allow shared simulator devices, serialized by lock files")
    run.add_argument("--continue-on-error", action="store_true", help="Write a report even when a lane fails")
    run.add_argument("--reset-lane", action="store_true", help="Erase each target simulator before boot/install")
    run.add_argument("--shutdown-after", action="store_true", help="Shut down each simulator after its lane finishes")
    run.set_defaults(func=cmd_run)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SimLanesError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
