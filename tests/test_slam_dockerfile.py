"""3.189: the ROS image's Dockerfile builds on the stock base unless told otherwise."""
import re
import subprocess
from pathlib import Path

SLAM = Path(__file__).resolve().parent.parent / "service" / "slam"


def test_humble_the_way_back_builds_on_the_stock_image():
    """3.385.F: Humble stays buildable, with its two source builds."""
    text = (SLAM / "Dockerfile.humble").read_text()
    assert re.search(r"^ARG BASE_IMAGE=ros:humble-ros-base@sha256:[0-9a-f]{64}$", text, re.M)
    from_lines = [l for l in text.splitlines() if l.startswith("FROM ")]
    assert from_lines == ["FROM ${BASE_IMAGE}"]
    assert "ARG GEOMETRY2_SHA=" in text and "ARG SLAM_TOOLBOX_SHA=" in text


def test_default_is_jazzy_on_the_stock_image_pinned_by_digest():
    """3.385.F: plain `docker build service/slam` is Jazzy. 3.385.G: on the
    stock base, pinned, with neither tf2 nor slam_toolbox built from source."""
    text = (SLAM / "Dockerfile").read_text()
    assert re.search(r"^ARG BASE_IMAGE=ros:jazzy-ros-base@sha256:[0-9a-f]{64}$", text, re.M)
    assert [l for l in text.splitlines() if l.startswith("FROM ")] == ["FROM ${BASE_IMAGE}"]
    assert "git clone" not in text and "humble" not in text.split("FROM ${BASE_IMAGE}")[1]
    assert "ENV RMW_IMPLEMENTATION=rmw_cyclonedds_cpp" in text


def test_cloud_build_script_refuses_latest_and_keeps_ca_out_of_the_repo():
    script = (SLAM / "build-cloud.sh").read_text()
    assert "mktemp -d" in script and "BASE_IMAGE=" in script
    # The base it builds is the default Dockerfile's own (3.385.F).
    base = re.search(r"^ARG BASE_IMAGE=(\S+)$", (SLAM / "Dockerfile").read_text(), re.M).group(1)
    assert re.findall(r"^FROM (\S+)$", script, re.M) == [base]
    assert not list(SLAM.rglob("*.crt")) and not list(SLAM.rglob("*.pem"))


def test_cloud_build_script_refuses_the_shared_tag_before_touching_docker():
    for tag in ("vision-picar-ros:latest", "vision-picar-ros"):
        r = subprocess.run(["bash", str(SLAM / "build-cloud.sh"), tag],
                           capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
        assert r.returncode == 2, (tag, r.stdout, r.stderr)
