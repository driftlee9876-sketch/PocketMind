import json
from pathlib import Path
import unittest

from desktop_media import image_devices
from wired import QWEN4_FILENAME, model_command


class QwenGroupTests(unittest.TestCase):
    def test_pipeline_uses_exact_paired_devices(self):
        peers = ["127.0.0.1:5001", "127.0.0.1:5002"]
        listing = "Vulkan0\tPC\nRPC0\t127.0.0.1:5002\nRPC1\t127.0.0.1:5001\n"
        self.assertEqual(image_devices(listing, peers), "diffusion=Vulkan0,te=RPC1,vae=RPC0")
        self.assertEqual(image_devices(listing, peers[:1]), "diffusion=Vulkan0,te=RPC1,vae=Vulkan0")
        with self.assertRaises(ValueError):
            image_devices(listing, ["127.0.0.1:6001"])

    def test_qwen_chat_allows_memory_fit(self):
        args = model_command("server", QWEN4_FILENAME, 8000, "key", ["Vulkan0", "RPC0", "RPC1"],
                             ["127.0.0.1:5001", "127.0.0.1:5002"])
        self.assertEqual(args[args.index("--fit") + 1], "on")
        self.assertEqual(args[args.index("--device") + 1], "Vulkan0,RPC0,RPC1")
        self.assertNotIn("--tensor-split", args)

    def test_omni_downloads_all_local_components(self):
        data = json.loads((Path(__file__).parent / "media/qwen-image.json").read_text(encoding="utf-8"))
        self.assertEqual({f["path"] for f in data["files"]}, {"diffusion.safetensors", "encoder.gguf", "vae.safetensors"})
        for f in data["files"]:
            self.assertRegex(f["url"], r"^https://huggingface\.co/.+/resolve/[a-f0-9]{40}/")
            self.assertRegex(f["sha256"], "^[a-f0-9]{64}$")
