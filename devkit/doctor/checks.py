"""What ./dev doctor checks. Every check adds lines to a Report and changes nothing."""

import re
from pathlib import Path

from devkit.core import hooks, say
from devkit.core.config import UserError
from devkit.core.machine import Machine, build_dir, quote
from devkit.router import power

TIMEOUT = 25     # seconds, for each command on another machine
SCRIPTS = Path(__file__).parent / "scripts"
PACKAGES = "https://openwrt.org/docs/guide-developer/toolchain/install-buildsystem"


class Report:
    """Lines about one subject, kept until it is their turn to be printed."""

    def __init__(self, title):
        self.title = title
        self.lines = []
        self.failed = False

    def ok(self, text):
        self.lines.append((say.ok, text))

    def warn(self, text):
        self.lines.append((say.warn, text))

    def bad(self, text):
        self.lines.append((say.bad, text))
        self.failed = True

    def print(self):
        for show, text in self.lines:
            show(f"{self.title}: {text}")


def build_machine_answers(report, build):
    done = build.run("true", check=False, timeout=TIMEOUT)
    if done.returncode == 0:
        report.ok(f"{build} answers")
    else:
        report.bad(ssh_advice(build.host, done.stderr, f"run ssh-copy-id {build.host}"))


def build_machine(report, build, settings):
    script = (SCRIPTS / "build-machine.sh").read_text()
    done = build.run(f"dir={quote(build_dir(settings))}\n{script}", check=False, timeout=TIMEOUT)
    missing = re.findall(r"^missing=(.*)$", done.stdout, re.M)
    facts = _facts(done.stdout)
    if not facts.get("free_kb"):
        report.bad(f"the checks did not run there: {_last_line(done.stderr)}")
        return

    if missing:
        report.bad(f"install what is missing: {' '.join(missing)} (packages: {PACKAGES})")
    else:
        report.ok("has the commands and headers OpenWrt needs")

    path = facts["dir"]
    free = int(facts["free_kb"]) // 1024**2
    wanted = settings.build.min_free_gb
    if free < wanted:
        report.bad(f"{free} GB free for {path}, the build wants {wanted}; free some, or change dir or min_free_gb in [build]")
    else:
        report.ok(f"{free} GB free for {path}")

    if re.search(r"\s", path):
        report.bad(f"the path {path!r} has a space, which OpenWrt cannot build in; change dir in [build]")
    if "ignores_case" in facts:
        report.bad(f"the disk of {path} ignores upper and lower case, OpenWrt needs one that does not; change dir in [build]")
    if facts["uid"] == "0":
        report.bad("you are root there, and OpenWrt refuses to build as root; use a normal user")


def profile(report, build, settings, profile):
    _profile_files(report, settings, profile)
    if profile.repo:
        _repo(report, build, profile)
    else:
        _source(report, build, profile)
    if not report.lines:
        report.ok("its config and its source are there")


def _profile_files(report, settings, profile):
    for name in (*profile.config, *profile.feeds):
        if not (settings.root / name).is_file():
            report.bad(f"there is no {name}, which the profile names")
    try:
        for moment in hooks.MOMENTS:
            hooks.scripts(settings, profile, moment)
    except UserError as e:
        report.bad(str(e))
    if report.failed:
        return
    if not profile.config:
        if profile.repo:
            report.warn("no config is set, and a fresh clone has none; set config in the profile")
        return

    names = " + ".join(profile.config)
    config = "\n".join((settings.root / name).read_text(errors="replace") for name in profile.config)
    if not re.search(r"^CONFIG_TARGET_\w+=y", config, re.M):
        report.bad(f"{names} names no CONFIG_TARGET; make it with ./scripts/diffconfig.sh")
    elif _needs_way_back(settings) and "CONFIG_PACKAGE_uboot-envtools=y" not in config:
        report.warn(f"{names} does not name uboot-envtools; if the image has none, a router with rollback "
                    "refuses it. Add CONFIG_PACKAGE_uboot-envtools=y")


def _needs_way_back(settings):
    return any(router.rollback == "linksys-dual-boot" for router in settings.routers.values())


def _repo(report, build, profile):
    """Asked on the build machine, because that is where it is cloned."""
    never_ask = "GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=6'"
    what = f"--heads -- {quote(profile.repo)}"
    if profile.branch:
        what += f" {quote('refs/heads/' + profile.branch)}"
    done = build.run(f"{never_ask} git ls-remote {what}", check=False, timeout=TIMEOUT)
    if done.returncode:
        report.bad(f"{build} cannot read {profile.repo}; check the URL, then try there: git ls-remote {quote(profile.repo)}")
    elif not done.stdout.strip():
        report.bad(f"{profile.repo} has no branch {profile.branch}; fix branch in the profile")


def _source(report, build, profile):
    source = quote(profile.source)
    if not build.ok(f"[ -f {source}/include/toplevel.mk ]", timeout=TIMEOUT):
        report.bad(f"{profile.source} on {build} is not an OpenWrt source tree; fix source in the profile")
    elif not profile.config and not build.ok(f"grep -q '^CONFIG_TARGET_.*=y' {source}/.config", timeout=TIMEOUT):
        report.bad(f"{profile.source} has no .config that names a target; run make menuconfig there or set config")


def router(report, router):
    if not router.host:
        report.bad("host is empty; write it as root@address in config/local/settings.toml")
        return
    done = Machine(router.host).run((SCRIPTS / "router.sh").read_text(), check=False, timeout=TIMEOUT)
    if done.returncode == 255:     # ssh itself failed
        report.bad(ssh_advice(router.host, done.stderr, "add your public key to /etc/dropbear/authorized_keys on it"))
        return
    facts = _facts(done.stdout)
    if not facts.get("openwrt"):
        report.bad(f"{router.host} is not OpenWrt; check the host in config/local/settings.toml")
        return
    report.ok(f"{facts.get('board') or 'unknown board'}, {facts['openwrt']}")
    if router.rollback == "linksys-dual-boot":
        _dual_boot(report, facts.get("boot_part"))


def _dual_boot(report, boot_part):
    if boot_part in ("1", "2"):
        report.ok(f"boots from partition {boot_part}; the other one is the way back")
    else:
        report.bad('fw_printenv boot_part does not work; install uboot-envtools, or set rollback = "none"')


def power_command(report, settings, router):
    try:
        report.ok(f"the plug answers: {power.switch(settings, router, 'status')}")
    except UserError as e:
        report.bad(str(e))
    reason = power.why_blocked(settings, router)
    if reason:
        report.warn(f"switching it off is refused: {reason}")


def ssh_advice(host, stderr, add_key):
    """Why an SSH connection failed and what to do; `add_key` says how to add a key there."""
    if "IDENTIFICATION HAS CHANGED" in stderr:
        address = host.rpartition("@")[2]
        return f"its SSH host key changed; if you reinstalled it, run: ssh-keygen -R {address}, then: ssh {host}"
    if "Host key verification failed" in stderr:
        return f"this machine does not know its host key yet; log in once by hand: ssh {host}"
    if "Permission denied" in stderr or "Too many authentication failures" in stderr:
        return f"it answers but refuses your SSH key; {add_key}, then try: ssh {host}"
    if "Could not resolve" in stderr:
        return f"its name is not known; check the host in config/local/settings.toml, then try: ssh {host}"
    return f"no answer from {host}; check that it is on and the address is right, then try: ssh {host}"


def _facts(text):
    """key=value lines as a dict."""
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def _last_line(text):
    return text.strip().splitlines()[-1] if text.strip() else "no output"
