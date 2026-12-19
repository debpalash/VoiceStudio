"""Caramel-2 by Cloudy. Apache-2.0, see LICENSE and NOTICE.
Adapted from naklecha/caramel-2 at f44268ee688ffb1d857c65905e0e35a5e5dd30f8.
VoiceStudio shares tokenization, candidate scoring and in-memory mastering
with the PyTorch engine and leaves process-wide MLX limits to the host.
"""

import json
import math
from pathlib import Path
from typing import Iterator, Dict, List, Optional, Tuple

import mlx.core as mx
import mlx.nn as nn
import numpy as np

from . import (
    AUDIO_START_ID,
    SAMPLE_RATE,
    SCHEDULES,
    STYLES,
    VOICES,
    CaramelTokenizer,
    _cancellable_candidates,
    _guidance_schedule,
    _master_audio,
    _patch_completed,
    _score_candidates,
)


def _rotate_half(x: mx.array) -> mx.array:
    half = x.shape[-1] // 2
    return mx.concatenate([-x[..., half:], x[..., :half]], axis=-1)


def _apply_rope(q: mx.array, k: mx.array, cos: mx.array, sin: mx.array) -> Tuple[mx.array, mx.array]:
    dtype = q.dtype
    qf, kf = q.astype(mx.float32), k.astype(mx.float32)
    return ((qf * cos) + (_rotate_half(qf) * sin)).astype(dtype), (
        (kf * cos) + (_rotate_half(kf) * sin)
    ).astype(dtype)


class RotaryTable:
    def __init__(
        self,
        head_dim: int,
        theta: float,
        max_pos: int,
        orig_max_pos: int,
        short_factor: List[float],
        long_factor: List[float],
        cache_len: int,
    ):
        scale = max_pos / orig_max_pos
        factor = math.sqrt(1.0 + math.log(scale) / math.log(orig_max_pos))
        inv_freq = 1.0 / (theta ** (np.arange(0, head_dim, 2, dtype=np.float32) / head_dim))
        ext = np.array(long_factor if max_pos > orig_max_pos else short_factor, dtype=np.float32)
        freqs = np.outer(np.arange(cache_len, dtype=np.float32), 1.0 / ext) * inv_freq
        angles = np.concatenate([freqs, freqs], axis=-1)
        self.cos = mx.array(np.cos(angles) * factor, dtype=mx.float32)
        self.sin = mx.array(np.sin(angles) * factor, dtype=mx.float32)

    def slice(self, length: int, offset: int = 0) -> Tuple[mx.array, mx.array]:
        return self.cos[offset : offset + length], self.sin[offset : offset + length]

    def at(self, pos: mx.array) -> Tuple[mx.array, mx.array]:
        return self.cos[pos][None, None, None, :], self.sin[pos][None, None, None, :]


class Attention(nn.Module):
    def __init__(self, hidden: int, heads: int, kv_heads: int, head_dim: int):
        super().__init__()
        self.heads = heads
        self.kv_heads = kv_heads
        self.head_dim = head_dim
        self.q_dim = heads * head_dim
        self.kv_dim = kv_heads * head_dim
        self.scale = head_dim**-0.5
        self.qkv_proj = nn.Linear(hidden, self.q_dim + 2 * self.kv_dim, bias=False)
        self.o_proj = nn.Linear(self.q_dim, hidden, bias=False)

    def __call__(
        self,
        x: mx.array,
        rope: Optional[Tuple[mx.array, mx.array]],
        causal: bool,
        past_kv: Optional[Tuple[mx.array, mx.array]] = None,
    ):
        B, L, _ = x.shape
        q, k, v = mx.split(self.qkv_proj(x), [self.q_dim, self.q_dim + self.kv_dim], axis=-1)
        q = q.reshape(B, L, self.heads, self.head_dim).transpose(0, 2, 1, 3)
        k = k.reshape(B, L, self.kv_heads, self.head_dim).transpose(0, 2, 1, 3)
        v = v.reshape(B, L, self.kv_heads, self.head_dim).transpose(0, 2, 1, 3)
        if rope is not None:
            q, k = _apply_rope(q, k, *rope)
        if past_kv is not None:
            k = mx.concatenate([past_kv[0], k], axis=2)
            v = mx.concatenate([past_kv[1], v], axis=2)
        mask = "causal" if (causal and (L > 1 or past_kv is not None)) else None
        out = mx.fast.scaled_dot_product_attention(q, k, v, scale=self.scale, mask=mask)
        return self.o_proj(out.transpose(0, 2, 1, 3).reshape(B, L, self.q_dim)), (k, v)

    def step(
        self,
        x: mx.array,
        rope: Optional[Tuple[mx.array, mx.array]],
        kc: mx.array,
        vc: mx.array,
        pos: mx.array,
        mask: mx.array,
    ):
        B = x.shape[0]
        q, k, v = mx.split(self.qkv_proj(x), [self.q_dim, self.q_dim + self.kv_dim], axis=-1)
        q = q.reshape(B, 1, self.heads, self.head_dim).transpose(0, 2, 1, 3)
        k = k.reshape(B, 1, self.kv_heads, self.head_dim).transpose(0, 2, 1, 3)
        v = v.reshape(B, 1, self.kv_heads, self.head_dim).transpose(0, 2, 1, 3)
        if rope is not None:
            q, k = _apply_rope(q, k, *rope)
        idx = mx.arange(kc.shape[2], dtype=mx.int32)[None, None, :, None]
        w = idx == pos
        kc = mx.where(w, k, kc)
        vc = mx.where(w, v, vc)
        out = mx.fast.scaled_dot_product_attention(q, kc, vc, scale=self.scale, mask=mask)
        return self.o_proj(out.transpose(0, 2, 1, 3).reshape(B, 1, self.q_dim)), kc, vc


class SwiGLU(nn.Module):
    def __init__(self, hidden: int, intermediate: int):
        super().__init__()
        self.intermediate = intermediate
        self.gate_up_proj = nn.Linear(hidden, 2 * intermediate, bias=False)
        self.down_proj = nn.Linear(intermediate, hidden, bias=False)

    def __call__(self, x: mx.array) -> mx.array:
        g, u = mx.split(self.gate_up_proj(x), [self.intermediate], axis=-1)
        return self.down_proj(nn.silu(g) * u)


class TransformerBlock(nn.Module):
    def __init__(self, hidden: int, intermediate: int, heads: int, kv_heads: int, head_dim: int, eps: float):
        super().__init__()
        self.self_attn = Attention(hidden, heads, kv_heads, head_dim)
        self.mlp = SwiGLU(hidden, intermediate)
        self.input_layernorm = nn.RMSNorm(hidden, eps=eps)
        self.post_attention_layernorm = nn.RMSNorm(hidden, eps=eps)

    def __call__(self, x: mx.array, rope, causal: bool, past_kv: Optional[Tuple[mx.array, mx.array]] = None):
        h, kv = self.self_attn(self.input_layernorm(x), rope, causal, past_kv)
        x = x + h
        return x + self.mlp(self.post_attention_layernorm(x)), kv

    def step(self, x: mx.array, rope, kc: mx.array, vc: mx.array, pos: mx.array, mask: mx.array):
        h, kc, vc = self.self_attn.step(self.input_layernorm(x), rope, kc, vc, pos, mask)
        x = x + h
        return x + self.mlp(self.post_attention_layernorm(x)), kc, vc


class TransformerStack(nn.Module):
    def __init__(
        self,
        hidden: int,
        intermediate: int,
        layers: int,
        heads: int,
        kv_heads: int,
        head_dim: int,
        eps: float,
        vocab_size: int = 0,
        rope: Optional[RotaryTable] = None,
    ):
        super().__init__()
        if vocab_size > 0:
            self.embed_tokens = nn.Embedding(vocab_size, hidden)
        self.layers = [
            TransformerBlock(hidden, intermediate, heads, kv_heads, head_dim, eps) for _ in range(layers)
        ]
        self.norm = nn.RMSNorm(hidden, eps=eps)
        self._rope = rope

    def __call__(
        self,
        x: mx.array,
        causal: bool = True,
        past_kvs: Optional[Tuple[mx.array, mx.array]] = None,
        pos_offset: int = 0,
    ):
        rope = self._rope.slice(x.shape[1], pos_offset) if self._rope is not None else None
        kvs = []
        for i, layer in enumerate(self.layers):
            past = (past_kvs[0][i], past_kvs[1][i]) if past_kvs is not None else None
            x, kv = layer(x, rope, causal, past)
            kvs.append(kv)
        return self.norm(x), kvs

    def step(self, x: mx.array, kcs: List[mx.array], vcs: List[mx.array], pos: mx.array, mask: mx.array):
        rope = self._rope.at(pos) if self._rope is not None else None
        nks, nvs = [], []
        for i, layer in enumerate(self.layers):
            x, kc, vc = layer.step(x, rope, kcs[i], vcs[i], pos, mask)
            nks.append(kc)
            nvs.append(vc)
        return self.norm(x), nks, nvs


class BottleneckQuantizer(nn.Module):
    def __init__(self, dim: int, latent_dim: int, scale: int):
        super().__init__()
        self.scale = float(scale)
        self.in_proj = nn.Linear(dim, latent_dim, bias=True)
        self.out_proj = nn.Linear(latent_dim, dim, bias=True)

    def __call__(self, x: mx.array) -> mx.array:
        h = mx.tanh(self.in_proj(x))
        return self.out_proj(mx.round(h * self.scale) / self.scale)


class PatchEncoder(nn.Module):
    def __init__(self, cfg: dict, kv_heads: int, eps: float, rope: RotaryTable, feat_dim: int):
        super().__init__()
        h = cfg["hidden_size"]
        self.special_token = mx.zeros((1, 1, 1, h), dtype=mx.bfloat16)
        self.in_proj = nn.Linear(feat_dim, h, bias=True)
        self.encoder = TransformerStack(
            h,
            cfg["intermediate_size"],
            cfg["num_layers"],
            cfg["num_heads"],
            kv_heads,
            cfg["head_dim"],
            eps,
            rope=rope,
        )

    def __call__(self, x: mx.array) -> mx.array:
        B, T, P, _ = x.shape
        h = self.in_proj(x)
        cls = mx.broadcast_to(self.special_token.astype(h.dtype), (B, T, 1, h.shape[-1]))
        out, _ = self.encoder(
            mx.concatenate([cls, h], axis=2).reshape(B * T, P + 1, h.shape[-1]), causal=False
        )
        return out[:, 0, :].reshape(B, T, -1)


class TimeMLP(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.linear_1 = nn.Linear(dim, dim, bias=True)
        self.linear_2 = nn.Linear(dim, dim, bias=True)

    def __call__(self, x: mx.array) -> mx.array:
        return self.linear_2(nn.silu(self.linear_1(x)))


class FlowEstimator(nn.Module):
    def __init__(self, cfg: dict, kv_heads: int, eps: float, rope: RotaryTable, feat_dim: int):
        super().__init__()
        h = cfg["hidden_size"]
        self.hidden = h
        self.in_proj = nn.Linear(feat_dim, h, bias=True)
        self.cond_proj = nn.Linear(feat_dim, h, bias=True)
        self.out_proj = nn.Linear(h, feat_dim, bias=True)
        self.time_mlp = TimeMLP(h)
        self.delta_time_mlp = TimeMLP(h)
        self.decoder = TransformerStack(
            h,
            cfg["intermediate_size"],
            cfg["num_layers"],
            cfg["num_heads"],
            kv_heads,
            cfg["head_dim"],
            eps,
            rope=rope,
        )

    def _sin_emb(self, val: float) -> mx.array:
        half = self.hidden // 2
        freq = np.exp(np.arange(half, dtype=np.float32) * -(math.log(10000.0) / (half - 1)))
        ang = 1000.0 * float(val) * freq
        return mx.array(np.concatenate([np.sin(ang), np.cos(ang)])[None, :], dtype=mx.bfloat16)

    def time_table(self, t_span: np.ndarray) -> mx.array:
        dt0 = self.delta_time_mlp(self._sin_emb(0.0))
        table = mx.stack([self.time_mlp(self._sin_emb(float(t))) + dt0 for t in t_span[:-1]], axis=0)[
            :, :, None, :
        ]
        mx.eval(table)
        return table

    def velocity(self, x: mx.array, both_mu: mx.array, t_emb: mx.array, both_cond: mx.array) -> mx.array:
        xp = self.in_proj(x)
        seq = mx.concatenate(
            [
                both_mu,
                mx.broadcast_to(t_emb, (both_mu.shape[0], 1, self.hidden)),
                both_cond,
                mx.concatenate([xp, xp], axis=0),
            ],
            axis=1,
        )
        hidden, _ = self.decoder(seq, causal=False)
        return self.out_proj(hidden[:, both_cond.shape[1] + both_mu.shape[1] + 1 :, :])


class CaramelAcousticModel(nn.Module):
    def __init__(self, cfg: dict):
        super().__init__()
        b = cfg["backbone"]
        lm_rope = RotaryTable(
            b["head_dim"],
            b["rope_theta"],
            b["max_pos"],
            b["rope_orig_max_pos"],
            b["rope_short_factor"],
            b["rope_long_factor"],
            cfg["max_length"],
        )
        local_rope = RotaryTable(
            cfg["flow"]["head_dim"],
            b["rope_theta"],
            b["max_pos"],
            b["rope_orig_max_pos"],
            b["rope_short_factor"],
            b["rope_long_factor"],
            64,
        )
        self.base_lm = TransformerStack(
            b["hidden_size"],
            b["intermediate_size"],
            b["num_layers"],
            b["num_heads"],
            b["num_kv_heads"],
            b["head_dim"],
            b["rms_eps"],
            vocab_size=b["vocab_size"],
            rope=lm_rope,
        )
        self.residual_lm = TransformerStack(
            b["hidden_size"],
            b["intermediate_size"],
            b["residual_layers"],
            b["num_heads"],
            b["num_kv_heads"],
            b["head_dim"],
            b["rms_eps"],
            rope=None if b["residual_no_rope"] else lm_rope,
        )
        self.feat_encoder = PatchEncoder(
            cfg["encoder"], b["num_kv_heads"], b["rms_eps"], local_rope, cfg["feat_dim"]
        )
        self.estimator = FlowEstimator(
            cfg["flow"], b["num_kv_heads"], b["rms_eps"], local_rope, cfg["feat_dim"]
        )
        self.fsq_layer = BottleneckQuantizer(b["hidden_size"], cfg["fsq_dim"], cfg["fsq_scale"])
        self.enc_to_lm_proj = nn.Linear(cfg["encoder"]["hidden_size"], b["hidden_size"], bias=True)
        self.lm_to_dit_proj = nn.Linear(b["hidden_size"], cfg["flow"]["hidden_size"], bias=True)
        self.res_to_dit_proj = nn.Linear(b["hidden_size"], cfg["flow"]["hidden_size"], bias=True)
        self.fusion_concat_proj = nn.Linear(b["hidden_size"] * 2, b["hidden_size"], bias=True)
        self.stop_proj = nn.Linear(b["hidden_size"], b["hidden_size"], bias=True)
        self.stop_head = nn.Linear(b["hidden_size"], 2, bias=False)

    def load_checkpoint(self, path: Path) -> None:
        raw = mx.load(str(path))
        renamed = {
            (k[len("feat_decoder.") :] if k.startswith("feat_decoder.estimator.") else k): v.astype(
                mx.bfloat16
            )
            for k, v in raw.items()
        }
        # Fuse projection weights for Apple Silicon inference
        fused = {}
        consumed = set()
        for k in list(renamed.keys()):
            if k in consumed:
                continue
            if k.endswith(".self_attn.q_proj.weight"):
                pre = k[: -len("q_proj.weight")]
                qk, kk, vk = pre + "q_proj.weight", pre + "k_proj.weight", pre + "v_proj.weight"
                fused[pre + "qkv_proj.weight"] = mx.concatenate(
                    [renamed[qk], renamed[kk], renamed[vk]], axis=0
                )
                consumed.update((qk, kk, vk))
            elif k.endswith(".mlp.gate_proj.weight"):
                pre = k[: -len("gate_proj.weight")]
                gk, uk = pre + "gate_proj.weight", pre + "up_proj.weight"
                fused[pre + "gate_up_proj.weight"] = mx.concatenate([renamed[gk], renamed[uk]], axis=0)
                consumed.update((gk, uk))
            elif not k.endswith(
                (".self_attn.k_proj.weight", ".self_attn.v_proj.weight", ".mlp.up_proj.weight")
            ):
                fused[k] = renamed[k]
        self.load_weights(list(fused.items()), strict=True)
        mx.eval(self.parameters())


# ---------------------------------------------------------------------------
# Caramel-2 Audio Vocoder
# ---------------------------------------------------------------------------


def _snake(x: mx.array, a: mx.array) -> mx.array:
    s = mx.sin(a * x)
    return x + (1.0 / (a + 1e-9)) * (s * s)


def _cconv(x: mx.array, w: mx.array, b: mx.array, pad: int, dil: int = 1, groups: int = 1) -> mx.array:
    if pad > 0:
        x = mx.pad(x, [(0, 0), (pad, 0), (0, 0)])
    return mx.conv1d(x, w, stride=1, padding=0, dilation=dil, groups=groups) + b


class CaramelVocoder:
    def __init__(self, path: Path, rates: List[int]):
        sd = {k: v.astype(mx.float32) for k, v in mx.load(str(path)).items()}
        self.rates = rates
        self.in0_w, self.in0_b, self.in0_g = sd["in0.w"], sd["in0.b"], int(sd["in0.w"].shape[0])
        self.in1_w, self.in1_b = sd["in1.w"], sd["in1.b"]
        self.blocks = []
        for bi, stride in enumerate(rates):
            bp = f"b{bi}"
            pad = math.ceil(stride / 2)
            rus = []
            for ri, dil in enumerate((1, 3, 9)):
                rp = f"{bp}.r{ri}"
                rus.append(
                    (
                        sd[f"{rp}.a0"],
                        sd[f"{rp}.w1"],
                        sd[f"{rp}.b1"],
                        int(sd[f"{rp}.w1"].shape[0]),
                        dil,
                        6 * dil,
                        sd[f"{rp}.a2"],
                        sd[f"{rp}.w3"],
                        sd[f"{rp}.b3"],
                    )
                )
            self.blocks.append(
                (
                    sd[f"{bp}.sr_scale"],
                    sd[f"{bp}.sr_bias"],
                    sd[f"{bp}.up_a"],
                    sd[f"{bp}.up_w"],
                    sd[f"{bp}.up_b"],
                    stride,
                    pad * 2 - (stride % 2),
                    rus,
                )
            )
        self.out_a, self.out_w, self.out_b = sd["out.a"], sd["out.w"], sd["out.b"]
        mx.eval(*sd.values())

    def decode(self, latents: mx.array, state: Optional[dict] = None) -> np.ndarray:
        """Decode a full utterance or carry convolution history between live chunks."""

        def causal(key, x, w, b, pad, groups=1, dil=1):
            if state is not None:
                # The next chunk needs exactly the inputs covered by left padding.
                if key in state:
                    x = mx.concatenate([state[key], x], axis=1)
                else:
                    x = mx.pad(x, [(0, 0), (pad, 0), (0, 0)])
                state[key] = x[:, -pad:, :]
                pad = 0
            return _cconv(x, w, b, pad=pad, dil=dil, groups=groups)

        x = causal("in", latents.astype(mx.float32), self.in0_w, self.in0_b, 6, self.in0_g)
        x = _cconv(x, self.in1_w, self.in1_b, pad=0)
        for i, (sr_s, sr_b, up_a, up_w, up_b, stride, trim, rus) in enumerate(self.blocks):
            x = _snake(x * sr_s + sr_b, up_a)
            x = mx.conv_transpose1d(x, up_w, stride=stride, padding=0)
            if state is not None and trim:
                # A transposed convolution overlaps the next block by one stride.
                # Accumulate that tail before bias or the nonlinear residual layers.
                tail = x[:, -trim:, :]
                x = x[:, :-trim, :]
                if i in state:
                    x = mx.concatenate([x[:, :trim, :] + state[i], x[:, trim:, :]], axis=1)
                state[i] = tail
            elif trim:
                x = x[:, :-trim, :]
            x = x + up_b
            for j, (a0, w1, b1, g1, dil, pad, a2, w3, b3) in enumerate(rus):
                y = causal((i, j), _snake(x, a0), w1, b1, pad, g1, dil)
                x = x + _cconv(_snake(y, a2), w3, b3, pad=0)
            if state is None:
                mx.eval(x)
        x = mx.tanh(causal("out", _snake(x, self.out_a), self.out_w, self.out_b, 6))
        mx.eval(x, state or {})
        return np.array(x[0, :, 0], dtype=np.float32)


class CaramelEngine:
    def __init__(self, weights_dir: Path):
        self.cfg = json.loads((weights_dir / "config.json").read_text())
        self.patch_size = int(self.cfg["patch_size"])
        self.feat_dim = int(self.cfg["feat_dim"])
        self.max_length = int(self.cfg["max_length"])

        self.tokenizer = CaramelTokenizer(weights_dir / "tokenizer.json")
        raw_voices = mx.load(str(weights_dir / "voices.safetensors"))
        self.voices: Dict[str, Dict[str, object]] = {
            v: {
                "bk": raw_voices[f"{v}.bk"].astype(mx.bfloat16),
                "bv": raw_voices[f"{v}.bv"].astype(mx.bfloat16),
                "rk": raw_voices[f"{v}.rk"].astype(mx.bfloat16),
                "rv": raw_voices[f"{v}.rv"].astype(mx.bfloat16),
                "vec": np.array(raw_voices[f"{v}.vec"], dtype=np.float32),
            }
            for v in VOICES
            if f"{v}.bk" in raw_voices
        }
        self.model = CaramelAcousticModel(self.cfg)
        self.model.load_checkpoint(weights_dir / "model.safetensors")
        self.vocoder = CaramelVocoder(weights_dir / "vocoder.safetensors", self.cfg["vocoder_rates"])

        self._flow_steps: Dict[int, object] = {}
        self._ar_steps: Dict[Tuple[int, int], object] = {}
        self._sched_cache: Dict[Tuple[int, str], Tuple[mx.array, mx.array, mx.array, int]] = {}

    def _get_schedule(self, n_steps: int, schedule: str = "cosine125_180"):
        key = (n_steps, schedule)
        if key not in self._sched_cache:
            t_span, w_np, zero = _guidance_schedule(n_steps, schedule)
            dts = mx.array(t_span[:-1] - t_span[1:], dtype=mx.float32)
            ws = mx.array(w_np, dtype=mx.float32)
            t_embs = self.model.estimator.time_table(t_span)
            mx.eval(dts, ws, t_embs)
            self._sched_cache[key] = (dts, ws, t_embs, zero)
        return self._sched_cache[key]

    def _get_flow_step(self, batch_size: int = 1):
        if batch_size not in self._flow_steps:
            est = self.model.estimator
            b = int(batch_size)

            def step(x, both_mu, t_emb, both_cond, w_s, dt_s):
                vel = est.velocity(x, both_mu, t_emb, both_cond)
                pos_v, neg_v = vel[:b], vel[b:]
                pf, nf = pos_v.astype(mx.float32).reshape(b, -1), neg_v.astype(mx.float32).reshape(b, -1)
                st = mx.sum(pf * nf, axis=1, keepdims=True) / (mx.sum(nf * nf, axis=1, keepdims=True) + 1e-8)
                base = neg_v * st.reshape(b, 1, 1).astype(pos_v.dtype)
                guided = base + (w_s * (pos_v - base).astype(mx.float32)).astype(pos_v.dtype)
                return x - dt_s.astype(x.dtype) * guided

            self._flow_steps[batch_size] = mx.compile(step)
        return self._flow_steps[batch_size]

    def _get_ar_step(self, cache_len: int, batch_size: int = 1):
        key = (cache_len, batch_size)
        if key not in self._ar_steps:
            m = self.model
            nb, nr = len(m.base_lm.layers), len(m.residual_lm.layers)

            def step(lm_h, pred_feat, pos, *caches):
                bk, bv = list(caches[:nb]), list(caches[nb : 2 * nb])
                rk, rv = list(caches[2 * nb : 2 * nb + nr]), list(caches[2 * nb + nr :])
                stop = mx.argmax(m.stop_head(nn.silu(m.stop_proj(lm_h))), axis=-1)
                emb = m.enc_to_lm_proj(m.feat_encoder(pred_feat[:, None, :, :]))
                idx = mx.arange(cache_len, dtype=mx.int32)
                mask = mx.where(
                    idx <= pos, mx.array(0.0, dtype=mx.bfloat16), mx.array(-1e9, dtype=mx.bfloat16)
                )[None, None, None, :]
                nlm, nbk, nbv = m.base_lm.step(emb, bk, bv, pos, mask)
                nlm_q = m.fsq_layer(nlm)
                rin = m.fusion_concat_proj(mx.concatenate([nlm_q, emb], axis=-1))
                nres, nrk, nrv = m.residual_lm.step(rin, rk, rv, pos, mask)
                return (stop, nlm_q[:, 0, :], nres[:, 0, :], *nbk, *nbv, *nrk, *nrv)

            self._ar_steps[key] = mx.compile(step)
        return self._ar_steps[key]

    def _prepare_prefix(self, text: str, voice: str, style: str, schedule: str):
        if voice not in self.voices:
            raise ValueError(f"Unknown voice {voice!r}. Choose from: {', '.join(VOICES)}")
        if style not in STYLES:
            raise ValueError(f"Unknown tone {style!r}. Choose from: {', '.join(STYLES)}")
        if schedule not in SCHEDULES:
            raise ValueError(f"Unknown schedule {schedule!r}. Choose from: {', '.join(SCHEDULES)}")

        prompt_text = f"({STYLES[style]}){text}" if STYLES[style] else text
        text_ids = self.tokenizer.encode(prompt_text) + [AUDIO_START_ID]
        v = self.voices[voice]
        ref_prefix_len = int(v["bk"].shape[3])

        prefix_len = ref_prefix_len + len(text_ids)
        cap = min(4096, 6 * (len(text_ids) - 1) + 10)
        cache_len = 512
        while cache_len < prefix_len + cap + 4:
            cache_len *= 2
        cache_len = min(cache_len, self.max_length)
        cap = min(cap, max(1, cache_len - prefix_len - 1))

        m = self.model
        tok_mx = mx.array(np.array(text_ids, dtype=np.int32)[None, :], dtype=mx.int32)
        text_emb = m.base_lm.embed_tokens(tok_mx)
        enc_out, base_kvs = m.base_lm(
            text_emb, causal=True, past_kvs=(v["bk"], v["bv"]), pos_offset=ref_prefix_len
        )
        lm_h = enc_out[:, -1, :]

        res_in = m.fusion_concat_proj(mx.concatenate([enc_out, mx.zeros_like(enc_out)], axis=-1))
        res_out, res_kvs = m.residual_lm(
            res_in, causal=True, past_kvs=(v["rk"], v["rv"]), pos_offset=ref_prefix_len
        )
        res_h = res_out[:, -1, :]

        pad = cache_len - prefix_len
        caches = (
            *[mx.pad(kv[0], [(0, 0), (0, 0), (0, pad), (0, 0)]) for kv in base_kvs],
            *[mx.pad(kv[1], [(0, 0), (0, 0), (0, pad), (0, 0)]) for kv in base_kvs],
            *[mx.pad(kv[0], [(0, 0), (0, 0), (0, pad), (0, 0)]) for kv in res_kvs],
            *[mx.pad(kv[1], [(0, 0), (0, 0), (0, pad), (0, 0)]) for kv in res_kvs],
        )
        prefix_cond = mx.zeros((1, self.patch_size, self.feat_dim), dtype=mx.bfloat16)
        return lm_h, res_h, prefix_cond, caches, prefix_len, cap, cache_len

    def _patches(
        self, text: str, voice: str, seed: int, steps: int, style: str, schedule: str
    ) -> Iterator[mx.array]:
        lm_h, res_h, prefix_cond, caches, prefix_len, cap, cache_len = self._prepare_prefix(
            text, voice, style, schedule
        )
        m = self.model
        dts, ws, t_embs, zero = self._get_schedule(steps, schedule)
        flow_step = self._get_flow_step(1)
        ar_step = self._get_ar_step(cache_len, 1)
        noise = mx.random.normal(
            (cap, 1, self.patch_size, self.feat_dim), dtype=mx.bfloat16, key=mx.random.key(int(seed))
        )
        mx.eval(lm_h, res_h, prefix_cond, noise, *caches)

        for i in range(cap):
            mu = mx.concatenate([m.lm_to_dit_proj(lm_h), m.res_to_dit_proj(res_h)], axis=-1).reshape(1, 2, -1)
            both_mu = mx.concatenate([mu, mx.zeros_like(mu)], axis=0)
            cp = m.estimator.cond_proj(prefix_cond)
            both_cond = mx.concatenate([cp, cp], axis=0)

            x = noise[i]
            for j in range(zero, steps):
                x = flow_step(x, both_mu, t_embs[j], both_cond, ws[j], dts[j])
            pred = x

            out = ar_step(lm_h, pred, mx.array(prefix_len + i, dtype=mx.int32), *caches)
            stop, lm_h, res_h, caches = out[0], out[1], out[2], out[3:]
            prefix_cond = pred
            mx.eval(stop, pred, lm_h, res_h, *caches)
            _patch_completed()
            yield pred
            if i > 2 and int(stop[0].item()) == 1:
                break

    def _patches_batch(
        self, text: str, voice: str, seed: int, steps: int, style: str, schedule: str, batch_size: int
    ) -> list:
        """Generate `batch_size` seeds in parallel using one shared prefix prefill."""
        b = max(1, min(4, int(batch_size)))
        lm_h, res_h, prefix_cond, caches, prefix_len, cap, cache_len = self._prepare_prefix(
            text, voice, style, schedule
        )
        m = self.model
        lm_h = mx.repeat(lm_h, b, axis=0)
        res_h = mx.repeat(res_h, b, axis=0)
        prefix_cond = mx.repeat(prefix_cond, b, axis=0)
        caches = tuple(mx.repeat(c, b, axis=0) for c in caches)

        noises = []
        for k in range(b):
            key = mx.random.key((int(seed) + k) % (1 << 64))
            noises.append(
                mx.random.normal((cap, 1, self.patch_size, self.feat_dim), dtype=mx.bfloat16, key=key)
            )
        noise = mx.concatenate(noises, axis=1)

        dts, ws, t_embs, zero = self._get_schedule(steps, schedule)
        flow_step = self._get_flow_step(b)
        ar_step = self._get_ar_step(cache_len, b)
        mx.eval(lm_h, res_h, prefix_cond, noise, *caches)

        seqs = [[] for _ in range(b)]
        done = [False] * b
        finish_lens = []
        runaway_cap = cap

        for i in range(cap):
            mu = mx.concatenate([m.lm_to_dit_proj(lm_h), m.res_to_dit_proj(res_h)], axis=-1).reshape(b, 2, -1)
            both_mu = mx.concatenate([mu, mx.zeros_like(mu)], axis=0)
            cp = m.estimator.cond_proj(prefix_cond)
            both_cond = mx.concatenate([cp, cp], axis=0)

            x = noise[i]
            for j in range(zero, steps):
                x = flow_step(x, both_mu, t_embs[j], both_cond, ws[j], dts[j])
            pred = x

            out = ar_step(lm_h, pred, mx.array(prefix_len + i, dtype=mx.int32), *caches)
            stop, lm_h, res_h, caches = out[0], out[1], out[2], out[3:]
            prefix_cond = pred
            mx.eval(stop, pred, lm_h, res_h, *caches)
            _patch_completed()

            stops = stop.tolist()
            for k in range(b):
                if not done[k]:
                    seqs[k].append(pred[k : k + 1])
                    if i > 2 and int(stops[k]) == 1:
                        done[k] = True
                        finish_lens.append(i + 1)

            if all(done):
                break
            if len(finish_lens) >= (b + 1) // 2:
                runaway_cap = min(cap, int(np.median(finish_lens) * 1.35) + 4)
            if i + 1 >= runaway_cap:
                break

        return [(mx.concatenate(seqs[k], axis=1), done[k]) for k in range(b)]

    def stream(self, text: str, voice: str, seed: int, style: str, steps: int = 7) -> Iterator[np.ndarray]:
        """Yield contiguous mono samples as the model speaks, without writing a file."""
        state = {}
        pending = []
        for patch in self._patches(text, voice, seed, steps, style, "cosine125_180"):
            pending.append(patch)
            if len(pending) == 2:  # 320 ms of audio
                yield self.vocoder.decode(mx.concatenate(pending, axis=1), state)
                pending.clear()
        if pending:
            yield self.vocoder.decode(pending[0], state)

    def generate(
        self,
        text: str,
        voice: str,
        seed: int,
        *,
        steps: int = 16,
        style: str = "normal",
        schedule: str = "cosine125_180",
        best_of: int = 4,
    ) -> np.ndarray:
        candidates = self._patches_batch(text, voice, seed, steps, style, schedule, best_of)
        decoded = [
            (np.array(patches.astype(mx.float32)), self.vocoder.decode(patches), stopped)
            for patches, stopped in _cancellable_candidates(candidates)
        ]
        best = _score_candidates(decoded, self.voices[voice]["vec"], SAMPLE_RATE)
        return _master_audio(decoded[best][1])
