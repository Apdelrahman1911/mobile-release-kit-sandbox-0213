"""Use the ordinary picker for real JPEGs and a colliding basename."""

import hashlib
from pathlib import Path
import struct
import subprocess
import zlib

from fixtures import normalized_project, tree_inventory
from macos_release_ui import need, until


def genuine_jpeg(folder, rgb):
    folder.mkdir()
    width, height = 1080, 1920

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    png = folder / "source.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress((b"\0" + rgb * width) * height)) + chunk(b"IEND", b""))
    jpg = folder / "preview.jpg"
    subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", str(png), "--out", str(jpg)],
                   check=True, capture_output=True, timeout=15)
    return jpg


def copy_result(ui):
    try:
        ui.observe_label("Reviewed public images copied locally", role="heading", timeout=18)
    except AssertionError:
        ui.click("Observe original status", category="button")
        ui.observe_label("Reviewed public images copied locally", role="heading", timeout=25)


def exercise(ui, work, result, *, configure, pick):
    owned, project = normalized_project(work)
    with owned:
        first = genuine_jpeg(project.parent / "source-a", b"\x24\x6a\xa8")
        second = genuine_jpeg(project.parent / "source-b", b"\x9a\x13\x6e")
        approved, replacement = first.read_bytes(), second.read_bytes()
        need(first.name == second.name and approved != replacement and approved[:2] == replacement[:2] == b"\xff\xd8",
             "ordinary-JPEG-fixtures-invalid")
        expected = Path("public/store/android/fr-FR/images/phoneScreenshots/preview.jpg")
        target = project / expected
        originals = tree_inventory(project)
        configure(ui, project)
        pick(ui, first)
        ui.click("Review exact copy choices", category="button")
        ui.observe_label(expected.as_posix(), contains=True)
        need(not target.exists(), "JPEG-copied-before-consent")
        ui.check_review_box("I reviewed every destination, replacement and final order.", contains=True)
        ui.click("Confirm local image copy", category="button")
        until(target.is_file, 22, "original-JPEG-file-not-created")
        copy_result(ui)
        jpeg_info = subprocess.check_output(["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight",
                                             "-g", "format", str(target)], text=True, timeout=12)
        need(target.read_bytes() == approved and "pixelWidth: 1080" in jpeg_info and
             "pixelHeight: 1920" in jpeg_info and "format: jpeg" in jpeg_info, "JPEG-format-dimensions-or-bytes")
        after = tree_inventory(project)
        need({k: v for k, v in after.items() if k != expected.as_posix()} == originals, "JPEG-copy-changed-other-files")
        result["jpeg1080x1920ByteIdentical"] = True
        result["copiedSourceSha256"] = hashlib.sha256(approved).hexdigest()
        pick(ui, second)
        ui.observe_label("Keep the existing public copy", contains=True)
        _, replace = ui.reveal("Replace only the existing public copy", category="checkbox", contains=True)
        need(replace["enabled"] and target.read_bytes() == approved,
             "same-basename-conflict-not-separately-reviewable")
        ui.check_review_box("Replace only the existing public copy", contains=True)
        ui.click("Review exact copy choices", category="button")
        ui.observe_label("Replace this exact public copy", contains=True)
        ui.click("Cancel / close original review", category="button")
        need(tree_inventory(project) == after and first.read_bytes() == approved and second.read_bytes() == replacement,
             "cancelled-same-basename-replacement-changed-project-or-sources")
        result["differentBytesSameNameRequiredReviewedReplacementAndCancelPreservedFiles"] = True
        result["passed"] = True
