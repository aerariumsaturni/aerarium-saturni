"""The pinned Tailscale image still has `serve set-raw`, which is not in the documentation.

Runs where Docker runs Linux containers (on Linux in CI); it downloads the image if missing. The
container has no network: nothing reaches Tailscale.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TRIAL = """
tailscaled --tun=userspace-networking --statedir=/tmp/state --socket=/tmp/socket --no-logs-no-support >/dev/null 2>&1 &
for _ in 1 2 3 4 5 6 7 8 9 10; do
    tailscale --socket=/tmp/socket status --json --peers=false >/dev/null 2>&1 && break
    sleep 1
done
echo '{"TCP":{"443":{"HTTPS":true}}}' | tailscale --socket=/tmp/socket serve "$1" 2>&1
"""


def _docker(*arguments: str, seconds: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *arguments], capture_output=True, text=True, timeout=seconds)


@pytest.fixture(scope="module")
def image() -> str:
    ready = shutil.which("docker") is not None
    if ready:
        try:
            ready = _docker("version", "--format", "{{.Server.Os}}").stdout.strip() == "linux"
        except subprocess.TimeoutExpired:
            ready = False
    if not ready:
        pytest.skip("needs Docker with Linux containers")
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    name = compose["services"]["tailscale"]["image"]
    if _docker("image", "inspect", name).returncode != 0:
        pulled = _docker("pull", "--quiet", name, seconds=600)
        if pulled.returncode != 0:
            assert not os.environ.get("CI"), pulled.stderr
            pytest.skip("the Tailscale image is not here and cannot be downloaded")
    return name


def test_the_image_still_has_serve_set_raw(image):
    def says(command: str) -> str:
        return _docker("run", "--rm", "--network", "none", "--entrypoint", "sh", image,
                       "-c", TRIAL, "sh", command).stdout
    # Without a login the configuration is read, handed over and refused there.
    assert "sending serve config" in says("set-raw")
    assert "sending serve config" not in says("set-rawx")       # an unknown command says otherwise
