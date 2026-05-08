from __future__ import annotations

import plistlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from simlanes import (
    SimulatorLock,
    parse_apps,
    parse_launch_pid,
    read_app_identity,
    validate_manifest,
)


def write_app(root: Path, name: str, bundle_id: str, display_name: str, executable: str = "App") -> Path:
    app = root / f"{name}.app"
    app.mkdir()
    with (app / "Info.plist").open("wb") as f:
        plistlib.dump(
            {
                "CFBundleIdentifier": bundle_id,
                "CFBundleDisplayName": display_name,
                "CFBundleExecutable": executable,
                "CFBundleSupportedPlatforms": ["iPhoneSimulator"],
            },
            f,
        )
    return app


def test_read_app_identity_uses_display_name(tmp_path: Path) -> None:
    app = write_app(tmp_path, "ExampleOne", "com.example.example-one", "ExampleOne", "ExampleOneExec")
    identity = read_app_identity(app)
    assert identity.bundle_id == "com.example.example-one"
    assert identity.display_name == "ExampleOne"
    assert identity.executable == "ExampleOneExec"


def test_parse_launch_pid_from_simctl_output() -> None:
    assert parse_launch_pid("com.example.example-one: 12345\n") == 12345


def test_parse_launch_pid_returns_none_for_unexpected_output() -> None:
    assert parse_launch_pid("launch accepted\n") is None


def test_validate_manifest_rejects_built_bundle_mismatch(tmp_path: Path) -> None:
    app = write_app(tmp_path, "Wrong", "com.example.actual", "ExampleOne")
    manifest = {
        "apps": [
            {
                "label": "ExampleOne iOS",
                "platform": "iOS",
                "lane": "example-one-ios",
                "device": "iPhone 17",
                "appPath": str(app),
                "bundleId": "com.example.expected",
                "displayName": "ExampleOne",
            }
        ]
    }
    problems = validate_manifest(parse_apps(manifest, tmp_path))
    assert any("built bundle id" in problem for problem in problems)


def test_validate_manifest_rejects_same_lane_different_apps(tmp_path: Path) -> None:
    example_one = write_app(tmp_path, "ExampleOne", "com.example.example-one", "ExampleOne")
    example_two = write_app(tmp_path, "ExampleTwo", "com.example.example-two", "ExampleTwo")
    manifest = {
        "apps": [
            {
                "label": "ExampleOne iOS",
                "platform": "iOS",
                "lane": "shared-lane",
                "device": "iPhone 17",
                "appPath": str(example_one),
                "bundleId": "com.example.example-one",
                "displayName": "ExampleOne",
            },
            {
                "label": "ExampleTwo iOS",
                "platform": "iOS",
                "lane": "shared-lane",
                "device": "iPhone 17",
                "appPath": str(example_two),
                "bundleId": "com.example.example-two",
                "displayName": "ExampleTwo",
            },
        ]
    }
    problems = validate_manifest(parse_apps(manifest, tmp_path))
    assert any("one simulator lane per app/platform" in problem for problem in problems)


def test_validate_manifest_rejects_same_device_different_apps(tmp_path: Path) -> None:
    example_one = write_app(tmp_path, "ExampleOne", "com.example.example-one", "ExampleOne")
    example_two = write_app(tmp_path, "ExampleTwo", "com.example.example-two", "ExampleTwo")
    manifest = {
        "apps": [
            {
                "label": "ExampleOne iOS",
                "platform": "iOS",
                "lane": "example-one-ios",
                "device": "SAME-UDID",
                "appPath": str(example_one),
                "bundleId": "com.example.example-one",
                "displayName": "ExampleOne",
            },
            {
                "label": "ExampleTwo iOS",
                "platform": "iOS",
                "lane": "example-two-ios",
                "device": "SAME-UDID",
                "appPath": str(example_two),
                "bundleId": "com.example.example-two",
                "displayName": "ExampleTwo",
            },
        ]
    }
    problems = validate_manifest(parse_apps(manifest, tmp_path))
    assert any("separate simulator UDIDs" in problem for problem in problems)


def test_validate_manifest_rejects_same_bundle_different_display_names(tmp_path: Path) -> None:
    example_one = write_app(tmp_path, "ExampleOne", "com.example.same", "ExampleOne")
    example_two = write_app(tmp_path, "ExampleTwo", "com.example.same", "ExampleTwo")
    manifest = {
        "apps": [
            {
                "label": "ExampleOne visionOS",
                "platform": "visionOS",
                "lane": "example-one-vision",
                "device": "Vision Pro",
                "appPath": str(example_one),
                "bundleId": "com.example.same",
                "displayName": "ExampleOne",
            },
            {
                "label": "ExampleTwo visionOS",
                "platform": "visionOS",
                "lane": "example-two-vision",
                "device": "Vision Pro",
                "appPath": str(example_two),
                "bundleId": "com.example.same",
                "displayName": "ExampleTwo",
            },
        ]
    }
    problems = validate_manifest(parse_apps(manifest, tmp_path))
    assert any("stale-install collision risk" in problem for problem in problems)


def test_simulator_lock_blocks_existing_live_owner(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SIMLANES_LOCK_DIR", str(tmp_path / "locks"))
    app_path = write_app(tmp_path, "ExampleOne", "com.example.example-one", "ExampleOne")
    app = parse_apps(
        {
            "apps": [
                {
                    "label": "ExampleOne iOS",
                    "platform": "iOS",
                    "lane": "example-one-ios",
                    "device": "UDID-1",
                    "appPath": str(app_path),
                    "bundleId": "com.example.example-one",
                    "displayName": "ExampleOne",
                }
            ]
        },
        tmp_path,
    )[0]

    with SimulatorLock("UDID-1", app, timeout=1):
        try:
            with SimulatorLock("UDID-1", app, timeout=1):
                raise AssertionError("second lock should not be acquired")
        except RuntimeError as exc:
            assert "is locked" in str(exc)


def test_simulator_lock_removes_stale_owner(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SIMLANES_LOCK_DIR", str(tmp_path / "locks"))
    app_path = write_app(tmp_path, "ExampleOne", "com.example.example-one", "ExampleOne")
    app = parse_apps(
        {
            "apps": [
                {
                    "label": "ExampleOne iOS",
                    "platform": "iOS",
                    "lane": "example-one-ios",
                    "device": "UDID-1",
                    "appPath": str(app_path),
                    "bundleId": "com.example.example-one",
                    "displayName": "ExampleOne",
                }
            ]
        },
        tmp_path,
    )[0]

    lock_dir = tmp_path / "locks"
    lock_dir.mkdir(parents=True)
    (lock_dir / "UDID-1.lock").write_text('{"pid": -1, "app": "stale"}')

    with SimulatorLock("UDID-1", app, timeout=1):
        assert (lock_dir / "UDID-1.lock").exists()
    assert not (lock_dir / "UDID-1.lock").exists()
