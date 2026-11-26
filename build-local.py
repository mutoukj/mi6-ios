"""Build the Mi 6 desktop port from pinned source and local firmware inputs."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import uuid

HERE = Path(__file__).resolve().parent
REVISION = "673f85070fe9f7872793015eb230a5c3987d4a8c"
IPSW_HASH = "c4996684f17db347040429b8e42fd81aaf5ed1293d98ac3a69af0a55b76f0a02"


def run(root, *command, **options):
    return subprocess.run(command, cwd=root, check=True, **options)


def git_bytes(root, *arguments):
    return run(root, "git", *arguments, stdout=subprocess.PIPE).stdout


def read_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def apply(root, patch):
    args = ["git", "apply", "--whitespace=nowarn"]
    already_applied = subprocess.run([*args, "--reverse", "--check", patch], cwd=root,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if already_applied.returncode != 0:
        run(root, *args, "--check", patch)
        run(root, *args, patch)


def put(path, data):
    if path.exists() and path.read_bytes() != data:
        raise ValueError(f"Existing file differs: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)


def prepare_source(root):
    if git_bytes(root, "rev-parse", "HEAD").decode().strip() != REVISION:
        raise ValueError("Use a dedicated checkout at the pinned upstream commit.")
    archived = git_bytes(root, "ls-files", "-z").split(b"\0")
    for name in filter(None, archived):
        path = root / os.fsdecode(name)
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            if b"\0" not in data and b"\r\n" in data:
                path.write_bytes(data.replace(b"\r\n", b"\n"))
    # Preserve the original bytes of EDK2 snapshots verified by the board manifest.
    edk2 = json.loads((root / "boards/xiaomi/sagit/edk2.json").read_text())
    for spec in edk2["repositories"]:
        if "patch" in spec:
            for entry in (spec["patch"], spec["patch"].get("upgrade")):
                if not entry:
                    continue
                path = root / entry["file"]
                if read_hash(path) == entry["sha256"]:
                    continue
                original = git_bytes(root, "show", f"{REVISION}:{entry['file']}")
                if hashlib.sha256(original).hexdigest() != entry["sha256"]:
                    raise ValueError(f"Pinned EDK2 snapshot hash mismatch: {path}")
                path.write_bytes(original)
    apply(root, HERE / "patches/desktop.patch")
    for source, destination in (
        ("SagitBootError.h", "boot/bridge/platform/SagitBootError.h"),
        ("sagit_ufs_root.h", "boot/bridge/handoff/sagit_ufs_root.h"),
        ("policy_fixture_compat_test.go", "tools/apfs-image/policy_fixture_compat_test.go"),
    ):
        put(root / destination, (HERE / "support" / source).read_bytes())


def audit_drivers(root):
    # Public Git snapshot plus this release's single QcomButtons change.
    # The 14 upstream historical local/reference manifests are unavailable.
    audit = root / "build/cache/public-driver-audit"
    archive = git_bytes(root, "archive", REVISION, "drivers")
    manifest = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        for member in tree:
            if not member.isfile():
                continue
            name = member.name
            raw = tree.extractfile(member).read()
            original = raw if b"\0" in raw else raw.replace(b"\r\n", b"\n")
            path = root / name
            if name == "drivers/Build.json":
                config = json.loads(original)
                path = audit / "original-Build.json"
                put(path, original)
            expected = original
            if name == "drivers/input/QcomButtons/ButtonState.h":
                expected = original.replace(b"0x09,0x30, 0x09,0xe9, 0x09,0xea", b"0x09,0x30, 0x09,0x40, 0x09,0xea")
                expected = expected.replace(b"Consumer Power, Volume Increment, Volume Decrement",
                                            b"Consumer Power, Home (volume-up fallback), Volume Decrement")
                if expected == original:
                    raise ValueError("Pinned Home patch anchor missing")
            expected_hash = hashlib.sha256(expected).hexdigest()
            if read_hash(path) != expected_hash:
                raise ValueError(f"Public driver does not match source audit: {path}")
            manifest[os.path.relpath(path, audit)] = {
                "sha256": expected_hash,
                "git_source_sha256": hashlib.sha256(raw).hexdigest(),
                "source_revision": REVISION,
            }
    osm = json.loads((root / "platforms/qcom/msm8998/osm-sources.json").read_text())
    for item in osm["sources"]:
        path = root / "build/cache/references/qcom/msm8998/osm-sources" / item["path"]
        if path.stat().st_size != item["bytes"] or read_hash(path) != item["sha256"]:
            raise ValueError(f"Platform reference hash mismatch: {path}")
        manifest[os.path.relpath(path, audit)] = item
    put(audit / "sources.json", (json.dumps(manifest, indent=2) + "\n").encode())
    original_config = config.copy()
    config["source_manifests"] = [name for name in config["source_manifests"]
                                  if not name.startswith("../local/reference/")]
    config["source_manifests"].append("../build/cache/public-driver-audit/sources.json")
    target = root / "drivers/Build.json"
    if json.loads(target.read_text()) not in (original_config, config):
        raise ValueError(f"Existing driver configuration differs: {target}")
    target.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def bind_apfs(root, image, report):
    identity = json.loads(report.read_text())
    identifier = uuid.UUID(identity["container_uuid"])
    size = image.stat().st_size
    with image.open("rb") as stream:
        header = stream.read(4096)
    if (size != identity["container_bytes"] or size % 4096 or len(header) != 4096
            or header[32:36] != b"NXSB"
            or struct.unpack_from("<IQ", header, 36) != (4096, size // 4096)
            or header[72:88] != identifier.bytes):
        raise ValueError("APFS report and container superblock differ")
    uuid_bytes = ", ".join(hex(byte) for byte in identifier.bytes)
    data = (f"#pragma once\n#define SAGIT_APFS_UUID {{{uuid_bytes}}}\n"
            f"#define SAGIT_APFS_BLOCKS {size // 4096}ULL\n").encode()
    put(root / "boot/bridge/handoff/sagit_apfs_target.h", data)


def build_edk2(root, workspace, jobs):
    from project.build.boot_format import assemble, parse_image
    from project.build.edk2_sagit import prepare

    result = workspace / "obj/edk2"
    result.mkdir(parents=True, exist_ok=True)
    image = result / "boot-sagit.img"
    # Run the pinned preparer before applying release extensions. Its next
    # invocation correctly rejects a checkout containing those extensions.
    receipt = result / "mi6-ios-firmware.sha256"
    if receipt.exists():
        if read_hash(image) != receipt.read_text().strip():
            raise ValueError("Existing EDK2 output differs from its verified record")
        return image
    patches = sorted((HERE / "patches").glob("edk2-*.patch"))
    for patch in reversed(patches):
        reverse = subprocess.run(["git", "apply", "--reverse", "--check", patch], cwd=root,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if reverse.returncode == 0:
            run(root, "git", "apply", "--reverse", patch)
    prepare()
    for patch in patches:
        apply(root, patch)
    repo = root / "boot/edk2-msm8998"
    put(repo / "Platforms/Msm8998FamilyPkg/Drivers/QcomFastboot/SagitBootError.h",
        (HERE / "support/SagitBootError.h").read_bytes())
    env = os.environ.copy()
    venv = result / "venv"
    if not (venv / "bin/python3").exists():
        run(root, "uv", "venv", "--python", "3.10", venv)
        run(root, "uv", "pip", "install", "--python", venv / "bin/python",
            "pillow==12.3.0", "GitPython==3.2.0")
    host_bin = result / "host-bin"
    host_bin.mkdir(exist_ok=True)
    wrappers = root / "tools/project/build/edk2"
    for name, wrapper in (("gcc", "host-gcc.sh"), ("cc", "host-gcc.sh"),
                          ("aarch64-none-linux-gnu-gcc", "target-gcc.sh")):
        link = host_bin / name
        expected = wrappers / wrapper
        if not os.path.lexists(link):
            link.symlink_to(expected)
        elif not link.is_symlink() or link.resolve() != expected:
            raise ValueError(f"Unexpected compiler wrapper: {link}")
    env["PATH"] = os.pathsep.join((str(host_bin), str(venv / "bin"), env["PATH"]))
    env.update(CROSS_COMPILE="aarch64-none-linux-gnu-", PYTHON_COMMAND="python3")
    cpus = ",".join(map(str, sorted(os.sched_getaffinity(0))[:jobs]))
    run(root, "taskset", "-c", cpus, "bash", repo / "build.sh",
        "--device", "sagit", "--release", "DEBUG", "--outputdir", result, env=env)
    image.write_bytes(assemble(parse_image(image.read_bytes()), b"", stamp=True))
    receipt.write_text(read_hash(image) + "\n", encoding="ascii")
    return image


def build(root, workspace, ipsw, jobs):
    if read_hash(ipsw) != IPSW_HASH:
        raise ValueError("IPSW differs from iPad7,11/iPad7,12 18.7.10 (22H374)")
    os.chdir(root)
    sys.path[:0] = [str(root / "tools"), str(root)]
    os.environ["PYTHONPATH"] = os.pathsep.join(sys.path[:2])
    from project import cli
    from project.build import pipeline
    from project.build.board_inputs import check
    from project.build.references import prepare_platform

    selected = cli.activate(argparse.Namespace(board="xiaomi/sagit", firmware="ios/22H374-j171ap",
                                                profile="desktop", workspace=str(workspace)))
    check(selected)
    prepare_platform(Path(selected["platform_dir"]))
    audit_drivers(root)
    edk2 = build_edk2(root, workspace, jobs)
    base_command = pipeline.firmware_command

    def paired_command(selection, action, options):
        if action == "bridge":
            image_dir = workspace / "obj/filesystem/image"
            bind_apfs(root, image_dir / "ios.apfs", image_dir / "ios.apfs.json")
        return base_command(selection, action, options)

    # Use the upstream complete pipeline, binding UFS to the locally generated APFS
    # at the point where both its real size and container UUID are available.
    pipeline.firmware_command = paired_command
    try:
        pipeline.complete(selected, jobs, ["--ipsw", str(ipsw), "--edk2", str(edk2)])
    finally:
        pipeline.firmware_command = base_command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="dedicated pinned upstream checkout")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--ipsw", type=Path)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("-j", type=int, default=3)
    args = parser.parse_args()
    if args.j < 1 or (not args.prepare_only and (not args.workspace or not args.ipsw)):
        parser.error("choose --prepare-only or provide --workspace and --ipsw, and use -j >= 1")
    source = args.source.resolve()
    prepare_source(source)
    if not args.prepare_only:
        build(source, args.workspace.resolve(), args.ipsw.resolve(), args.j)


if __name__ == "__main__":
    main()
