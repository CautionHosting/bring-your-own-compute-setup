#!/usr/bin/env python3
"""Security hardening tests for setup.py and provisioner-role-policy.json."""

import importlib.util
import json
import os
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

ROOT = Path(__file__).resolve().parent.parent
SETUP_PY = ROOT / "setup.py"
POLICY_JSON = ROOT / "provisioner-role-policy.json"
REGION = "us-west-2"


def load_setup_module():
    spec = importlib.util.spec_from_file_location("setup_security_test", SETUP_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def aws():
    with mock_aws():
        os.environ["AWS_ACCESS_KEY_ID"] = "testing"
        os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
        os.environ["AWS_REGION"] = REGION
        os.environ["AWS_DEFAULT_REGION"] = REGION
        yield


def test_eif_bucket_enforces_encryption_tls_and_public_access_block(aws):
    mod = load_setup_module()
    s3 = boto3.client("s3", region_name=REGION)
    bucket_name = mod.create_eif_bucket(s3, "dep1234567890ab", REGION)

    pab = s3.get_public_access_block(Bucket=bucket_name)[
        "PublicAccessBlockConfiguration"
    ]
    assert pab["BlockPublicAcls"] is True
    assert pab["IgnorePublicAcls"] is True
    assert pab["BlockPublicPolicy"] is True
    assert pab["RestrictPublicBuckets"] is True

    enc = s3.get_bucket_encryption(Bucket=bucket_name)[
        "ServerSideEncryptionConfiguration"
    ]["Rules"][0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"]
    assert enc == "AES256"

    policy = json.loads(s3.get_bucket_policy(Bucket=bucket_name)["Policy"])
    deny_tls = [
        stmt
        for stmt in policy["Statement"]
        if stmt["Effect"] == "Deny"
        and stmt.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport")
        == "false"
    ]
    assert deny_tls, "bucket policy must explicitly deny non-TLS requests"


def test_launch_template_enforces_imdsv2(aws):
    mod = load_setup_module()
    ec2 = boto3.client("ec2", region_name=REGION)
    iam = boto3.client("iam")
    _, profile_name = mod.create_ec2_instance_role(
        iam, "dep1234567890ab", "caution-dep1234567890ab-images"
    )
    template_name, _ = mod.create_launch_template(
        ec2, "dep1234567890ab", REGION, profile_name
    )

    versions = ec2.describe_launch_template_versions(LaunchTemplateName=template_name)
    data = versions["LaunchTemplateVersions"][0]["LaunchTemplateData"]
    assert data["MetadataOptions"] == {
        "HttpEndpoint": "enabled",
        "HttpTokens": "required",
        "HttpPutResponseHopLimit": 1,
    }


def test_provisioner_role_policy_allows_s3_encryption_and_tls_policy():
    policy = json.loads(POLICY_JSON.read_text(encoding="utf-8"))
    s3_stmts = [s for s in policy["Statement"] if s.get("Sid") == "S3Bucket"]
    assert len(s3_stmts) == 1
    actions = set(s3_stmts[0]["Action"])
    assert "s3:PutEncryptionConfiguration" in actions
    assert "s3:PutBucketPolicy" in actions
