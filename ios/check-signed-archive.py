"""Sign and re-validate the private synthetic project using the actual build owners."""
import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CORE = Path(sys.argv[2]).resolve(strict=True)
with CORE.open("rb") as stream:
    CORE_SHA = hashlib.file_digest(stream, "sha256").hexdigest()
if CORE_SHA != os.environ["CORE_SHA"]:
    raise SystemExit("packaged Core changed")
sys.path.insert(0, str(CORE))

from mobile_release.build_inputs import invocation_custody
from mobile_release.config import ReleaseConfig
from mobile_release.credentials import materialize_build_inputs, validate_signing_material
from mobile_release.errors import ValidationError
from mobile_release import ios as ios_module
from mobile_release.ios import run_ios_build, validate_ipa
from mobile_release.ios_artifacts import inspect_ios_artifact_set, snapshot_ios_artifacts
from mobile_release.ios_profiles import decode_authenticated_profile
from mobile_release.local_signing import local_signing_lease
from mobile_release.preflight import _credential_environment

if not str(ios_module.__file__).startswith(str(CORE) + "/"):
    raise SystemExit("iOS module was not imported from the frozen package")

BUNDLE = "io.github.apdelrahman1911.mrksandbox0213"
TEAM = "7CGZ2343AA"
CERTIFICATE = "9adccfd0c79bd48b2d9dad7d14ced8228fb054f8f728c7e8cf4811e19f9cfbd4"


def stage(value):
    print(f"MRK_SIGNED_FIXTURE {value}", flush=True)


def record_findings(findings):
    for row in findings:
        stage(f"finding-{row.code.replace('.', '-')}-{row.status.value.lower()}")
        if row.status.value == "PASS":
            continue
        # Locate a matching fixed error literal without exposing a single byte
        # of a tool diagnostic, input filename, profile, or temporary output.
        for module in ("ios", "ios_profiles", "ios_entitlements", "ios_artifacts", "owned_process", "macho"):
            source = ROOT / f"tooling/src/mobile_release/{module}.py"
            for literal in ast.walk(ast.parse(source.read_bytes())):
                if isinstance(literal, ast.Constant) and literal.value == row.message:
                    stage(f"finding-source-{module.replace('_', '-')}-{literal.lineno}")


def validate_reimport(imported, release):
    from unittest.mock import patch

    original = ios_module.Finding
    def finding(*args, **kwargs):
        value = original(*args, **kwargs)
        if value.status.value == "FAIL":
            frame = sys.exc_info()[2]
            while frame is not None:
                path = Path(frame.tb_frame.f_code.co_filename)
                if path.is_relative_to(ROOT / "tooling/src/mobile_release"):
                    stage(f"finding-trace-{path.stem.strip('_').replace('_', '-')}-{frame.tb_lineno}")
                frame = frame.tb_next
        return value

    # Observe the original caught error before the report intentionally removes
    # the traceback. Its type, return value, decision and message are untouched.
    with patch.object(ios_module, "Finding", side_effect=finding):
        return validate_ipa(imported, expected_bundle_id=BUNDLE, expected_team_id=TEAM,
                            expected_fingerprint=CERTIFICATE, release=release, require_tools=True)


def run(evidence):
    stage("profile")
    config_path = ROOT / "ios/release/mobile-release.json"
    data = json.loads(config_path.read_bytes())
    if (data["ios"]["bundleId"] != BUNDLE or os.environ["MOBILE_RELEASE_APPLE_TEAM_ID"] != TEAM
            or os.environ["MOBILE_RELEASE_APPLE_DISTRIBUTION_CERTIFICATE_SHA256"] != CERTIFICATE):
        raise ValidationError("sandbox identity differs")
    data["ios"].update(teamId=TEAM, distributionCertificateSha256=CERTIFICATE)
    config = ReleaseConfig(config_path, ROOT / "ios", data)
    values = {name: os.environ.pop(name) for name in (
        "MOBILE_RELEASE_APPLE_DISTRIBUTION_P12_BASE64", "MOBILE_RELEASE_APPLE_DISTRIBUTION_P12_PASSWORD",
        "MOBILE_RELEASE_APPLE_PROVISIONING_PROFILE_BASE64",
    )}
    raw_profile = base64.b64decode(values["MOBILE_RELEASE_APPLE_PROVISIONING_PROFILE_BASE64"], validate=True)
    profile = decode_authenticated_profile(raw_profile)
    if (profile.get("TeamIdentifier") != [TEAM] or
            profile["Entitlements"]["application-identifier"] != f"{TEAM}.{BUNDLE}"):
        raise ValidationError("authenticated sandbox profile identity differs")
    stage("credential-pair")
    rows = validate_signing_material(config, values=values, platforms=("ios",))
    checks = {row.code: row.status.value for row in rows}
    if checks != {"credential-material.apple-p12": "PASS", "credential-material.apple-profile": "PASS"}:
        raise ValidationError("sandbox signing material rejected")
    for index, mutation in enumerate((raw_profile + b"\0", raw_profile[:-1],
                                      raw_profile[:-1] + bytes([raw_profile[-1] ^ 1]))):
        try:
            decode_authenticated_profile(mutation)
        except ValidationError:
            stage(f"profile-mutation-{index}-rejected")
        else:
            raise ValidationError("mutated profile was accepted")
    stage("signing-lease")
    with invocation_custody(config.root, mode="build") as invocation:
        with local_signing_lease(cancellation=invocation.cancellation) as lease:
            with invocation.project(signing_lease=lease):
                with invocation.materialization(signing_lease=lease) as child:
                    with materialize_build_inputs(config, values=values, platforms=("ios",), prepare_ios_signing=True,
                                                  signing_lease=lease, build_inputs=child) as environment:
                        with _credential_environment(environment, invocation=invocation):
                            stage("archive-and-export")
                            artifacts = run_ios_build(config, signed=True, signing_session=lease.active)
    stage("signing-cleanup-confirmed")
    release = config.release_version()
    stage("archive-pair")
    with snapshot_ios_artifacts(artifacts) as snapshot:
        inspect_ios_artifact_set(snapshot, expected_bundle_id=BUNDLE, release=release, symbols_policy="disabled")
        snapshot.assert_unchanged()
    stage("reimport")
    ipa = artifacts["ios-ipa"]
    with ipa.open("rb") as contents:
        digest = hashlib.file_digest(contents, "sha256").hexdigest()
    with tempfile.TemporaryDirectory(prefix="mrk-ios-reimport-") as scratch:
        imported = Path(scratch) / "reimported.ipa"
        shutil.copyfile(ipa, imported)
        with imported.open("rb") as contents:
            if hashlib.file_digest(contents, "sha256").hexdigest() != digest:
                raise ValidationError("reimport bytes differ")
        report = validate_reimport(imported, release)
        wrong_signer = validate_ipa(imported, expected_bundle_id=BUNDLE, expected_team_id=TEAM,
                                    expected_fingerprint="0" * 64, release=release, require_tools=True)
        if not any(row.status.value == "FAIL" for row in wrong_signer):
            raise ValidationError("wrong signer was accepted")
        trailer = Path(scratch) / "trailer.ipa"
        shutil.copyfile(imported, trailer)
        with trailer.open("ab") as stream:
            stream.write(b"fixture trailing bytes")
        truncated = Path(scratch) / "truncated.ipa"
        shutil.copyfile(imported, truncated)
        with truncated.open("r+b") as stream:
            stream.truncate(truncated.stat().st_size // 2)
        for altered in (trailer, truncated):
            if not any(row.status.value == "FAIL" for row in validate_reimport(altered, release)):
                raise ValidationError("altered IPA was accepted")
        with imported.open("rb") as contents:
            if hashlib.file_digest(contents, "sha256").hexdigest() != digest:
                raise ValidationError("reimport changed during inspection")
    results = {row.code: row.status.value for row in report}
    record_findings(report)
    if not results or any(value != "PASS" for value in results.values()):
        raise ValidationError("reimported IPA validation findings did not all pass")
    evidence.write_text(json.dumps({
        "commit":os.environ["GITHUB_SHA"], "tooling":os.environ["TOOLING_SHA"], "run":os.environ["GITHUB_RUN_ID"],
        "teamId":TEAM, "bundleId":BUNDLE, "distributionCertificateSha256":CERTIFICATE,
        "profileSha256":hashlib.sha256(raw_profile).hexdigest(), "ipaSha256":digest,
        "credentialChecks":checks, "reimportChecks":results, "rejectedProfileMutations":3,
        "archiveCorrespondence":True, "signingCleanupConfirmed":True,
        "coreSha256":CORE_SHA, "rejectedIpaCases":3,
    }, sort_keys=True) + "\n")
    stage("verified")


if __name__ == "__main__":
    try:
        run(Path(sys.argv[1]))
    except Exception as error:
        # Print only the exception class and a pinned source location for
        # diagnostics. No private message, output, path or material is emitted.
        frame = error.__traceback__
        while frame.tb_next:
            frame = frame.tb_next
        stage(f"failed-{type(error).__name__.lower()}-{frame.tb_lineno}")
        raise SystemExit(1) from None
