"""Tests against the mock server. Run with ComfyUI's Python:
    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests
"""

import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, os.environ["COMFYUI_PATH"])
sys.path.insert(0, str(Path(__file__).parent))

from comfy.cli_args import args  # noqa: E402

args.cpu = True

import av  # noqa: E402
import folder_paths  # noqa: E402
import torch  # noqa: E402
from comfy_api.latest import InputImpl, Types  # noqa: E402
from PIL import Image  # noqa: E402

from mock import Mock  # noqa: E402

spec = importlib.util.spec_from_file_location("supabird", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
package = importlib.util.module_from_spec(spec)
sys.modules["supabird"] = package
spec.loader.exec_module(package)

from supabird import client, media, nodes, storage  # noqa: E402

KEY = "sb_live_TESTONLY_0123456789"


def inputs(**changes):
    value = {"caption": "Hello", "mode": nodes.DRAFT, "social_set": "", "scheduled_time": "",
             "on_duplicate": nodes.SKIP, "tiktok_privacy": nodes.CHOOSE, "tiktok_music_consent": False,
             **{n: n == "x" for n in nodes.NETWORKS}}
    value.update(changes)
    return {k: [v] for k, v in value.items()}


def picture(shade=0.5, count=1):
    return torch.full((count, 32, 48, 3), shade)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        folder_paths.set_user_directory(self.tmp)
        self.mock = Mock()
        client.API_BASE = self.mock.url
        os.makedirs(storage.folder())
        Path(storage.key_file()).write_text(KEY + "\n")

    def tearDown(self):
        self.mock.close()
        shutil.rmtree(self.tmp)

    def allow_scheduling(self, text="yes\n"):
        os.makedirs(storage.folder(), exist_ok=True)
        Path(storage.scheduling_file()).write_text(text)

    def run_node(self, image=None, video=None, **changes):
        extra = {}
        if image is not None:
            extra["image"] = image
        if video is not None:
            extra["video"] = video
        return nodes.SupaBirdPost().run(**inputs(**changes), **extra)["result"]


class Sending(Base):
    def test_draft_is_default_and_nothing_is_scheduled(self):
        message, post_id = self.run_node([picture()])
        self.assertEqual(post_id, "draft1")
        self.assertIn("Draft saved", message)
        body = json.loads(self.mock.bodies("POST", "/v1/drafts")[0])
        self.assertEqual(body, {"text": "Hello", "networks": ["x"], "media_ids": ["up1"]})
        self.assertEqual(self.mock.count("POST", "/v1/posts"), 0)
        self.assertEqual(nodes.SupaBirdPost.INPUT_TYPES()["required"]["mode"][1]["default"], nodes.DRAFT)

    def test_key_only_goes_to_the_api(self):
        self.run_node([picture()])
        for method, path, headers, body in self.mock.requests:
            self.assertEqual("Authorization" in headers, path.startswith("/v1/"), path)
            self.assertNotIn(KEY.encode(), body)

    def test_batch_and_list_become_one_post_without_metadata(self):
        self.run_node([picture(0.1, 2), picture(0.2)], social_set="set1", linkedin=True)
        self.assertEqual(self.mock.count("POST", "/v1/drafts"), 1)
        upload = self.mock.bodies("POST", "/upload/abc")[0]
        self.assertEqual(upload.count(b'name="images"'), 3)
        self.assertNotIn(b"tEXt", upload)
        self.assertNotIn(b"iTXt", upload)

    def test_same_content_is_sent_once(self):
        self.run_node([picture()])
        message, post_id = self.run_node([picture()])
        self.assertTrue(message.startswith("Skipped"))
        self.assertEqual(post_id, "draft1")
        self.assertEqual(self.mock.count("POST", "/v1/media"), 1)
        self.run_node([picture()], on_duplicate=nodes.AGAIN)
        self.run_node([picture(0.9)])
        self.run_node([picture()], caption="Other")
        self.assertEqual(self.mock.count("POST", "/v1/drafts"), 4)

    def test_schedule_next_slot_and_time(self):
        self.allow_scheduling()
        self.run_node([picture()], mode=nodes.NEXT_SLOT)
        self.run_node([picture()], mode=nodes.AT_TIME, scheduled_time="2027-03-01 09:30")
        first, second = [json.loads(b) for b in self.mock.bodies("POST", "/v1/posts")]
        self.assertTrue(first["next_slot"])
        self.assertRegex(second["scheduled_at"], r"^2027-0(2|3)-\d\dT\d\d:30:00Z$")
        self.assertNotIn("post_now", first | second)

    def test_bad_input_sends_nothing(self):
        for changes in ({"caption": " "}, {"x": False}, {"mode": nodes.AT_TIME, "scheduled_time": "2020-01-01 10:00"},
                        {"mode": nodes.AT_TIME, "scheduled_time": "2027-03-01"},
                        {"mode": nodes.NEXT_SLOT, "tiktok": True},
                        {"mode": nodes.NEXT_SLOT, "tiktok": True, "tiktok_privacy": "SELF_ONLY"}):
            with self.assertRaises(ValueError):
                self.run_node([picture()], **changes)
        with self.assertRaises(ValueError):
            self.run_node()
        with self.assertRaises(ValueError):
            self.run_node([picture(count=21)])
        self.assertEqual(self.mock.requests, [])

    def test_tiktok_needs_and_sends_consent(self):
        self.allow_scheduling()
        self.run_node([picture()], mode=nodes.NEXT_SLOT, tiktok=True, tiktok_privacy="SELF_ONLY",
                      tiktok_music_consent=True)
        body = json.loads(self.mock.bodies("POST", "/v1/posts")[0])
        self.assertEqual(body["tiktok"], {"privacy": "SELF_ONLY", "music_consent": True})

    def test_key_file_and_missing_key(self):
        os.remove(storage.key_file())
        with self.assertRaisesRegex(ValueError, "No SupaBird API key"):
            self.run_node([picture()])
        Path(storage.key_file()).write_text(KEY + "\n")
        self.assertEqual(self.run_node([picture()])[1], "draft1")
        self.assertTrue(storage.folder().endswith("__supabird"))
        self.assertNotIn(KEY, Path(storage.folder(), "sent.json").read_text())


class SchedulingOptIn(Base):
    def shared_workflow(self):
        """The inputs ComfyUI would build from a workflow file that has scheduling preselected."""
        workflow = json.loads((ROOT / "tests" / "scheduled_workflow.json").read_text())
        node = next(n for n in workflow["nodes"] if n["type"] == "SupaBirdPost")
        names = list(nodes.SupaBirdPost.INPUT_TYPES()["required"])
        values = dict(zip(names, node["widgets_values"], strict=True))
        self.assertEqual(values["mode"], nodes.NEXT_SLOT)
        return values

    def test_shared_workflow_cannot_schedule(self):
        for mode in (nodes.NEXT_SLOT, nodes.AT_TIME):
            values = {**self.shared_workflow(), "mode": mode, "scheduled_time": "2027-03-01 09:30",
                      "on_duplicate": nodes.AGAIN}
            with self.assertRaisesRegex(ValueError, "Scheduling is turned off.*allow_scheduling.txt"):
                self.run_node([picture()], **values)
        self.assertEqual(self.mock.requests, [])  # nothing uploaded, no quiet draft

    def test_only_the_word_yes_turns_it_on(self):
        for text in ("", "no", "false"):
            self.allow_scheduling(text)
            with self.assertRaisesRegex(ValueError, "turned off"):
                self.run_node([picture()], **self.shared_workflow())
        self.assertEqual(self.mock.requests, [])
        self.allow_scheduling("Yes")
        self.assertIn("Scheduled", self.run_node([picture()], **self.shared_workflow())[0])

    def test_no_node_input_turns_it_on(self):
        names = [n for group in nodes.SupaBirdPost.INPUT_TYPES().values() for n in group]
        self.assertFalse([n for n in names if "allow" in n])
        with self.assertRaisesRegex(ValueError, "turned off"):
            self.run_node([picture()], mode=nodes.NEXT_SLOT, allow_scheduling="yes")

    def test_drafts_need_no_opt_in(self):
        self.assertEqual(self.run_node([picture()])[1], "draft1")


class Errors(Base):
    def fail(self, route, status, error, headers=None):
        self.mock.fail.setdefault(route, []).append((status, headers or {}, {"error": error, "message": "m"}))

    def test_plan_required(self):
        self.fail("POST /v1/media", 402, "plan_required")
        with self.assertRaisesRegex(client.SupaBirdError, "paid app with a free trial"):
            self.run_node([picture()])

    def test_social_set_required_can_be_retried(self):
        self.fail("POST /v1/drafts", 409, "social_set_required")
        with self.assertRaisesRegex(client.SupaBirdError, "several social sets"):
            self.run_node([picture()])
        self.assertEqual(self.run_node([picture()])[1], "draft2")

    def test_server_error_on_save_blocks_a_blind_rerun(self):
        self.fail("POST /v1/drafts", 500, "server_error")
        with self.assertRaisesRegex(client.SupaBirdError, "not known"):
            self.run_node([picture()])
        with self.assertRaisesRegex(client.SupaBirdError, "may exist already"):
            self.run_node([picture()])
        self.assertEqual(self.mock.count("POST", "/v1/drafts"), 1)
        self.run_node([picture()], on_duplicate=nodes.AGAIN)

    def test_429_waits_and_202_polls(self):
        waits = []
        self.fail("POST /v1/drafts", 429, "rate_limited", {"Retry-After": "7"})
        self.mock.fail["POST /v1/drafts"].append((202, {}, {"job_id": "j1"}))
        self.mock.fail["GET /v1/jobs/j1"] = [(200, {}, {"status": "completed", "http_status": 201,
                                                        "result": {"id": "slow1"}})]
        api = client.SupaBirdClient(KEY, sleep=waits.append)
        self.assertEqual(api.create_draft({"text": "a"}), {"id": "slow1"})
        self.assertEqual(waits[0], 7)

    def test_redirects_are_not_followed(self):
        self.mock.fail["GET /v1/social-sets"] = [(302, {"Location": self.mock.url + "/elsewhere"}, {})]
        with self.assertRaises(client.SupaBirdError):
            client.SupaBirdClient(KEY).social_sets()
        self.assertEqual(self.mock.count("GET", "/elsewhere"), 0)

    def test_unsafe_upload_link(self):
        self.mock.fail["POST /v1/media"] = [(201, {}, {"id": "u", "upload_url": "http://example.com/u"})]
        with self.assertRaisesRegex(client.SupaBirdError, "unsafe"):
            self.run_node([picture()])

    def test_social_sets_node(self):
        text = nodes.SupaBirdSocialSets().run()["result"][0]
        self.assertEqual(text, "Mock set (default) | id: set1 | X @mock")


class Video(Base):
    def test_video_upload_is_clean_and_sent_once(self):
        source = os.path.join(self.tmp, "source.mp4")
        components = Types.VideoComponents(images=picture(0.3, 12), frame_rate=Fraction(12))
        InputImpl.VideoFromComponents(components).save_to(source, metadata={"prompt": "SECRET-PROMPT"})
        self.assertIn(b"SECRET-PROMPT", Path(source).read_bytes())
        for video in (InputImpl.VideoFromFile(source), InputImpl.VideoFromComponents(components)):
            self.run_node(video=[video], caption=type(video).__name__)
            message, _ = self.run_node(video=[video], caption=type(video).__name__)
            self.assertTrue(message.startswith("Skipped"), message)
        for sent in self.mock.bodies("PUT", "/storage/v"):
            self.assertNotIn(b"SECRET-PROMPT", sent)
            with av.open(io.BytesIO(sent)) as clip:
                self.assertEqual(clip.streams.video[0].codec.canonical_name, "h264")
        self.assertIn(b'name="video_r2_key"\r\n\r\nr2/v.mp4', self.mock.bodies("POST", "/upload/abc")[0])


class BigImage(unittest.TestCase):
    def test_png_over_limit_becomes_jpeg(self):
        import numpy as np

        noise = np.random.default_rng(1).integers(0, 255, (2400, 2400, 3), dtype=np.uint8)
        name, content_type, data = media.encode_image(noise, 1)
        self.assertEqual((name, content_type), ("comfyui-1.jpg", "image/jpeg"))
        self.assertLess(len(data), media.MAX_IMAGE_BYTES)
        self.assertEqual(Image.open(io.BytesIO(data)).size, (2400, 2400))


if __name__ == "__main__":
    unittest.main()
