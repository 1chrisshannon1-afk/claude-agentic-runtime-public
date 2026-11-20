# Proof videos and the one YouTube pathway

`experimental` — how a video leaves this machine for YouTube. There is one way: `live/lib/proof-video/youtube.py`,
calling the YouTube Data API with a stored token. Every video goes through it: a pull request's proof video
through `upload <attempt-dir>`, and a demo or on-demand video through `upload-file`
(`live/lib/proof-video/youtube.py:5-13`). No browser upload is ever the route (`:13`).

The proof-video pipeline itself (filming the local UAT, cutting, narrating, attaching to the ticket) is the
**Lane Control Plane**'s: `bin/proof-video` and the `proof-video` agent are the external package's, credited in the README, and
none of its files are in this repository ([runtime map](../runtime-map.md), lines 215 and 239). The YouTube step
beside it is ours: `youtube.py` and its tests are rows A10.4 and A10.5 of
Our changes, and `upload-file` is row B-T24. The step-by-step how-to for
agents, which route to take, who may run it and what to do with each outcome, is
`live/procedures/video-uploads.md` (row B-T25; kept private: it carries the external package's text). This page says how the
pathway is built; that one says how to use it.

## At a glance

Both routes end in the same file, the same upload core and the same API calls; only how a video reaches
`youtube.py`, which playlist it goes into and where its record is kept differ.

```mermaid
flowchart TD
    UAT["a filmed local UAT, built into a proof video"] --> ATT["proof-video attach<br/>posts the video to the ticket"]
    ATT -->|"youtube.py upload attempt-dir"| YT["live/lib/proof-video/youtube.py"]
    DEMO["a demo or on-demand mp4,<br/>run by a person or on the operator's yes"] -->|"youtube.py upload-file"| YT
    YT --> SEC["the stored token,<br/>read by secret name through gcloud"]
    YT --> API["YouTube Data API:<br/>only the methods in ALLOWED"]
    API --> PR["private video in the<br/>PR proof videos playlist"]
    API --> DP["private video in a private playlist<br/>a person made, Demo by default"]
    YT --> REC["the youtube record: the attempt's state.json,<br/>or one file per video for upload-file"]
```

## The PR route: `upload <attempt-dir>`, called from `proof-video attach`

- **What it uploads.** `youtube.py upload <attempt-dir>` uploads the attempt's `out/proof.mp4`, adds it to the
  "PR proof videos" playlist, reads it back and records `youtube: {video_id, playlist_item_id, verified_at}` in
  the attempt's `state.json` (`live/lib/proof-video/youtube.py:18-25`). Only an attempt already attached to its
  ticket goes: any other state is refused (`:503-507`).
- **Who runs it.** `proof-video attach` calls `youtube.upload` after it has posted the video to the ticket, and
  `proof-video youtube` retries it (`youtube.py:6-7`; row A10.4 of
  Our changes; the call is exercised in
  `live/lib/proof-video/test_youtube.py:1173-1190`, which runs `cmd_attach` with `youtube.upload` replaced). The
  attach runs in the lane's own session, after the PR merges, and only under the `attach_lane_evidence`
  permission, or on the operator's yes when it is not granted (the permission check is the one the test stubs at
  `test_youtube.py:1187`). An upload failure never fails the attach (`test_youtube.py:1192-1200`, `:1254-1260`).
- **Retries never upload twice.** The channel's uploads are searched for the attempt's marker line first
  (`youtube.py:39-40`, `marker_for` at `:292-293`); one run per attempt at a time (`:495-500`, `:482-492`). An outcome that
  may have reached YouTube is recorded `unclear`, and nothing re-uploads it until a person checks YouTube Studio
  and runs `upload --video <id>` or `--confirm-not-uploaded` (`:22-25`, `:43-44`).
- **Exit codes:** 0 verified, 1 failed, 2 usage, 3 not set up, 5 unclear, 6 sign-in or permission refused, never
  retried (`:36-37`, `:103`).

## The demo and on-demand route: `upload-file`

- **What it uploads.** `youtube.py upload-file <mp4> --title <t> [--description <d>] [--playlist <name>]` uploads
  any local `.mp4` as a private video titled `<t>`, with the description followed by the marker line
  `proof-video:on-demand/<sha256 of the file>`, into an existing private playlist, reads it back, and records it
  in `~/.claude/state/youtube-on-demand/<sha256>.json` (`youtube.py:26-34`, `:84-85`, `:672-693`).
- **Who runs it.** A person, or an agent on the operator's yes for that video; no standing permission covers it
  (`youtube.py:8-9`). It is not part of any lane step.
- **Its playlist.** "Demo" by default (`ON_DEMAND_PLAYLIST`, `:84`), or the one `--playlist` names. It must
  already exist, made private by a person in YouTube Studio: this tool never creates a playlist (`:11-12`), and
  a playlist that is not private is refused (`:582-584`). "PR proof videos" is refused as a `--playlist`: it is
  the proof videos' own (`:664-665`).
- **Retries never upload twice.** The marker is searched on every run, so the same file under a different title
  is found and refused rather than uploaded again (`:39-41`, `:580-610`); one run per file at a time, keyed by
  its sha256 (`:693`). Its known limits (the whole file in one request with no resume, a shared daily
  quota, a record removed too early) are in the module docstring (`:47-56`).

## The token and the API

- **The stored token.** The refresh token lives in Google Secret Manager, named by its secret name only:
  `<youtube-token-secret>` (`TOKEN_SECRET`, `youtube.py:76`), in the GCP project at `:74`, read through
  `gcloud` as the account at `:75`, the one Google identity everything here reads secrets as (a decision in the author's log).
  The OAuth client is named by two more secret names, `<oauth-client-id-secret>` and
  `<oauth-client-secret-secret>` (`:77-80`).
  Values are captured and never printed (`:188-196`); the access token lives in memory only (`:44-45`).
- **Signing the channel in** is the operator's, once: `youtube.py auth` opens the Google sign-in in their browser,
  they click Allow, and the token goes to Secret Manager through stdin, never an argument (`:15-17`,
  `:199-216`, `:698-751`). That sign-in is the only time a browser opens; it never uploads.
- **The API, and nothing else.** `ALLOWED` lists the only Data API methods the file may call: inserting a video
  (a resumable session, then the bytes), listing videos, playlists and playlist items, and inserting a playlist
  item (`:92-101`). `call()` refuses any other method, or any other host, before a request is built (`:255-263`),
  and `test_youtube.py:1089-1104` fails if any other method name appears in the file. So nothing updates or
  deletes a video or changes its privacy (`:41-42`). Every insert is private and not made for kids
  (`:386-387`), and the read-back checks it (`:467-472`).
- **The playlists.** The PR route's is the one titled `PLAYLIST_TITLE`, "PR proof videos" (`:83`); `upload-file`'s
  is "Demo" or the one named. For either, exactly one playlist of that title must exist, on the channel
  `CHANNEL_ID` names (`:82`, `:352-362`), or the upload fails.

## Why one pathway

A second way to upload (a browser session in YouTube Studio, a second script) would bypass the marker check, the
private-by-default insert and the allow list above. The operator's rule for proof videos is one consolidated
process, no second upload path (a decision in the author's decision log), and the operator asked on
2026-11-01 for the same API to carry every other video too; the module's docstring states both routes as the one
pathway (`youtube.py:5-13`).

## In the public copy

The public copy of this page and of `youtube.py` carries no channel id and no secret names: the scrub
(`docs/runtime-mirror/scrub.json`, private by rule, not published here) replaces each with a placeholder before
publishing, and the whole-tree scan (`scripts/public_tree.py scan`, with `docs/runtime-mirror/scan.json`, also
private by rule) refuses a channel id, a channel URL, or a
secret name passed to `--secret` or assigned to a `*SECRET` constant that the scrub missed.
