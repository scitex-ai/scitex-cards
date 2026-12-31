"""Keep the checked GitHub release gates connected to publication."""

from pathlib import Path

import pytest
import yaml

from scitex_cards import __version__

_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOWS = _ROOT / ".github" / "workflows"


def test_bundled_sphinx_docs_match_package_version():
    # Arrange
    index = _ROOT / "src" / "scitex_cards" / "_sphinx_html" / "index.html"
    # Act
    html = index.read_text(encoding="utf-8")
    # Assert
    assert f"&mdash; scitex-cards v{__version__}</title>" in html


@pytest.fixture
def release_workflow():
    path = _WORKFLOWS / "pypi-publish-and-github-release-on-tag.yml"
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_release_is_triggered_by_version_tags(release_workflow):
    # Arrange
    push = release_workflow["on"]["push"]
    # Act
    tags = push["tags"]
    # Assert
    assert tags == ["v*"]


def test_release_jobs_use_github_hosted_ubuntu(release_workflow):
    # Arrange
    jobs = release_workflow["jobs"]
    # Act
    runners = {job["runs-on"] for job in jobs.values()}
    # Assert
    assert runners == {"ubuntu-24.04"}


def test_release_build_waits_for_proof(release_workflow):
    # Arrange
    build = release_workflow["jobs"]["build"]
    # Act
    prerequisites = build["needs"]
    # Assert
    assert prerequisites == "prove"


def test_pypi_upload_waits_for_all_candidate_checks(release_workflow):
    # Arrange
    publish = release_workflow["jobs"]["publish"]
    # Act
    prerequisites = set(publish["needs"])
    # Assert
    assert prerequisites == {"prove", "build", "inspect", "install"}


def test_pypi_upload_keeps_its_trusted_publisher_environment(release_workflow):
    # Arrange
    publish = release_workflow["jobs"]["publish"]
    # Act
    environment = publish["environment"]["name"]
    # Assert
    assert environment == "pypi"


def test_only_pypi_upload_can_request_an_identity_token(release_workflow):
    # Arrange
    default_permissions = release_workflow["permissions"]
    # Act
    identity_token_writers = {
        name
        for name, job in release_workflow["jobs"].items()
        if job.get("permissions", default_permissions).get("id-token") == "write"
    }
    # Assert
    assert identity_token_writers == {"publish"}


def test_github_release_waits_for_pypi_publication(release_workflow):
    # Arrange
    github_release = release_workflow["jobs"]["github-release"]
    # Act
    prerequisites = github_release["needs"]
    # Assert
    assert "publish" in prerequisites
