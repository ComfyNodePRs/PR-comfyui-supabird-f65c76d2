"""Turn ComfyUI's IMAGE and VIDEO values into files SupaBird accepts, without workflow metadata."""

import io
import os

import numpy as np
from PIL import Image

MAX_FILES = 20
MAX_IMAGE_BYTES = 15 * 1024 * 1024  # each image must be under this
MAX_VIDEO_BYTES = 512 * 1024 * 1024


def frames(image_values):
    """All pictures in one or more IMAGE batches, as uint8 arrays."""
    out = []
    for batch in image_values:
        if batch is None:
            continue
        for tensor in batch:
            array = np.clip(tensor.detach().cpu().numpy() * 255.0 + 0.5, 0, 255).astype(np.uint8)
            if array.ndim != 3 or array.shape[2] not in (1, 3, 4):
                raise ValueError(f"Unsupported image shape {array.shape}.")
            out.append(array)
    return out


def encode_image(array, number):
    """(filename, content_type, bytes). A new file with pixels only: no prompt or workflow inside."""
    picture = Image.fromarray(array[:, :, 0] if array.shape[2] == 1 else array)
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    if buffer.tell() < MAX_IMAGE_BYTES:
        return f"comfyui-{number}.png", "image/png", buffer.getvalue()
    buffer = io.BytesIO()
    picture.convert("RGB").save(buffer, format="JPEG", quality=92)
    if buffer.tell() >= MAX_IMAGE_BYTES:
        raise ValueError("The image is over SupaBird's 15 MB limit even as JPEG. Make it smaller.")
    return f"comfyui-{number}.jpg", "image/jpeg", buffer.getvalue()


def _strip_metadata(source, target):
    """Copy the video and audio streams to a new MP4, leaving the container's tags behind."""
    import av

    with av.open(source) as inp, av.open(target, "w", format="mp4", options={"movflags": "faststart"}) as out:
        streams = {
            s: out.add_stream_from_template(s)
            for s in inp.streams
            if s.type in ("video", "audio") and s.codec_context is not None
        }
        for packet in inp.demux(list(streams)):
            if packet.dts is None:
                continue
            packet.stream = streams[packet.stream]
            out.mux(packet)


def encode_video(video, workdir):
    """Write a VIDEO as a clean H.264 MP4 in workdir. Returns (path, duration_seconds)."""
    from comfy_api.latest import Types

    saved = os.path.join(workdir, "saved.mp4")
    clean = os.path.join(workdir, "video.mp4")
    video.save_to(saved, format=Types.VideoContainer.MP4, codec=Types.VideoCodec.H264)
    _strip_metadata(saved, clean)
    if os.path.getsize(clean) > MAX_VIDEO_BYTES:
        raise ValueError("The video is over SupaBird's 512 MB limit.")
    return clean, float(video.get_duration())
