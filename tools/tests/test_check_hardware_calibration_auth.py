"""Rule #59 — unit tests for the J-AUH auth-coverage gate."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_hardware_calibration_auth as gate  # noqa: E402


# --- negative: an unguarded route is detected ------------------------------
def test_detects_unguarded_route() -> None:
    src = (
        "router = APIRouter()\n"
        "@router.post('/x')\n"
        "def handler(req, request):\n"
        "    return 1\n"
    )
    findings = gate.scan_file("fake.py", src)
    assert len(findings) == 1
    assert findings[0].guarded is False
    assert findings[0].http_method == "post"


# --- positive: a guarded route passes --------------------------------------
def test_accepts_guarded_route() -> None:
    src = (
        "router = APIRouter()\n"
        "@router.post('/x')\n"
        "def handler(req, request, _a=Depends(require_role('engineer'))):\n"
        "    return 1\n"
    )
    findings = gate.scan_file("fake.py", src)
    assert len(findings) == 1
    assert findings[0].guarded is True


# --- positive: GET route guarded -------------------------------------------
def test_accepts_guarded_get_route() -> None:
    src = (
        "router = APIRouter()\n"
        "@router.get('/x')\n"
        "def handler(request, _a=Depends(require_role('flight_director'))):\n"
        "    return 1\n"
    )
    findings = gate.scan_file("fake.py", src)
    assert findings and findings[0].guarded is True


# --- edge: Depends without require_role is NOT a guard ----------------------
def test_depends_without_require_role_is_unguarded() -> None:
    src = (
        "router = APIRouter()\n"
        "@router.post('/x')\n"
        "def handler(req, _a=Depends(current_user)):\n"
        "    return 1\n"
    )
    findings = gate.scan_file("fake.py", src)
    assert findings and findings[0].guarded is False


# --- edge: non-route function is ignored -----------------------------------
def test_non_route_function_ignored() -> None:
    src = "def helper(x):\n    return x\n"
    assert gate.scan_file("fake.py", src) == []


# --- edge: prefixed router attr (e.g. hw_router.post) -----------------------
def test_prefixed_router_name_detected() -> None:
    src = (
        "hw_router = APIRouter()\n"
        "@hw_router.post('/x')\n"
        "def handler(req):\n"
        "    return 1\n"
    )
    findings = gate.scan_file("fake.py", src)
    assert findings and findings[0].http_method == "post"


# --- live repo: the real router files must all be guarded (CLI) -------------
def test_live_repo_all_routes_guarded() -> None:
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check_hardware_calibration_auth.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"gate failed on live repo:\n{r.stdout}\n{r.stderr}"
    assert "PASS" in r.stdout


def test_live_repo_finds_calibration_flash_router() -> None:
    findings = gate.scan_repo()
    files = {f.file for f in findings}
    assert any("calibration_flash.py" in f for f in files)
    assert not any(f.endswith("/hardware.py") for f in files)
    # Every live route must be guarded.
    assert all(f.guarded for f in findings)
