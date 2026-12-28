"""KomaBeat optional CPU adapter for the separately installed RIFE v4.6 NCNN model.

Flow inference runs on a reduced proxy. Warp the native frames at their original
size to keep fine details. Weights are not included or downloaded by this tool.
"""

import hashlib
from functools import lru_cache
from pathlib import Path

import cv2
import ncnn
import numpy as np
from common import require


@lru_cache(maxsize=3)
def grid(h, w):
    return np.arange(w, dtype=np.float32)[None], np.arange(h, dtype=np.float32)[:, None]


cv2.setNumThreads(1)
live = []


class Warp(ncnn.Layer):
    def __init__(self):
        super().__init__()
        self.support_inplace = False
        self.one_blob_only = False
        self.support_packing = False
        live.append(self)

    def forward(self, bottom, top, opt):
        src = bottom[0].numpy()
        flow = bottom[1].numpy()
        h, w = src.shape[-2:]
        x, y = grid(h, w)
        mX = x + flow[0]
        mY = y + flow[1]
        out = cv2.remap(
            src.transpose(1, 2, 0),
            mX,
            mY,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        packed = np.ascontiguousarray(out.transpose(2, 0, 1))
        top[0].clone_from(ncnn.Mat(packed), opt.blob_allocator)
        return 0


def init(model):
    for suffix, digest in [
        ("param", "724569596bcd1e7b9fa50455c604777ebed99746d2ef40aa86e31b5725f1053c"),
        ("bin", "f334ed2260149ce0188a6dcf049844e8b0cdd912e01cbcfb63553157d2508958"),
    ]:
        p = Path(model) / ("flownet." + suffix)
        require(
            p.is_file()
            and p.stat().st_size <= 11000000
            and hashlib.sha256(p.read_bytes()).hexdigest() == digest,
            "RIFE v4.6 モデルの照合に失敗しました。",
        )

    net = ncnn.Net()
    net.opt.num_threads = 2
    net.opt.use_vulkan_compute = False
    net.opt.use_fp16_storage = False
    net.opt.use_fp16_packed = False
    net.opt.use_fp16_arithmetic = False
    net.register_custom_layer("rife.Warp", Warp, lambda layer: live.remove(layer))
    require(net.load_param(str(model / "flownet.param")) == 0, "flownet.param を読めません。")
    require(net.load_model(str(model / "flownet.bin")) == 0, "flownet.bin を読めません。")
    return net


def infer(net, a, b, t, out=False):
    A = ncnn.Mat(a).clone()
    B = ncnn.Mat(b).clone()
    phase = np.full((1, *a.shape[-2:]), t, dtype=np.float32)
    T = ncnn.Mat(phase).clone()
    with net.create_extractor() as ex:
        for name, inp in zip(["in0", "in1", "in2"], [A, B, T]):
            require(ex.input(name, inp) == 0, "RIFE への入力に失敗しました。")
        ret = []
        for code in ["out0"] if out else ["327", "332"]:
            status, q = ex.extract(code)
            require(status == 0 and not q.empty(), "RIFE の推論に失敗しました。")
            ret.append(q.numpy().copy())
        return ret


class Flow:
    def __init__(self, model, height=576):
        self.net = init(Path(model))
        self.height = height

    def close(self):
        self.net.clear()

    def proxy(self, frame):
        h, w = frame.shape[:2]
        hh = min(h, self.height)
        ww = round(w * hh / h)
        # Replicate a border around the frame. All tensor dimensions divide by 32.
        small = cv2.resize(frame, (ww, hh), interpolation=cv2.INTER_AREA)
        pw = 16 + (32 - ww % 32) % 32
        ph = 16 + (32 - hh % 32) % 32
        self.shape = (hh, ww)
        low = cv2.copyMakeBorder(small, 16, ph, 16, pw, cv2.BORDER_REPLICATE)
        return np.ascontiguousarray(low.transpose(2, 0, 1), np.float32) / 255

    def render(self, frame_a, frame_b, proxy_a, proxy_b, t):
        fl, m = infer(self.net, proxy_a, proxy_b, t)
        h, w = frame_a.shape[:2]
        hh, ww = self.shape
        x, y = grid(h, w)

        def field(v, factor=1.0):
            a = v[16 : 16 + hh, 16 : 16 + ww]
            return cv2.resize(a * factor, (w, h), interpolation=cv2.INTER_LINEAR)

        def warp(im, k):
            return cv2.remap(
                im,
                x + field(fl[k], w / ww),
                y + field(fl[k + 1], h / hh),
                interpolation=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REPLICATE,
            )

        a = warp(frame_a, 0)
        b = warp(frame_b, 2)
        mix = field(m[0])
        return cv2.blendLinear(a, b, mix, 1.0 - mix)
