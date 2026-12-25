"""Do OpenWrt's patches still apply exactly? Tried on fresh sources in a temporary
directory of the build machine; the source tree is only read. patches.sh does the applying."""

import re
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from devkit.core import say
from devkit.core.config import UserError
from devkit.core.machine import CommandFailed, Machine, build_dir, quote, source_dir

SCRIPT = Path(__file__).parent / "scripts" / "patches.sh"
USUAL_PACKAGES = ["package/kernel/mac80211", "package/network/services/hostapd"]

# What decides whether a package's patches apply: the patches, the files copied before them, the version.
CHANGED_PACKAGE = re.compile(r"^(package/.+?)/(?:patches[^/]*/|src/|Makefile$)")
# In a package Makefile: $(call PatchDir,$(PKG_BUILD_DIR),$(PATCH_DIR)/ath,ath/)
PATCH_DIR_CALL = re.compile(r"\$\(call PatchDir,\$\(PKG_BUILD_DIR\),\$\(PATCH_DIR\)([^,]*),")


class NotChecked(Exception):
    """Why the patches of one source cannot be tried."""


@dataclass(frozen=True)
class Tree:
    """The OpenWrt source on the build machine."""
    machine: Machine
    path: str

    def run(self, script):
        return self.machine.run(f"cd {quote(self.path)} && {{ {script}\n}}", check=False)

    def has(self, path):
        return self.run(f"[ -e {quote(path)} ]").returncode == 0

    def read(self, path):
        """The text of a file, or nothing if it is not there."""
        return self.run(f"cat {quote(path)}").stdout


def check(settings, profile):
    """Report every patch that fails or needs fuzz; return 1 if there is one."""
    tree = _source_tree(settings, profile)
    dotconfig = _dotconfig(tree)
    packages = _choose_packages(tree, profile)
    calls = _plan(tree, dotconfig, packages)
    if not calls:
        raise UserError("nothing could be checked, for the reasons above")
    results = _apply(tree, build_dir(settings), calls)
    return _summary(results)


def _source_tree(settings, profile):
    path = source_dir(settings, profile)
    tree = Tree(Machine(settings.build.host), path)
    tree.machine.run("true")            # a machine that does not answer is not a missing tree
    if not tree.has("target/linux"):
        raise UserError(f"there is no OpenWrt source in {path} on {tree.machine}; run ./dev build {profile.name}")
    return tree


def _dotconfig(tree):
    """{"CONFIG_X": "value"} for what is set in .config."""
    text = tree.read(".config")
    if not text:
        raise UserError(f"{tree.path} has no .config, which says which kernel to check; build it once first")
    return {name: value.strip('"') for name, value in re.findall(r"^(CONFIG_\w+)=(.*)$", text, re.M)}


# Which packages

def _choose_packages(tree, profile):
    """Those you changed; the ones patched most when there are none or it cannot be known."""
    upstream = f"origin/{profile.branch}" if profile.branch else "@{upstream}"
    changed = _changed_packages(tree, upstream)
    if changed:
        say.step(f"checking the kernel and the packages changed since {upstream}")
        return changed
    why = f"cannot compare with {upstream}" if changed is None else f"no patched package differs from {upstream}"
    say.step(f"{why}; checking the kernel, mac80211 and hostapd")
    return USUAL_PACKAGES


def _changed_packages(tree, upstream):
    """Packages with patches that differ from the remote branch, committed or not; None if that is unknown."""
    base = tree.run(f"git merge-base HEAD {quote(upstream)}")
    if base.returncode:
        return None
    files = tree.run(f"""
        git diff --name-only {quote(base.stdout.strip())} -- package
        git ls-files --others --exclude-standard -- package""").stdout
    changed = {found[1] for found in map(CHANGED_PACKAGE.match, files.splitlines()) if found}
    return sorted(package for package in changed if _has_patches(tree, package))


def _has_patches(tree, package):
    return tree.run(f"ls -d {quote(package)}/patches*").returncode == 0


# What to unpack and which patches go on it

def _plan(tree, dotconfig, packages):
    """The calls of patches.sh, one per source. A source that cannot be tried is reported here."""
    calls = []
    try:
        calls.append(_kernel_call(tree, dotconfig))
    except NotChecked as reason:
        say.warn(f"kernel not checked: {reason}")
    for package in packages:
        try:
            calls.append(_package_call(tree, dotconfig, package))
        except NotChecked as reason:
            say.warn(f"{package} not checked: {reason}")
    return calls


def _kernel_call(tree, dotconfig):
    for setting in ("CONFIG_EXTERNAL_KERNEL_TREE", "CONFIG_KERNEL_GIT_CLONE_URI"):
        if dotconfig.get(setting):
            raise NotChecked(f"{setting} takes it from somewhere else")
    target = dotconfig.get("CONFIG_TARGET_BOARD")
    if not target:
        raise NotChecked(".config names no target (CONFIG_TARGET_BOARD)")
    series = _kernel_series(tree, dotconfig, target)
    version = series + _kernel_patch_level(tree, series)
    kind = "gz" if "-rc" in version else "xz"
    archive = _downloaded(tree, dotconfig, f"linux-{version}.tar.{kind}")
    return _shell_call("check_kernel", version, series, target, archive)


def _kernel_series(tree, dotconfig, target):
    """Such as 6.12, from the Makefile of the target; a subtarget may have its own."""
    subtarget = dotconfig.get("CONFIG_TARGET_SUBTARGET", "")
    makefiles = tree.read(f"target/linux/{target}/{subtarget}/target.mk") + tree.read(f"target/linux/{target}/Makefile")
    testing = dotconfig.get("CONFIG_TESTING_KERNEL") and _make_value(makefiles, "KERNEL_TESTING_PATCHVER")
    series = testing or _make_value(makefiles, "KERNEL_PATCHVER")
    if not re.fullmatch(r"\d+\.\d+", series):
        raise NotChecked(f"target/linux/{target}/Makefile does not say which version in a plain KERNEL_PATCHVER line")
    return series


def _kernel_patch_level(tree, series):
    """Such as .68, or nothing for a first release."""
    details = f"target/linux/generic/kernel-{series}"
    if not tree.has(details):
        raise NotChecked(f"there is no {details}")
    return _make_value(tree.read(details), f"LINUX_VERSION-{series}")


def _make_value(makefile, name):
    found = re.search(rf"^\s*{re.escape(name)}\s*[:?]?=[ \t]*(\S*)", makefile, re.M)
    return found[1] if found else ""


def _package_call(tree, dotconfig, package):
    makefile = tree.read(f"{package}/Makefile")
    if not makefile:
        raise NotChecked("it is not in this tree")
    directories = _patch_directories(makefile)
    archive = _downloaded(tree, dotconfig, _package_archive(tree, package))
    return _shell_call("check_package", package, archive, *directories)


def _patch_directories(makefile):
    """Usually just patches; mac80211 names subdirectories, and the order matters."""
    if re.search(r"^\s*PATCH_DIR\s*[:?]?=", makefile, re.M):
        raise NotChecked("its Makefile moves PATCH_DIR")
    named = PATCH_DIR_CALL.findall(makefile)
    if "define Build/Patch" not in makefile and not named:
        return ["patches"]
    if not named or any("$" in directory for directory in named):
        raise NotChecked("its Makefile applies the patches in a way of its own")
    return [f"patches{directory}" for directory in named]


def _package_archive(tree, package):
    """The archive's name as OpenWrt itself worked it out: every build notes it in tmp/info."""
    info = f"tmp/info/.packageinfo-{package.removeprefix('package/').replace('/', '_')}"
    if not tree.has(info):
        raise NotChecked("OpenWrt has not noted its archive yet; build once first")
    if tree.run(f"[ {quote(package)}/Makefile -nt {quote(info)} ]").returncode == 0:
        raise NotChecked("its Makefile changed after the last build; build again first")
    names = set(re.findall(r"^Source: *(\S+)$", tree.read(info), re.M))
    if len(names) != 1:
        raise NotChecked("it has no source archive" if not names else "it has more than one source archive")
    return names.pop()


def _downloaded(tree, dotconfig, name):
    archive = f"{dotconfig.get('CONFIG_DOWNLOAD_FOLDER') or 'dl'}/{name}"
    if not tree.has(archive):
        raise NotChecked(f"{archive} is not downloaded; build once first")
    return archive


def _shell_call(*words):
    return " ".join(quote(word) for word in words)


# Applying and judging

def _apply(tree, temp_parent, calls):
    """Run patches.sh, report the problems as they appear and return the verdict of every patch."""
    script = "\n".join([
        f"TEMP_PARENT={quote(temp_parent)}",
        f'mkdir -p "$TEMP_PARENT" && cd {quote(tree.path)} || exit 1',
        SCRIPT.read_text(),
        *calls,
        "exit 0",
    ])
    verdicts = []
    patch, said = "", []
    with _output_of(tree.machine, script) as lines:
        for line in lines:
            word, _, rest = line.rstrip("\n").partition(" ")
            if word == "":
                said.append(rest.strip())
            elif word == "SOURCE":
                say.step(rest)
            elif word == "UNUSABLE":
                say.warn(f"not checked: {rest} could not be unpacked")
            elif word == "PATCH":
                patch, said = rest, []
            elif word == "EXIT":
                verdicts.append(_judge(patch, int(rest), said))
    return verdicts


@contextmanager
def _output_of(machine, script):
    """Its lines while it runs. Leaving early closes the pipe, which makes patches.sh clean up and end."""
    process = subprocess.Popen(machine.argv(script), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               text=True, errors="replace")
    try:
        yield process.stdout
    finally:
        process.stdout.close()
        process.wait()
    if process.returncode:
        raise CommandFailed(f"on {machine}: the check stopped before the end; the reason is above")


def _judge(patch, code, said):
    """"exact", "offset", "fuzz" or "failed"; the last two are reported."""
    if code:
        files = _files_where(said, ("FAILED", "ignored", "Skipping patch"))
        say.bad(f"{patch}: rejected by {files or ' / '.join(said[-2:])}")
        return "failed"
    fuzzy = _files_where(said, ("with fuzz",))
    if fuzzy:
        say.bad(f"{patch}: applies only with fuzz to {fuzzy}")
        return "fuzz"
    return "offset" if any("(offset " in line for line in said) else "exact"


def _files_where(said, signs):
    """The files about which patch printed one of the signs."""
    file, found = "", []
    for line in said:
        if line.startswith("patching file "):
            file = line.removeprefix("patching file ")
        elif line.startswith("|+++ "):             # from the patch itself, when the file is missing
            file = line.split()[1].partition("/")[2]
        elif any(sign in line for sign in signs) and file and file not in found:
            found.append(file)
    return ", ".join(found)


def _summary(verdicts):
    failed, fuzz, offset = (verdicts.count(kind) for kind in ("failed", "fuzz", "offset"))
    if not verdicts:
        raise UserError("no patch was found to check")
    moved = f"{offset} at another line, which is fine"
    if failed or fuzz:
        say.bad(f"{failed} of {len(verdicts)} patches rejected, {fuzz} with fuzz ({moved})")
        return 1
    say.ok(f"all {len(verdicts)} patches apply exactly ({moved})")
    return 0
