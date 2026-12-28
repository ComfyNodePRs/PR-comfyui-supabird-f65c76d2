# SupaBird for ComfyUI

Two nodes that send what you generate to [SupaBird](https://supabird.io): upload the image or video with a caption, then save it as a draft or schedule it to X, LinkedIn, Threads, Bluesky, Instagram, TikTok or a Facebook Page.

SupaBird is a paid app with a free trial; there is no free plan. You need a SupaBird account and an API key.

## Install

In ComfyUI-Manager, search for **SupaBird**. Or with comfy-cli:

```
comfy node install supabird
```

Or clone this repository into `ComfyUI/custom_nodes/`. There is nothing else to install: the nodes use only what ComfyUI already has. Restart ComfyUI.

## API key

Create a key in SupaBird under **Profile → API & Apps** and put it, alone, in the file `ComfyUI/user/__supabird/api_key.txt` (create the folder). With `--user-directory` or `--base-directory`, it is `__supabird/api_key.txt` inside your user folder. The error message of the node shows the exact path.

The key is never a node field, so it is not saved in your workflows or in the metadata of your images. It is sent only to `https://api.supabird.io`.

## Turn on scheduling

Out of the box the nodes only save drafts, so a workflow you got from someone else can't schedule anything on your accounts. To allow scheduling, create the file `ComfyUI/user/__supabird/allow_scheduling.txt` (next to the key file) with the word `yes` in it. No node or workflow setting can turn this on. Delete the file to turn it off.

Without it, a schedule mode stops with an error and nothing is sent, not even a draft.

**Once it is on, any workflow you queue can schedule,** including one from someone else with scheduling preselected. Check `mode` and the caption before you run a workflow that isn't yours.

## Nodes (category "SupaBird")

### SupaBird: Save Draft or Schedule

Connect an `image`, a `video`, or both, and write a caption.

| Input | What it does |
| --- | --- |
| `mode` | `save as draft` (default), `schedule: next free slot` or `schedule: at scheduled_time` (see Turn on scheduling) |
| `x`, `linkedin`, `threads`, `bluesky`, `instagram`, `tiktok`, `facebook` | The networks. Only X is on by default |
| `social_set` | Name, id or handle of the social set. Empty: your default set |
| `scheduled_time` | `YYYY-MM-DD HH:MM`, local time of the computer running ComfyUI (or add an offset, like `+02:00`) |
| `on_duplicate` | `skip` (default) or `send again`, see below |
| `tiktok_privacy`, `tiktok_music_consent` | Needed to schedule to TikTok. Turning the consent on means you agree to TikTok's [Music Usage Confirmation](https://www.tiktok.com/legal/page/global/music-usage-confirmation/en) |

Outputs: `status` (what happened; connect it to **Preview Any** to read it) and `post_id`.

There is no "post now".

An example workflow is in `example_workflows/`.

### SupaBird: Social Sets

Lists your social sets and the accounts connected to each. It only reads.

## Re-running a queue

- All pictures of a batch or list go into **one** post (up to 20 files, one video at most).
- Queueing again with nothing changed does not send again: ComfyUI reuses the node's last result.
- After a restart, the node remembers what it sent (`user/__supabird/sent.json`, the last 500) and skips an identical post: same pixels or video, caption, networks, social set, mode and time.
- Change anything, including a new seed upstream, and it is a new post. A batch count of 10 with a random seed makes 10 drafts.
- To send the same post again on purpose (for example after deleting it in SupaBird), set `on_duplicate` to `send again`.
- If a save or schedule ends without an answer (network drop, server error), the node does not repeat it until you set `send again`. Check SupaBird first.

## Before you share or load a workflow

- The caption, social set and `mode` are part of the workflow and of the image metadata, like any node value.
- With scheduling turned on, check `mode` and the caption in a workflow you got from someone else: it schedules them on your account. With it off (the default), it can't.
- Other custom nodes run with your rights and could read the key or turn scheduling on. Install only nodes you trust.
- ComfyUI has no sign-in of its own. Anyone who can reach your ComfyUI server can run a workflow that uses your key, so don't open it to a network you don't trust.

## Files and limits

- Images are uploaded as new PNG files without prompt or workflow metadata (JPEG if the PNG would be 15 MB or more).
- Videos are uploaded as H.264 MP4 with the file's metadata removed, up to 512 MB.
- Each network has its own media limits. SupaBird reports a network that can't take the post in the `status` text.

Privacy: https://supabird.io/privacy · Terms: https://supabird.io/terms

## Tests

They run against a local mock server, with ComfyUI's Python:

```
COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests
```

MIT licence.
