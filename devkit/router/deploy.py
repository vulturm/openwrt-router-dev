"""Write an image to a router and wait until it is back.

deploy() is the whole procedure, in order; restart.py has the part after the write.
Up to _start_sysupgrade() the firmware on the router is untouched, and everything put
there is removed again if a step fails."""

import contextlib
import gzip
import hashlib
import io
import os
import subprocess
import tarfile
import time
import zlib

from devkit.core import hooks, say
from devkit.router import backup, power, preflight, restart, rollback
from devkit.core.config import UserError
from devkit.router.facts import describe, running            # callers use deploy.running
from devkit.core.lock import only_one
from devkit.core.machine import CommandFailed, connect
from devkit.router.restart import ImageFailed                # callers use deploy.ImageFailed

IMAGE_THERE = "/tmp/openwrt-router-dev.bin"
SETTINGS_THERE = "/tmp/openwrt-router-dev-settings.tar.gz"
OTHER_SETTINGS_THERE = "/tmp/openwrt-router-dev-other-settings.tar.gz"


def deploy(settings, router, image, yes=False, check_only=False, allow_missing_firmware=False, settings_to_use=None):
    """The new image gets the settings of the running system. For others, `settings_to_use` is a
    function: it takes files to add, {path: (content, mode)}, and returns the archive to unpack."""
    machine = connect(router)
    with only_one(settings, router):
        data = _read_image(image)
        before = _first_contact(machine, router)
        preflight.nothing_else_at_work(machine, router, before)
        plan = rollback.plan(machine, router, before, image)
        check = plan.check if plan else _address_to_check(machine, router)
        _show_what_changes(router, image, before, plan)
        _warn_without_full_backup(settings, router)
        preflight.no_firmware_is_lost(machine, router, image, allow_missing_firmware)
        _remove(machine, IMAGE_THERE)       # left by a deploy that lost its connection
        other_settings = _other_settings(settings_to_use, plan)
        preflight.enough_memory(machine, router, len(data) + 2 * len(other_settings))     # sysupgrade copies them
        saved = _save_settings(settings, machine, router)

        sysupgrade_may_run = False
        try:
            _copy_image(machine, router, data)
            if other_settings:
                machine.write(OTHER_SETTINGS_THERE, other_settings, mode="600")
                _compare_checksum(machine, OTHER_SETTINGS_THERE, other_settings)
            _test_image(machine, router, bool(other_settings))
            preflight.image_is_for_this_board(machine, router, before)
            if check_only:
                say.ok("every check passed; nothing was written")
                return
            _ask(router, image, plan, yes)
            _run_your_scripts(settings, hooks.BEFORE_DEPLOY, router, image)
            preflight.same_router_as_before(machine, router, before)
            _compare_checksum(machine, IMAGE_THERE, data)
            if other_settings:
                _compare_checksum(machine, OTHER_SETTINGS_THERE, other_settings)
            if plan:
                rollback.arm(machine, plan)
            power.block(settings, router, power.BY_DEPLOY)
            sysupgrade_may_run = True     # and then it needs the files that _clean_up() removes
            _start_sysupgrade(settings, router, machine, bool(other_settings))
        finally:
            if not sysupgrade_may_run:
                _clean_up(machine)

        try:
            restart.follow(machine, router, before, plan, check, saved)
        except restart.NeverRestarted:
            preflight.nothing_else_at_work(machine, router, before)     # it may hang, and still write later
            _clean_up(machine)
            power.unblock(settings, router, power.BY_DEPLOY)
            raise
        except UserError:       # restart.py waited for longer than any write takes
            power.unblock(settings, router, power.BY_DEPLOY)
            raise
        power.unblock(settings, router, power.BY_DEPLOY)
        _run_your_scripts(settings, hooks.AFTER_DEPLOY, router, image)


def _run_your_scripts(settings, moment, router, image):
    profile = settings.profiles.get(image.profile)      # a snapshot has none
    if profile:
        hooks.run(settings, profile, moment, router, image)


def _read_image(image):
    try:
        data = image.path.read_bytes()
    except OSError as e:
        raise UserError(f"cannot read the image {image.path} ({e.strerror}); build it again") from e
    if _sha256(data) != image.sha256:
        raise UserError(f"{image.path} changed since it was built; build it again")
    return data


def _first_contact(machine, router):
    try:
        return running(machine)
    except (CommandFailed, subprocess.TimeoutExpired) as e:
        raise UserError(f"cannot log in to {router.name}, or it is not OpenWrt; "
                        f"try: ssh {router.host} cat /etc/openwrt_release ({e})") from e


def _address_to_check(machine, router):
    """Without a guard the address only serves the last check, so the deploy can do without."""
    address = rollback.check_address(machine, router)
    if address and rollback.answers(machine, address):
        return address
    say.warn(f"{router.name} cannot ping {address or 'a gateway'} now, so its network is not checked after the write")
    return ""


def _show_what_changes(router, image, before, plan):
    say.step(f"{router.name} runs: {describe(before)}")
    say.step(f"to write: {image.profile}/{image.name}, commit {image.commit}, {image.subject}")
    if plan:
        say.step(f"partition {plan.old} stays as it is, the image goes to partition {plan.new}")
    else:
        say.warn("no automatic return on this router: a bad image needs physical access to repair")


def _warn_without_full_backup(settings, router):
    if not backup.newest(settings, router):
        say.warn(f"there is no full copy of this router's flash here; ./dev backup {router.name} makes one")


def _save_settings(settings, machine, router):
    """Keep the router's settings on this machine. They hold passwords, so only the user can read them."""
    archive = _read_settings(machine)
    files = _count_files(archive)
    folder = settings.workspace / "backups" / router.name
    folder.mkdir(parents=True, exist_ok=True)
    folder.parent.chmod(0o700)
    folder.chmod(0o700)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    try:
        private_file = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise UserError(f"{path} already exists; try again in a second, and check the clock of this machine") from None
    with open(private_file, "wb") as out:
        out.write(archive)
    say.step(f"the router's settings are saved in {path} ({files} files)")
    return path


def _read_settings(machine):
    try:
        # Through a file, because Machine.run() returns text and would damage the archive.
        machine.run(f"umask 077; sysupgrade -b {SETTINGS_THERE}")
        return machine.read(SETTINGS_THERE)
    except CommandFailed as e:
        raise UserError(f"could not save the router's settings, so nothing was written: {e}") from e
    finally:
        _remove(machine, SETTINGS_THERE)


def _count_files(archive):
    try:
        unpacked = gzip.decompress(archive)     # also checks that nothing is missing or damaged
        with tarfile.open(fileobj=io.BytesIO(unpacked)) as tar:
            files = sum(member.isfile() for member in tar)
    except (tarfile.TarError, zlib.error, OSError, EOFError) as e:
        raise UserError(f"the copy of the router's settings is damaged, so nothing was written: {e}") from e
    if files == 0:
        raise UserError("the copy of the router's settings is empty, so nothing was written")
    return files


def _copy_image(machine, router, data):
    say.step(f"copying the image to {router.name} ({len(data) // preflight.MB} MB)")
    machine.write(IMAGE_THERE, data, mode="600")
    _compare_checksum(machine, IMAGE_THERE, data)


def _other_settings(settings_to_use, plan):
    if not settings_to_use:
        return b""
    archive = settings_to_use(rollback.files_for_new_image(plan) if plan else {})
    _count_files(archive)       # also checks that it is not damaged
    return archive


def _compare_checksum(machine, path, data):
    arrived = machine.out(f"sha256sum {path}").split(" ")[0]
    if arrived != _sha256(data):
        raise UserError(f"the copy in {path} on the router is damaged; try again")


def _sysupgrade_arguments(has_other_settings):
    return f"-f {OTHER_SETTINGS_THERE} {IMAGE_THERE}" if has_other_settings else IMAGE_THERE


def _test_image(machine, router, has_other_settings):
    test = machine.run(f"sysupgrade -T {_sysupgrade_arguments(has_other_settings)}", check=False)
    _remove(machine, "/tmp/sysupgrade.meta")    # sysupgrade -T leaves it
    if test.returncode != 0:
        said = " / ".join((test.stdout + test.stderr).strip().splitlines()[-3:])
        raise UserError(f"{router.name} refuses this image; is it built for this model? It said: {said}")


def _ask(router, image, plan, yes):
    if plan:
        way_back = f"If the new image cannot reach {plan.check}, the router returns to the old firmware by itself."
    else:
        way_back = "There is NO automatic return to the old firmware."
    question = f"{way_back}\nWrite {image.profile}/{image.name} to {router.name} ({router.host}) and restart it?"
    if not say.confirm(question, yes):
        raise UserError("stopped, nothing was written; answer y, or use --yes when there is no terminal")


def _start_sysupgrade(settings, router, machine, has_other_settings):
    # Detached, because sysupgrade ends every SSH session and would end together with its own.
    done = machine.run(f"start-stop-daemon -S -b -x /sbin/sysupgrade -- {_sysupgrade_arguments(has_other_settings)}", check=False)
    if done.returncode == 255:      # from ssh itself, so sysupgrade may well be running
        say.warn("the connection dropped while sysupgrade was starting; waiting to see what happens")
    elif done.returncode != 0:
        _clean_up(machine)
        power.unblock(settings, router, power.BY_DEPLOY)
        raise UserError(f"sysupgrade did not start, nothing was written: {done.stderr.strip()}")
    say.step("writing; do not unplug the router. It is back in 5 to 10 minutes. Ctrl-C stops only the waiting")


def _clean_up(machine):
    if not rollback.disarm(machine):
        say.warn("could not remove the guard from the router; it removes itself at the next restart")
    _remove(machine, IMAGE_THERE)
    _remove(machine, OTHER_SETTINGS_THERE)


def _remove(machine, path):
    with contextlib.suppress(subprocess.TimeoutExpired):
        if machine.ok(f"rm -f {path}", timeout=40):
            return
    say.warn(f"could not remove {path} from the router; it is gone after a restart")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()
