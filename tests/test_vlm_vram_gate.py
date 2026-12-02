# -*- coding: utf-8 -*-
"""显存闸门的定点回归。

背景（2026-12-02）：SD/AnimateDiff 出图吃到 7.5 GB 时，本链在另一个会话里被拉起
视觉模型，两边互挤到每步 92 秒。加了 check_vram() 之后：

- 显存充足 → 放行
- 只剩 85%~100% 的需要量 → 放行但警告（可能只是慢）
- 低于 85% → 拒绝，并把占用者写进报错
- IMG3D_VLM_FORCE=1 → 强制放行
- 没有 nvidia-smi → 放行（不因探测失败挡路）

这些用例只打桩 gpu_memory，不碰 GPU、不拉模型。
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img3d import vlm as V  # noqa: E402


class _Cfg:
    model = __file__          # 用文件当"模型"，need_mb 只取大小
    mmproj = __file__
    host = "127.0.0.1"
    port = 8123

    @property
    def server_url(self) -> str:
        return "http://127.0.0.1:8123"


def _server():
    logs = []
    srv = V.Server(_Cfg(), log=logs.append)
    return srv, logs


class VramGateTest(unittest.TestCase):

    def test_need_mb_has_floor(self):
        srv, _ = _server()
        self.assertGreaterEqual(srv.need_mb(), 1024)

    def test_need_mb_env_override(self):
        srv, _ = _server()
        with mock.patch.dict(os.environ, {"IMG3D_VLM_MIN_FREE_MB": "2048"}):
            self.assertEqual(srv.need_mb(), 2048)

    def test_enough_vram_passes(self):
        srv, logs = _server()
        with mock.patch.object(V, "gpu_memory", return_value=(1000, 8151, [])):
            self.assertTrue(srv.check_vram())
        self.assertTrue(any("通过" in s for s in logs))

    def test_tight_vram_warns_but_passes(self):
        srv, logs = _server()
        need = srv.need_mb()
        used = 8151 - int(need * 0.9)          # 剩余 90% 需要量 → 紧张档
        with mock.patch.object(V, "gpu_memory", return_value=(used, 8151, [(123, "x.exe", 500)])):
            self.assertTrue(srv.check_vram())
        self.assertTrue(any("偏紧" in s for s in logs))

    def test_not_enough_vram_raises_and_names_occupant(self):
        srv, _ = _server()
        need = srv.need_mb()
        used = 8151 - int(need * 0.5)
        with mock.patch.object(V, "gpu_memory",
                               return_value=(used, 8151, [(4321, "sd-webui", 7000)])):
            with self.assertRaises(RuntimeError) as cm:
                srv.check_vram()
        self.assertIn("sd-webui", str(cm.exception))
        self.assertIn("IMG2CAD_VLM_FORCE", str(cm.exception))   # 统一的对外名字

    def test_force_env_bypasses_gate(self):
        srv, logs = _server()
        need = srv.need_mb()
        used = 8151 - int(need * 0.5)
        with mock.patch.object(V, "gpu_memory", return_value=(used, 8151, [])), \
             mock.patch.dict(os.environ, {"IMG3D_VLM_FORCE": "1"}):
            self.assertTrue(srv.check_vram())
        self.assertTrue(any("强制模式" in s for s in logs))

    def test_no_nvidia_smi_passes(self):
        srv, logs = _server()
        with mock.patch.object(V, "gpu_memory", return_value=None):
            self.assertTrue(srv.check_vram())
        self.assertTrue(any("跳过" in s for s in logs))

    def test_vram_error_is_still_runtime_error(self):
        """老代码写的是 except RuntimeError，加闸门后不许把它们打断。"""
        self.assertTrue(issubclass(V.VramError, RuntimeError))

    def test_unified_env_names(self):
        """与 2D 版共用 IMG2CAD_* 这组名字；旧的 IMG3D_* 继续认。"""
        srv, _ = _server()
        used = 8151 - int(srv.need_mb() * 0.5)
        for name in ("IMG2CAD_VLM_FORCE", "IMG3D_VLM_FORCE"):
            with mock.patch.object(V, "gpu_memory", return_value=(used, 8151, [])), \
                 mock.patch.dict(os.environ, {name: "1"}, clear=False):
                self.assertTrue(srv.check_vram(), name)
        for name in ("IMG2CAD_VLM_MIN_FREE_MB", "IMG3D_VLM_MIN_FREE_MB"):
            with mock.patch.dict(os.environ, {name: "3000"}, clear=False):
                self.assertEqual(srv.need_mb(), 3000, name)


if __name__ == "__main__":
    unittest.main()
