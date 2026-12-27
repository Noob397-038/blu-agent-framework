"""Blu Engine on the graphics card (blu/engine/gpu.py): the card is found, too old a card or none means the processor,
and the runners are told which. A stand-in nvidia-smi and /proc entry stand for NVIDIA's driver."""

import os
import stat
import subprocess
import sys
import unittest
from unittest import mock

from blu.engine import catalogue, gpu, runners
from blu.engine.catalogue import Model
from tests.support import Sandboxed

RTX_4060 = "NVIDIA GeForce RTX 4060, 8188, 7795, 595.99.02, 8.9"
GTX_1050 = "NVIDIA GeForce GTX 1050 Ti, 4096, 3900, 580.173.02, 6.1"


class CardTests(Sandboxed):
    def setUp(self):
        super().setUp()
        self.proc = self.tmp / "nvidia-version"
        self.smi = self.tmp / "nvidia-smi"
        self._saved = {k: os.environ.get(k) for k in ("BLU_GPU", "BLU_NVIDIA_SMI", "BLU_NVIDIA_PROC")}
        os.environ["BLU_NVIDIA_SMI"] = str(self.smi)
        os.environ["BLU_NVIDIA_PROC"] = str(self.proc)
        os.environ.pop("BLU_GPU", None)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        super().tearDown()

    def driver(self, *lines: str, code: int = 0) -> None:
        self.proc.write_text("NVRM version: NVIDIA UNIX Open Kernel Module for x86_64  595.99.02\n")
        self.smi.write_text("#!/bin/sh\n" + "".join(f"echo '{line}'\n" for line in lines) + f"exit {code}\n")
        self.smi.chmod(self.smi.stat().st_mode | stat.S_IXUSR)

    def test_blu2s_rtx_4060_is_found(self):
        self.driver(RTX_4060)
        self.assertEqual(gpu.card(), {"name": "NVIDIA GeForce RTX 4060", "memory_mib": 8188, "free_mib": 7795,
                                      "driver": "595.99.02", "compute": "8.9"})
        self.assertEqual(gpu.device(gpu.card())["kind"], "gpu")

    def test_no_driver_no_card_and_a_card_too_old_for_cuda_13_mean_the_processor(self):
        self.assertIsNone(gpu.card())                           # NVIDIA's driver is not loaded at all
        self.driver(GTX_1050)
        self.assertIsNone(gpu.card())                           # Pascal: CUDA 13 serves Turing and newer only
        self.driver(code=9)
        self.assertIsNone(gpu.card())                           # nvidia-smi failed
        self.driver("not, a, card")
        self.assertIsNone(gpu.card())
        self.assertEqual(gpu.device(None), {"kind": "cpu", "name": "", "memory_mib": 0, "driver": ""})

    def test_the_newer_of_two_cards_is_used_when_the_first_is_too_old(self):
        self.driver(GTX_1050, RTX_4060)
        self.assertEqual(gpu.card()["name"], "NVIDIA GeForce RTX 4060")

    def test_blu_gpu_off_keeps_everything_on_the_processor(self):
        self.driver(RTX_4060)
        os.environ["BLU_GPU"] = "off"
        self.assertIsNone(gpu.card())

    def test_the_runners_are_told_card_or_processor(self):
        self.assertEqual(gpu.llama_args({"name": "x"}), [])         # llama-server fits the model to the card itself
        self.assertEqual(gpu.llama_args(None), ["-ngl", "0", "--device", "none"])
        self.assertEqual(gpu.whisper_args({"name": "x"}), [])
        self.assertEqual(gpu.whisper_args(None), ["-ng"])

    def test_whisper_cli_is_run_with_the_processor_flag_when_there_is_no_card(self):
        model = Model("whisper-turbo", "whisper", "whisper", {"model": "x.bin"})
        runner = runners.WhisperRunner(model)
        self.assertIsNone(runner.card)
        seen = []

        def run(command, **_):
            seen.append(command)
            raise runners.RunnerError("stop here")
        with mock.patch("subprocess.run", run), self.assertRaises(runners.RunnerError):
            runner.transcribe(str(self.tmp / "a.wav"), "bn")
        self.assertEqual(seen[0][-1], "-ng")


class BinaryTests(Sandboxed):
    def test_the_gpu_builds_folders_are_used_and_the_old_layout_still_works(self):
        base = self.tmp / "bin"
        (base / "llama").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"BLU_BIN": str(base)}):
            self.assertEqual(catalogue.binary("llama-server"), str(base / "llama-server"))
            (base / "llama" / "llama-server").write_text("")
            self.assertEqual(catalogue.binary("llama-server"), str(base / "llama" / "llama-server"))
            self.assertEqual(catalogue.binary("whisper-cli"), str(base / "whisper-cli"))


if __name__ == "__main__":
    unittest.main()
