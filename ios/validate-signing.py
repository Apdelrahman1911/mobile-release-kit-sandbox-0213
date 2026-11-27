"""Check the disposable app's real distribution inputs using the pinned core."""
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling/src"))

from mobile_release import ios_profile_auth
from mobile_release.config import ReleaseConfig
from mobile_release.credentials import validate_signing_material
from mobile_release.ios_der import decode_der_dictionary
from mobile_release.errors import ValidationError
from mobile_release.ios_entitlements import correlate_profile, load_plist_dictionary
from mobile_release.ios_profiles import AUTHENTICATION_ERROR, MAX_PROFILE_BYTES, decode_authenticated_profile, profile_environment, read_profile_bytes

BUNDLE_ID = "io.github.apdelrahman1911.mrksandbox0213"
SIGNING_NAMES = (
    "MOBILE_RELEASE_APPLE_DISTRIBUTION_P12_BASE64",
    "MOBILE_RELEASE_APPLE_DISTRIBUTION_P12_PASSWORD",
    "MOBILE_RELEASE_APPLE_PROVISIONING_PROFILE_BASE64",
)


def report_authoritative_profile(content):
    """Diagnose the Apple-signed inner profile after the original verifier refused."""
    stage = "untrusted-envelope"
    try:
        if not 0 < len(content) <= MAX_PROFILE_BYTES:
            raise ValueError
        with TemporaryDirectory(prefix="profile-inner-evidence-") as temporary:
            directory = Path(temporary)
            source, output = directory / "input.mobileprovision", directory / "untrusted.plist"
            source.write_bytes(content)
            # Extract the subject of the inner probe. The outer issuer is still
            # untrusted, and the original production rejection still stands.
            decoded = subprocess.run(
                ["/usr/bin/openssl", "cms", "-verify", "-binary", "-inform", "DER",
                 "-noverify", "-in", str(source), "-out", str(output)],
                env=profile_environment(directory), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=False,
            )
            if decoded.returncode:
                raise ValueError
            stage = "bounded-outer-plist"
            outer = load_plist_dictionary(read_profile_bytes(output))
            content = outer.get("DER-Encoded-Profile")
            stage = "strong-inner-signature-and-apple-signer"
            original = ios_profile_auth.verify_cms(content, directory)
            stage = "outer-inner-identity-correlation"
            inner = decode_der_dictionary(original, profile=True)
            profile = correlate_profile(outer, inner)
            teams = profile.get("TeamIdentifier", [])
            stage = "sandbox-identity"
            if (type(teams) is not list or len(teams) != 1 or
                    profile.get("Entitlements", {}).get("application-identifier") != f"{teams[0]}.{BUNDLE_ID}"):
                raise ValueError
    except Exception:
        print(f"apple-profile-diagnostic: separately signed inner profile could not verify {stage}", flush=True)
    else:
        print("apple-profile-diagnostic: independently authenticated inner identity matches the sandbox", flush=True)


def report_cms_failure(content):
    """Locate a rejection without granting the diagnostic any acceptance authority."""
    trust = ios_profile_auth.verify_profile_signer
    require = ios_profile_auth.require
    stage = "structure"
    predicate = None
    digest_policy = None

    def check_trust(signer, chain):
        nonlocal stage
        stage = "apple-profile-signer-trust"
        trust(signer, chain)

    def observe_structure(condition):
        nonlocal predicate, digest_policy
        if not condition:
            # This is a source line from the pinned validator, never a
            # parameter, certificate field, file name, or exception payload.
            frame = sys._getframe(1)
            predicate = frame.f_lineno
            if frame.f_code.co_name == "digest" and predicate == 65:
                fields = frame.f_locals["algorithm"]
                if not 1 <= len(fields) <= 2 or fields[0][0] != 6:
                    digest_policy = "algorithm-identifier-shape"
                else:
                    oid = frame.f_locals["content"](fields[0])
                    digest_policy = "sha1" if oid == bytes.fromhex("2b0e03021a") else "outside-sha2-allowlist"
        require(condition)

    ios_profile_auth.verify_profile_signer = check_trust
    ios_profile_auth.require = observe_structure
    envelope = "outer"
    try:
        for envelope in ("outer", "inner"):
            stage = "structure"
            ios_profile_auth.cms_payload_and_certificates(content)
            stage = "signature-or-signed-content"
            with TemporaryDirectory(prefix="profile-cms-evidence-") as directory:
                payload = ios_profile_auth.verify_cms(content, Path(directory))
            if envelope == "outer":
                stage = "authoritative-envelope"
                content = load_plist_dictionary(payload).get("DER-Encoded-Profile")
                if type(content) is not bytes:
                    raise ValidationError("missing authoritative envelope")
    except Exception:
        print(f"apple-profile-diagnostic: {envelope}/{stage}", flush=True)
        if predicate is not None:
            print(f"apple-profile-diagnostic: pinned validator predicate line {predicate}", flush=True)
        if digest_policy is not None:
            print(f"apple-profile-diagnostic: digest policy {digest_policy}", flush=True)
    else:
        print("apple-profile-diagnostic: both envelope checks passed outside original custody", flush=True)
    finally:
        ios_profile_auth.verify_profile_signer = trust
        ios_profile_auth.require = require
    if envelope == "outer" and digest_policy == "sha1":
        report_authoritative_profile(content)


def authenticate_profile(value):
    try:
        encoded = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise SystemExit("apple-profile: expected a single-line base64 provisioning profile") from None
    try:
        return decode_authenticated_profile(encoded)
    except ValidationError as error:
        # Publish fixed diagnoses only. Validator messages can contain input data.
        reason = {
            AUTHENTICATION_ERROR: "cms-signature-or-issuer",
            "modern iOS profile requires its authoritative DER-Encoded-Profile; legacy-only profiles are unsupported":
                "missing-authoritative-profile",
        }.get(str(error), "authenticated-decoder-rejected-profile")
        if reason == "cms-signature-or-issuer":
            report_cms_failure(encoded)
        raise SystemExit(f"apple-profile: {reason}") from None


def validate(evidence):
    values = {name: os.environ.get(name, "") for name in SIGNING_NAMES}
    if not all(values.values()):
        raise SystemExit("Apple signing configuration is missing a required secret")
    config_path = ROOT / "ios/release/mobile-release.json"
    data = json.loads(config_path.read_text())
    if data["ios"]["bundleId"] != BUNDLE_ID:
        raise SystemExit("unexpected sandbox iOS bundle ID")
    profile = authenticate_profile(values[SIGNING_NAMES[2]])
    teams = profile.get("TeamIdentifier", [])
    if type(teams) is not list or len(teams) != 1 or not re.fullmatch(r"[A-Z0-9]{10}", teams[0]):
        raise SystemExit("authenticated profile does not identify one Apple team")
    team = teams[0]
    if profile.get("Entitlements", {}).get("application-identifier") != f"{team}.{BUNDLE_ID}":
        raise SystemExit("authenticated profile is for a different iOS application")
    certificates = profile.get("DeveloperCertificates", [])
    if type(certificates) is not list or len(certificates) != 1 or type(certificates[0]) is not bytes:
        raise SystemExit("authenticated App Store Connect profile must identify exactly one signing certificate")
    fingerprint = hashlib.sha256(certificates[0]).hexdigest()
    pinned_team = os.environ.get("MOBILE_RELEASE_APPLE_TEAM_ID")
    pinned_fingerprint = os.environ.get("MOBILE_RELEASE_APPLE_DISTRIBUTION_CERTIFICATE_SHA256")
    if (pinned_team and pinned_team != team or
            pinned_fingerprint and pinned_fingerprint.replace(":", "").lower() != fingerprint):
        raise SystemExit("approved signer pins differ from the authenticated provisioning profile")
    # Provisioning-profile-authenticated pins apply to this credential check only.
    # The fixture's saved identity and Store authority remain unchanged.
    data["ios"].update(teamId=team, distributionCertificateSha256=fingerprint)
    config = ReleaseConfig(config_path, ROOT / "ios", data)
    try:
        findings = validate_signing_material(config, values=values, platforms=("ios",))
    except Exception:
        raise SystemExit("apple-signing: input comparison did not settle") from None
    checks = {row.code: row.status.value for row in findings}
    wanted = {"credential-material.apple-p12": "PASS", "credential-material.apple-profile": "PASS"}
    print(json.dumps({"appleCredentialChecks": checks}, sort_keys=True))
    if checks != wanted:
        raise SystemExit("Apple signing material did not pass the required checks")
    evidence.write_text(json.dumps({
        "source": os.environ["GITHUB_SHA"], "run": os.environ["GITHUB_RUN_ID"],
        "attempt": os.environ["GITHUB_RUN_ATTEMPT"], "bundleId": BUNDLE_ID,
        "teamId": team, "certificateSha256": fingerprint, "checks": checks,
        "profileType": "app-store-connect", "signedBuild": False,
    }, sort_keys=True) + "\n")


if __name__ == "__main__":
    try:
        validate(Path(sys.argv[1]))
    except Exception:
        raise SystemExit("Apple credential validation stopped before emitting a verified result") from None
