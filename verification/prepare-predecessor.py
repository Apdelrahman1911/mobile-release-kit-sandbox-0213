"""Install the pinned verification predecessor on this hosted fixture only."""
import json
import os
from pathlib import Path
import runpy

repo = "Apdelrahman1911/mobile-release-kit-sandbox-0213"
assert os.environ["GITHUB_REPOSITORY"] == repo
assert os.environ["GITHUB_REF"] == "refs/heads/verify/exact-0213-feature-coverage"
assert os.environ["RUNNER_ARCH"] == "ARM64" and os.getuid() != 0
work = Path(os.environ["MRK_UI_WORK"]).resolve(strict=True)
assert work.parent == Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
assert not (Path.home() / "Library/Application Support/dev.mobile-release-kit.desktop").exists()
assert not Path("/Library/Application Support/MobileReleaseKit").exists()
functions = runpy.run_path("release-source/desktop/tools/macos_update_check.py")
row = {"artifactId":"15020241911","carrierArtifactId":"15021626521","runId":"45599087818",
       "packageSha256":"0b0b77dc8168194622d230af72e75d112458ff3831130fb069d4a06d0a2cbab2",
       "packageVersion":"0.2.12","release":"macos26-arm64-desktop-18"}
steps = []
folder = functions["fetch"]("previous", row, work, steps)
prepared = json.loads((folder / "PREPARED.json").read_bytes())
source = "3aa536dfbb23f846377112a2e217f84dd44d83f5"
assert prepared["origin"]["source"] == source
assert functions["install"]("previous", folder, steps, evidence=work / "evidence")==0
proof = functions["installed_state"]()
assert proof["sourceCommit"] == source
assert all(proof[k]==row[k] for k in ("release","packageVersion","packageSha256"))
(work / "evidence/PREDECESSOR.json").write_text(json.dumps(proof, indent=2)+"\n")
