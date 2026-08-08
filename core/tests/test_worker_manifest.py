"""The manifest is the trust boundary for installed expertise.

Every check here exists because the alternative is a package that either cannot be
reasoned about at install time, or that can quietly do more than the user agreed to.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from helios.workforce.manifest import Manifest


def _manifest(**overrides):
    base = {
        "id": "salesforce.architect",
        "name": "Salesforce Architect",
        "version": "1.2.0",
        "author": "helios",
        "category": "engineering",
        "description": "Expert Salesforce consultant and architect.",
        "runtime": {"entrypoint": "worker.py:Architect"},
        "permissions": [
            {"id": "file.read", "reason": "Read Apex classes from the local project"}
        ],
    }
    base.update(overrides)
    return base


def test_a_well_formed_manifest_loads():
    m = Manifest(**_manifest())

    assert m.id == "salesforce.architect"
    assert m.memory.private == "write", "a worker with no private memory cannot learn"
    assert m.memory.global_ == "read", "global memory is not writable by default"


@pytest.mark.parametrize(
    "bad_id",
    ["Architect", "salesforce", "salesforce..architect", "1salesforce.x", "sf.Architect"],
)
def test_ids_must_be_reverse_dns(bad_id):
    with pytest.raises(ValidationError):
        Manifest(**_manifest(id=bad_id))


@pytest.mark.parametrize("bad", ["1.0", "v1.0.0", "latest", "1.0.0.0"])
def test_versions_must_be_semver(bad):
    with pytest.raises(ValidationError):
        Manifest(**_manifest(version=bad))


def test_a_worker_cannot_invent_a_permission():
    """If Core has no such capability, nothing is enforcing it."""
    with pytest.raises(ValidationError, match="not a capability"):
        Manifest(**_manifest(permissions=[
            {"id": "salesforce.deploy_to_prod", "reason": "Deploy the metadata"}
        ]))


def test_a_worker_cannot_request_level_four():
    with pytest.raises(ValidationError, match="cannot request level 4"):
        Manifest(**_manifest(permissions=[
            {"id": "credential.modify", "reason": "Rotate the org credentials nightly"}
        ]))


@pytest.mark.parametrize("lazy", ["needed", "required", "n/a", "because", "to work"])
def test_permissions_need_a_real_reason(lazy):
    """The reason is the install prompt. 'Required' is not a decision."""
    with pytest.raises(ValidationError):
        Manifest(**_manifest(permissions=[{"id": "file.read", "reason": lazy}]))


def test_the_same_permission_cannot_be_requested_twice():
    with pytest.raises(ValidationError, match="requested twice"):
        Manifest(**_manifest(permissions=[
            {"id": "file.read", "reason": "Read the Apex source files"},
            {"id": "file.read", "reason": "Also read the metadata XML"},
        ]))


@pytest.mark.parametrize(
    "entrypoint",
    ["worker", "worker.py", "worker.py:A:B", "../escape.py:Worker",
     "sub/dir.py:Worker", "worker.py:not-an-identifier"],
)
def test_entrypoints_cannot_escape_the_package(entrypoint):
    with pytest.raises(ValidationError):
        Manifest(**_manifest(runtime={"entrypoint": entrypoint}))


def test_a_worker_cannot_depend_on_itself():
    with pytest.raises(ValidationError, match="depend on itself"):
        Manifest(**_manifest(dependencies={"workers": ["salesforce.architect"]}))


def test_review_puts_the_riskiest_permission_first():
    m = Manifest(**_manifest(permissions=[
        {"id": "file.read", "reason": "Read Apex classes from the local project"},
        {"id": "file.write", "reason": "Write the generated SOQL back to the project"},
    ]))

    review = m.review()

    assert [r["capability"] for r in review] == ["file.write", "file.read"]
    assert all(r["reason"] for r in review), "every row must carry its reason"
    assert m.needs_review is True


def test_a_read_only_worker_needs_no_install_prompt():
    m = Manifest(**_manifest(permissions=[
        {"id": "memory.read", "reason": "Recall what the user told me about their org"}
    ]))

    assert m.needs_review is False, "level 0 and 1 are already allowed by policy"


def test_an_unknown_api_version_is_refused():
    with pytest.raises(ValidationError, match="workforce/v1"):
        Manifest(**_manifest(apiVersion="workforce/v2"))
