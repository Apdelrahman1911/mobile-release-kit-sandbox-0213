"""Expose only the fixed provider read's result class."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TOOLING = ROOT / "tooling"
BUNDLE_ID = "io.github.apdelrahman1911.mrksandbox0213"
sys.path.insert(0, str(TOOLING / "src"))

from mobile_release.apple_provisioning_bundle_read import fixed_argv, observation_from_frame

secret_names = (
    "MOBILE_RELEASE_ASC_KEY_ID",
    "MOBILE_RELEASE_ASC_ISSUER_ID",
    "MOBILE_RELEASE_ASC_PRIVATE_KEY_P8_BASE64",
)
if not all(os.environ.get(name) for name in secret_names):
    raise SystemExit("app-store-connect: missing one or more environment secrets")
manifest = json.loads((ROOT / "ios/release/mobile-release.json").read_bytes())
if manifest["ios"]["bundleId"] != BUNDLE_ID:
    raise SystemExit("app-store-connect: unexpected sandbox identifier")

context = hashlib.sha256(f"{os.environ['GITHUB_RUN_ID']}:{os.environ['GITHUB_SHA']}:{BUNDLE_ID}".encode()).hexdigest()
env = {name: os.environ[name] for name in ("PATH", "HOME", "TMPDIR", "GEM_HOME", "GEM_PATH", *secret_names)
       if name in os.environ}
env.update(BUNDLE_GEMFILE=str(TOOLING / "Gemfile"), BUNDLE_FROZEN="true", SPACESHIP_TIMEOUT="30",
           FASTLANE_HIDE_CHANGELOG="true", FASTLANE_OPT_OUT_USAGE="true", FASTLANE_SKIP_DOCS="true",
           FASTLANE_SKIP_UPDATE_CHECK="true", MOBILE_RELEASE_ASC_BUNDLE_ID=BUNDLE_ID,
           MOBILE_RELEASE_ASC_BUNDLE_READ_CONTEXT=context)
try:
    result = subprocess.run(fixed_argv(TOOLING), cwd=TOOLING, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, check=False)
except (OSError, subprocess.TimeoutExpired):
    raise SystemExit("app-store-connect: fixed read did not settle") from None
if result.returncode != 0:
    raise SystemExit("app-store-connect: worker refused the key inputs or execution environment")
observation = observation_from_frame(result.stdout, context_sha256=context, bundle_id=BUNDLE_ID)
print(f"app-store-connect bundle-id read: {observation}")
raise SystemExit(0 if observation in {"found", "not-returned"} else 1)
