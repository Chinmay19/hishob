"""The container is the one place the app may listen beyond loopback, and only when both conditions hold."""
from pathlib import Path

from hishob.cli import bind_host

ROOT = Path(__file__).resolve().parent.parent


def test_loopback_unless_flagged_and_really_in_a_container():
    assert bind_host({}, in_container=False) == "127.0.0.1"
    assert bind_host({"HISHOB_IN_CONTAINER": "1"}, in_container=False) == "127.0.0.1"     # the variable alone opens nothing
    assert bind_host({}, in_container=True) == "127.0.0.1"
    assert bind_host({"HISHOB_IN_CONTAINER": "true"}, in_container=True) == "127.0.0.1"
    assert bind_host({"HISHOB_IN_CONTAINER": "1"}, in_container=True) == "0.0.0.0"


def test_the_image_gets_no_data_and_the_port_is_published_on_loopback_only():
    ignore = (ROOT / ".dockerignore").read_text().splitlines()
    first_allow = min(i for i, line in enumerate(ignore) if line.startswith("!"))
    assert "*" in ignore[:first_allow]                                               # allowlist: everything out first
    allowed = {line[1:] for line in ignore if line.startswith("!")}
    assert allowed == {"pyproject.toml", "uv.lock", "rules.toml", "README.md", "LICENSE", "examples/rules.demo.toml", "hishob/"}
    compose = (ROOT / "compose.yaml").read_text()
    ports = [line.strip() for line in compose.splitlines() if line.strip().startswith('- "') and ":8000" in line]
    assert ports and all(p.startswith('- "127.0.0.1:') for p in ports)
