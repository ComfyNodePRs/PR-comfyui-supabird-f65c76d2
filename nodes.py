"""The two ComfyUI nodes."""

import datetime
import hashlib
import json
import logging
import tempfile

from . import media, storage
from .client import SupaBirdClient, SupaBirdError

log = logging.getLogger("comfyui-supabird")

DRAFT = "save as draft"
NEXT_SLOT = "schedule: next free slot"
AT_TIME = "schedule: at scheduled_time"
SKIP = "skip"
AGAIN = "send again"
NETWORKS = {
    "x": "X",
    "linkedin": "LinkedIn",
    "threads": "Threads",
    "bluesky": "Bluesky",
    "instagram": "Instagram",
    "tiktok": "TikTok",
    "facebook": "Facebook Page",
}
CHOOSE = "(choose for TikTok)"
TIKTOK_PRIVACY = [CHOOSE, "PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"]


def parse_time(text):
    """A future time as UTC ISO 8601. Without an offset it is the ComfyUI computer's local time."""
    try:
        when = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Write scheduled_time as YYYY-MM-DD HH:MM, for example 2027-01-15 09:30.") from None
    if len(text.strip()) < 16:
        raise ValueError("scheduled_time needs a date and a time: YYYY-MM-DD HH:MM.")
    when = when.astimezone(datetime.timezone.utc)
    now = datetime.datetime.now(datetime.timezone.utc)
    if when <= now:
        raise ValueError("scheduled_time is in the past.")
    if when > now + datetime.timedelta(days=365):
        raise ValueError("scheduled_time can be at most a year ahead.")
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_body(caption, networks, social_set, mode, scheduled_time, tiktok_privacy, tiktok_consent):
    """The request body without media. Never sets post_now."""
    text = caption.strip()
    if not text:
        raise ValueError("Write a caption.")
    if len(text) > 25000:
        raise ValueError("The caption is over 25,000 characters.")
    if not networks:
        raise ValueError("Turn on at least one network.")
    body = {"text": text, "networks": networks}
    if social_set.strip():
        body["social_set"] = social_set.strip()
    if mode == NEXT_SLOT:
        body["next_slot"] = True
    elif mode == AT_TIME:
        body["scheduled_at"] = parse_time(scheduled_time)
    elif mode != DRAFT:
        raise ValueError(f"Unknown mode: {mode}")
    if mode != DRAFT and "tiktok" in networks:
        if tiktok_privacy not in TIKTOK_PRIVACY[1:]:
            raise ValueError("Choose tiktok_privacy: who can see the TikTok post.")
        if tiktok_consent is not True:
            raise ValueError("To post to TikTok, agree to TikTok's Music Usage Confirmation (tiktok_music_consent).")
        body["tiktok"] = {"privacy": tiktok_privacy, "music_consent": True}
    return body


def _notes(result):
    cross = result.get("cross_post") or {}
    lines = []
    for w in [*(result.get("warnings") or []), *(cross.get("skipped") or []), *(cross.get("warnings") or [])]:
        if isinstance(w, str):
            lines.append(w)
        else:
            name = NETWORKS.get(w.get("network"), w.get("network"))
            lines.append(f"{name}: {w.get('reason') or w.get('message')}")
    return lines


def _digest(key, body, pictures, video):
    h = hashlib.sha256()
    h.update(key.encode())
    h.update(json.dumps(body, sort_keys=True).encode())
    for array in pictures:
        h.update(str(array.shape).encode())
        h.update(array.tobytes())
    if video:
        with open(video[0], "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
    return h.hexdigest()


def send(client, key, body, pictures, video, on_duplicate):
    """Upload and save or schedule, once per identical content. Returns (message, id)."""
    digest = _digest(key, body, pictures, video)
    previous = storage.lookup(digest)
    if previous and on_duplicate != AGAIN:
        if previous.get("state") == "done":
            return (
                f"Skipped: this exact post was already sent (id {previous.get('id')}). "
                f'Set on_duplicate to "{AGAIN}" to send another copy.',
                previous.get("id") or "",
            )
        raise SupaBirdError(
            "An earlier run of this exact post ended without an answer from SupaBird, so it may exist already. "
            f'Check SupaBird first. To send it anyway, set on_duplicate to "{AGAIN}".'
        )

    files = [media.encode_image(array, i + 1) for i, array in enumerate(pictures)]
    body = {**body, "media_ids": [client.upload(files, video)]}
    is_draft = "next_slot" not in body and "scheduled_at" not in body

    storage.record(digest, {"state": "pending"})
    try:
        result = client.create_draft(body) if is_draft else client.create_post(body)
    except SupaBirdError as e:
        if e.uncertain:
            raise SupaBirdError(
                f"{e} It is not known whether SupaBird saved the post: check SupaBird before sending it again.",
                e.code,
                e.status,
                uncertain=True,
            ) from None
        storage.forget(digest)
        raise
    post_id = str(result.get("id") or "")
    storage.record(digest, {"state": "done", "id": post_id})

    if is_draft:
        message = f"Draft saved in SupaBird (id {post_id}). Nothing was posted."
    else:
        when = result.get("scheduled_at") or body.get("scheduled_at") or "the next free slot"
        message = f"Scheduled in SupaBird for {when} (id {post_id})."
    notes = _notes(result)
    if notes:
        message += "\n" + "\n".join(notes)
    return message, post_id


class SupaBirdPost:
    DESCRIPTION = (
        "Upload the image or video to SupaBird with a caption and save it as a draft, or schedule it. "
        "All pictures of a batch or list go into one post. The API key is read from a key file on this "
        "computer, never from the workflow."
    )
    CATEGORY = "SupaBird"
    FUNCTION = "run"
    OUTPUT_NODE = True
    INPUT_IS_LIST = True  # a list of images becomes one post, not one post per image
    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("status", "post_id")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "caption": ("STRING", {"multiline": True, "default": ""}),
                "mode": ([DRAFT, NEXT_SLOT, AT_TIME], {"default": DRAFT}),
                **{name: ("BOOLEAN", {"default": name == "x"}) for name in NETWORKS},
                "social_set": ("STRING", {"default": "", "tooltip": "Name, id or handle. Empty: your default set."}),
                "scheduled_time": (
                    "STRING",
                    {"default": "", "tooltip": "YYYY-MM-DD HH:MM, local time of the ComfyUI computer."},
                ),
                "on_duplicate": (
                    [SKIP, AGAIN],
                    {"default": SKIP, "tooltip": "What to do when this exact post was already sent."},
                ),
                "tiktok_privacy": (TIKTOK_PRIVACY, {"default": CHOOSE}),
                "tiktok_music_consent": (
                    "BOOLEAN",
                    {"default": False, "tooltip": "I agree to TikTok's Music Usage Confirmation."},
                ),
            },
            "optional": {"image": ("IMAGE",), "video": ("VIDEO",)},
        }

    def run(self, **inputs):
        # INPUT_IS_LIST hands every input over as a list.
        image = inputs.pop("image", None) or []
        videos = [v for v in (inputs.pop("video", None) or []) if v is not None]
        value = {name: values[0] for name, values in inputs.items()}

        pictures = media.frames(image)
        if not pictures and not videos:
            raise ValueError("Connect an image or a video.")
        if len(videos) > 1:
            raise ValueError("A SupaBird post takes one video.")
        if len(pictures) + len(videos) > media.MAX_FILES:
            raise ValueError(f"A post holds up to {media.MAX_FILES} files.")

        body = build_body(
            value["caption"],
            [name for name in NETWORKS if value[name]],
            value["social_set"],
            value["mode"],
            value["scheduled_time"],
            value["tiktok_privacy"],
            value["tiktok_music_consent"],
        )
        if value["mode"] != DRAFT and not storage.scheduling_allowed():
            raise ValueError(
                "Scheduling is turned off on this computer, so nothing was sent. To turn it on, create the file "
                f'{storage.scheduling_file()} containing the word yes. Or set mode to "{DRAFT}".'
            )
        key = storage.api_key()
        client = SupaBirdClient(key)
        with tempfile.TemporaryDirectory() as workdir:
            video = media.encode_video(videos[0], workdir) if videos else None
            message, post_id = send(client, key, body, pictures, video, value["on_duplicate"])
        log.info("%s", message)
        return {"ui": {"text": [message]}, "result": (message, post_id)}


class SupaBirdSocialSets:
    DESCRIPTION = "List your SupaBird social sets and their connected networks. Only reads."
    CATEGORY = "SupaBird"
    FUNCTION = "run"
    OUTPUT_NODE = True
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("social_sets",)

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}}

    @classmethod
    def IS_CHANGED(cls):
        return float("nan")  # always read the current list

    def run(self):
        lines = []
        for s in SupaBirdClient(storage.api_key()).social_sets():
            accounts = ", ".join(
                f"{NETWORKS.get(a.get('network'), a.get('network'))} @{a.get('username') or a.get('name')}"
                for a in s.get("socials") or []
            )
            default = " (default)" if s.get("is_default") else ""
            lines.append(f"{s.get('name')}{default} | id: {s.get('id')} | {accounts or 'no accounts connected'}")
        text = "\n".join(lines) or "No social sets."
        return {"ui": {"text": [text]}, "result": (text,)}


NODE_CLASS_MAPPINGS = {"SupaBirdPost": SupaBirdPost, "SupaBirdSocialSets": SupaBirdSocialSets}
NODE_DISPLAY_NAME_MAPPINGS = {
    "SupaBirdPost": "SupaBird: Save Draft or Schedule",
    "SupaBirdSocialSets": "SupaBird: Social Sets",
}
