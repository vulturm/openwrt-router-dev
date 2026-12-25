"""What the user sees. One line per step, plain words."""

import time


def step(text):
    print(f"{time.strftime('%H:%M:%S')}  {text}", flush=True)


def ok(text):
    print(f"{time.strftime('%H:%M:%S')}  OK    {text}", flush=True)


def warn(text):
    print(f"{time.strftime('%H:%M:%S')}  WARN  {text}", flush=True)


def bad(text):
    print(f"{time.strftime('%H:%M:%S')}  FAIL  {text}", flush=True)


def confirm(question, yes=False):
    """True if the user agrees; without a terminal only --yes agrees."""
    if yes:
        return True
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False
