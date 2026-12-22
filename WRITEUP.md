# I checked how 967 Mac apps sign their updates. None are ready for quantum computers.

**The short version:** of 967 active Mac apps I checked, 0 sign their updates with a post-quantum algorithm, and 288 (29.8%) don't have an EdDSA signature on their newest release at all (141 use old DSA only, 147 have no signature in the feed).

- **0 of 967** apps show any post-quantum signature. That's the baseline.
- **678 of 967 (70.1%)** use EdDSA, and about 85% of Homebrew installs sit on those apps.
- **288 apps (29.8%)** are still on DSA only or have no feed signature, so roughly 3 in 10 have a classical upgrade to finish first.

All numbers come from `data/2026-12-19_census-aggregates_v02.json` in the repo.

This month I got curious about something that sounds boring: how does a Mac app know an update is actually from its developer?

For most apps outside the App Store, the answer is a small open-source framework called Sparkle. The app ships with a public key baked in. When an update comes along, Sparkle checks the update's signature against that key. If they don't match, it won't install. It's a simple, solid design.

The catch is that every one of those keys uses the kind of math a big enough quantum computer can break. Sparkle's maintainers have only just started working on post-quantum signatures. So I figured this was a good moment to take a snapshot of where things stand, before anything changes.

## How I did it

Homebrew keeps metadata on thousands of Mac apps. 1,020 of them check for updates through a Sparkle feed. I wrote some Python to download every one of those feeds and look at how the newest release is signed.

I tried to be a good guest while doing it. I sent one request per server at a time, spaced a few seconds apart. I backed off when a server asked me to, and I set a User-Agent that says what the traffic is. A handful of servers said no, and I left them alone.

140 of the feed addresses have the app's version number built into the URL. Homebrew's own metadata let me work those out, which turned out to be a fun little puzzle by itself.

After throwing out apps that are deprecated or whose feed I couldn't read, I had **967 apps**.

## What I found

| Newest release signed with | Apps | Share |
| --- | ---: | ---: |
| EdDSA (Ed25519) | 561 | 58.0% |
| EdDSA plus old DSA | 117 | 12.1% |
| Old DSA only | 141 | 14.6% |
| No signature in the feed | 147 | 15.2% |
| Something else | 1 | 0.1% |
| **Post-quantum** | **0** | **0%** |

Zero post-quantum signatures. Honestly, that's what I expected: Sparkle doesn't support them yet. That's not a knock on anyone. It just makes the number a baseline.

The good news is that about 7 in 10 apps use EdDSA, which is a sound choice against today's attackers. Popular apps do even better. Weight by Homebrew installs and EdDSA covers about 85% of what people actually run.

The part that stuck with me was the **1 in 7 apps still signing with DSA only**. Sparkle moved off DSA years ago, and newer versions won't even accept DSA-only updates. These apps never finished the *last* upgrade. Another 1 in 7 have no signature in the feed at all, so they probably rely on HTTPS and Apple's code signing (the feed alone can't show whether the app checks anything else).

I also wanted to know if the feeds were telling the truth. A feed shows how an update is signed, but the app decides what it checks. So for the 24 top apps that ship as .zip files, I pulled just the app's settings file out of the download using HTTP range requests. That was about 7 MB in total instead of several gigabytes. Every one matched its feed. That made me a lot more comfortable trusting the bigger numbers.

## Why I think this matters

Here's the idea that made the project click for me.

With encryption, the quantum worry is "harvest now, decrypt later": someone records your traffic today and cracks it in ten years. Signatures don't work that way, but they have their own trap.

To move an app to a new, quantum-safe key, the developer ships an update containing that key. That update is signed with the **old** key. If a quantum computer can already forge the old key by then, it can forge the handover too. So every app has what I've been calling an **authenticity deadline**. The new key has to reach nearly every installed copy *before* that kind of machine exists, not after.

That's why the DSA-only group bugs me. The last migration was easier than this one, and 14.6% of apps still haven't finished it. If the next one goes the same way, a lot of installed apps will still be trusting breakable keys when it counts.

The timing isn't hypothetical either. NIST's [IR 8547](https://csrc.nist.gov/pubs/ir/8547/final), published as a final document on 27 October 2026, sets out a transition away from today's quantum-vulnerable signature algorithms: deprecated after 2030 and disallowed after 2035. Sparkle's maintainer has opened [an issue](https://github.com/sparkle-project/Sparkle/issues/2970) (December 2026, still open) about adding ML-DSA, with EdDSA still required alongside it. It hasn't shipped, so no app can sign that way yet.

## If you ship a Mac app

- If you're still on DSA, or have no feed signature, move to Sparkle 2 with EdDSA. It's the path the post-quantum upgrade will build on.
- When Sparkle ships post-quantum signing, adopt it early, while your old key can still be trusted to hand over to the new one.
- Keep your signing key offline.

## The fine print

- **Scope.** This only covers apps in Homebrew that use Sparkle. Homebrew leans toward developer tools, and install counts are a rough proxy at best.
- **What "newest release" means.** I picked it by the feed's version number, then by date.
- **What I checked.** Mostly the feeds, plus the spot check of the apps themselves.
- **Missing data.** 15 feeds couldn't be fetched and 4 had no releases.
- **No app names.** I'm only publishing totals, not a list of who's behind.
- **Code and data.** Both are open, so I can rerun the whole thing once post-quantum signing ships and see how fast people move. Code: https://github.com/inamis9/pqc-update-signing-census, dashboard: https://inamis9.github.io/pqc-update-signing-census/
