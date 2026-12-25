# Patches and fuzz

OpenWrt keeps its changes to the kernel and to packages as patch files. At
build time they are applied to the original source, one after the other.

## What fuzz is

A patch holds the lines to change and three lines around them, the context, to
find the place. When the source is newer than the patch, `patch` is forgiving:

- **offset**: the context matches, a few lines further down. This is fine.
- **fuzz**: the context does not match, so `patch` ignores part of it and takes
  the nearest place that looks similar.
- **rejected**: no place was found. The build stops.

## Why it matters

With fuzz the build goes on without an error. Most of the time the place is
right. Sometimes it is a similar block in another function, and you get a
driver that compiles and misbehaves.

## Check them

Build the profile once, so that the sources are there, then:

    ./dev patches

It applies the patches to fresh copies in a temporary directory and names every
one that is rejected or needs fuzz. It checks the kernel and the packages you
changed compared with the remote branch; if there are none, mac80211 and hostapd.
What it could not check, it says.

## Refresh a patch

Refreshing writes the patch again with the right context. In the source tree,
on the machine that compiles:

    make target/linux/refresh V=s                  # the kernel
    make package/kernel/mac80211/refresh V=s       # a package

Then look at what changed:

    git diff

Refreshing keeps the place that `patch` chose, right or wrong. For each patch
that had fuzz, check that its lines are still in the function they belong to.
If not, correct it by hand; OpenWrt explains how in
[working with patches](https://openwrt.org/docs/guide-developer/toolchain/use-patches-with-buildsystem).

Run `./dev patches` again, then commit and push.
