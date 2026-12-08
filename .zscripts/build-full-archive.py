#!/usr/bin/env python3
"""
Resumable builder for MODULCONTROL_FULL_PROJECT archive (plain .tar, append-mode).

ossfs + sandbox watchdog SIGKILL long single-shot pipelines, so the build runs
in STAGES: each invocation appends its members to the tar and exits well within
tool limits. tarfile "a" mode rewrites the end-of-archive marker on append.

Usage: build-full-archive.py <stage>   stage = 1..4
Log:   /tmp/archbuild.log
"""
import os
import sys
import tarfile
import time

TAR = "/home/sync/public-store/MODULCONTROL_FULL_PROJECT_20261112_w16pilot.tar"
LOG = "/tmp/archbuild.log"

TOP = "MODULCONTROL_FULL_PROJECT_20261112_w16pilot"

# (source_abs_root, member_prefix, rel_paths..., excludes_relative)
STAGES = {
    1: [
        ("/home/z/my-project", "my-project",
         ["."]),
        ("/home/z/worktrees-pilot/candidate", "candidate",
         ["."]),
    ],
    2: [
        ("/home/sync/moved-from-root", "download", ["download"]),
        ("/home/sync/moved-from-root", "log-archive", ["log-archive"]),
        ("/home/sync/moved-from-root", "data-w12", ["data-w12"]),
    ],
    3: [
        ("/home/sync/w16-work", "bundle-08-full-project.bundle",
         ["bundle-08-full-project.bundle"]),
    ],
    5: [
        ("/home/z/my-project", "my-project",
         ["offsite-backups/README-LOCATION.txt", "log-archive/README-LOCATION.txt"]),
    ],
    4: [
        ("/home/sync", "MODULCONTROL_FULL_20261110_w15.tar.gz",
         ["MODULCONTROL_FULL_20261110_w15.tar.gz"]),
        ("/home/sync", "MODULCONTROL_FULL_20261110_w15.tar.gz.manifest.txt",
         ["MODULCONTROL_FULL_20261110_w15.tar.gz.manifest.txt"]),
        ("/home/sync", "README-RESTORE.txt", ["README-RESTORE.txt"]),
        ("/home/sync", "SHA256SUMS.txt", ["SHA256SUMS.txt"]),
    ],
}

# Global skip rules: any path part match -> skip
SKIP_PARTS = {"node_modules", ".next", ".turbo", ".git"}
# Relative-prefix skips (checked with startswith on the relative path)
SKIP_PREFIXES = [
    "public/downloads/bundle-07-acceptance-final.bundle",
    "offsite-backups/",     # inside candidate/ (duplicate of stage-2 member)
    "download/",            # inside candidate/
    "log-archive/",         # inside candidate/
    "mini-services/modulcontrol-backend/data-w12",  # inside candidate/
]
# File-name skips (basename match)
SKIP_NAMES = {"dev.log", "server.log", "downloads-server.log"}


def skip_rel(rel, scope=None):
    parts = rel.split("/")
    for p in parts:
        if p in SKIP_PARTS:
            return True
    if rel in SKIP_NAMES:
        return True
    if scope == "candidate":
        for pref in SKIP_PREFIXES:
            if rel == pref.rstrip("/") or rel.startswith(pref):
                return True
    return False


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def main():
    stage = int(sys.argv[1])
    mode = "a" if os.path.exists(TAR) else "w"
    log(f"STAGE {stage} start, mode={mode}")
    with tarfile.open(TAR, mode) as tf:
        for src_root, member_prefix, rels in STAGES[stage]:
            scope = "candidate" if member_prefix == "candidate" else None
            for rel in rels:
                base = os.path.join(src_root, rel)
                if not os.path.exists(base):
                    log(f"MISSING base {base}")
                    continue
                count = 0
                base_is_file = os.path.isfile(base)
                if base_is_file:
                    pairs = [(base, None)]
                else:
                    pairs = []
                    for dirpath, dirnames, filenames in os.walk(base):
                        dirnames.sort()
                        filenames.sort()
                        for name in sorted(dirnames + filenames):
                            full = os.path.join(dirpath, name)
                            pairs.append((full, os.path.relpath(full, base)))
                for full, rel_under_base in pairs:
                    if not base_is_file:
                        relpath = f"{rel if rel != '.' else ''}/{rel_under_base}".lstrip("/")
                        if skip_rel(relpath, scope) or skip_rel(rel_under_base, scope):
                            continue
                    else:
                        if skip_rel(os.path.relpath(base, src_root), scope):
                            continue
                    if base_is_file:
                        if os.path.basename(base) == member_prefix:
                            arcname = f"{TOP}/{member_prefix}"
                        else:
                            arcname = f"{TOP}/{member_prefix}/{os.path.relpath(base, src_root)}"
                    else:
                        arcname = f"{TOP}/{member_prefix}/{rel_under_base}"
                    try:
                        tf.add(full, arcname=arcname, recursive=False)
                        count += 1
                    except Exception as e:  # noqa: BLE001
                        log(f"ERR {arcname}: {e}")
                log(f"DONE {member_prefix}/{rel}: {count} members")
    log(f"STAGE {stage} COMPLETE, size={os.path.getsize(TAR)}")


if __name__ == "__main__":
    main()
