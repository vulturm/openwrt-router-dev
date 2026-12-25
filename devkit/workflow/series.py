"""Compile every commit of a range on its own. The images are kept as series-COMMIT and
used again, so an interrupted run continues where it stopped. bisect.py uses them too."""

import time

from devkit.build import build, images
from devkit.core import say
from devkit.core.config import UserError


def each(settings, profile, commits):
    """Compile the commits oldest first, also after a failure. Return 1 if any failed."""
    todo = build.resolve(settings, profile, commits)
    if not todo:
        raise UserError(f"there are no commits in {commits}; write the older one first, as in BASE..TIP")
    results = []
    try:
        for number, (commit, subject) in enumerate(todo, 1):
            say.step(f"commit {number} of {len(todo)}: {commit} {subject}")
            start = time.monotonic()
            compiled = image_of(settings, profile, commit) is not None
            minutes = (time.monotonic() - start) / 60
            results.append((commit, compiled, minutes, subject))
    finally:
        _print_table(results)       # also after Ctrl-C or a full disk
    return 0 if all(compiled for _, compiled, _, _ in results) else 1


def _print_table(results):
    print(f"\n{'COMMIT':12} {'RESULT':6} {'MINUTES':>7}  SUBJECT")
    for commit, compiled, minutes, subject in results:
        print(f"{commit:12} {'OK' if compiled else 'FAILED':6} {minutes:7.1f}  {subject}")


def image_of(settings, profile, commit):
    """The image of a commit: the kept one, or a new build. None if it does not compile."""
    name = image_name(commit)
    for image in images.listing(settings, profile):
        if image.name == name:
            say.step(f"using the image {name} from an earlier run")
            return image
    try:
        return build.build(settings, profile, name=name, ref=commit)
    except build.BuildFailed as e:
        say.bad(f"{commit} does not compile: {e}")
        return None


def image_name(commit):
    return f"series-{commit}"
