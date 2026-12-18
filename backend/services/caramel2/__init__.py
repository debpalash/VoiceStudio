"""Caramel-2 by Cloudy. Apache-2.0, see LICENSE and NOTICE.
Adapted from sanjeevafk/caramel-2-torch at 22ec0c6609e78f2d3fd9ad9d6b336f2b4432227a.
VoiceStudio uses in-memory synthesis and its own audio export pipeline.
"""
import json
import math
import re
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from safetensors import safe_open
from safetensors.torch import load_file as safetensors_load
from scipy import signal
from tokenizers import Tokenizer

from services.inference_cancellation import current_cancellation


def _patch_completed():
    scope = current_cancellation()
    if scope is not None:
        scope.report_patch()


def _cancellable_candidates(candidates):
    scope = current_cancellation()
    for candidate in candidates:
        if scope is not None and scope.cancelled.is_set():
            raise RuntimeError("Caramel-2 inference cancelled")
        yield candidate


VOICES = ("caramel-2-female", "caramel-2-male")
STYLES = {
    "normal": "",
    "thinking": "thoughtful and warm, speaking clearly with little pauses",
    "happy": "warm, smiling, cheerful tone",
    "excited": "joyful, warm and animated, speaking clearly at an easy pace",
    "serious": "serious, lower pitched, slow and restrained",
    "shout": "shouting loudly, projecting the voice over a long distance",
}
SCHEDULES = {
    "cosine125_180": ("cosine", 1.25, 1.80),
    "cosine130_185": ("cosine", 1.30, 1.85),
    "linear120_185": ("linear", 1.20, 1.85),
    "flat125": ("flat", 1.25, 1.25),
}
SAMPLE_RATE = 48000

BOS_ID = 1
AUDIO_START_ID = 101
PAUSE_TOKENS = {"<p:200>": 73442, "<p:500>": 73443, "<p:900>": 73444}
PAUSE_RE = re.compile("(" + "|".join(map(re.escape, PAUSE_TOKENS)) + ")")


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------

class CaramelTokenizer:
    def __init__(self, path: Path):
        self._tok = Tokenizer.from_file(str(path))

    def encode(self, text: str) -> List[int]:
        text = re.sub(r"\s+", " ", text.strip())
        if not text:
            raise ValueError("Input text cannot be empty.")
        ids = [BOS_ID]
        for chunk in PAUSE_RE.split(text):
            if chunk in PAUSE_TOKENS:
                ids.append(PAUSE_TOKENS[chunk])
            elif chunk.strip():
                ids.extend(self._tok.encode(chunk.strip(), add_special_tokens=False).ids)
        return ids


# ---------------------------------------------------------------------------
# Caramel-2 Transformer Backbone
# ---------------------------------------------------------------------------

def _rotate_half(x: torch.Tensor) -> torch.Tensor:
    half = x.shape[-1] // 2
    return torch.cat((-x[..., half:], x[..., :half]), dim=-1)


def _apply_rope(
    q: torch.Tensor, k: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor
) -> Tuple[torch.Tensor, torch.Tensor]:
    dtype = q.dtype
    qf, kf = q.float(), k.float()
    return (qf * cos + _rotate_half(qf) * sin).to(dtype), (kf * cos + _rotate_half(kf) * sin).to(dtype)


class RotaryTable(nn.Module):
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
        super().__init__()
        self._args = (head_dim, theta, max_pos, orig_max_pos, short_factor, long_factor, cache_len)
        self.register_buffer("cos", torch.empty(cache_len, head_dim, dtype=torch.float32), persistent=False)
        self.register_buffer("sin", torch.empty(cache_len, head_dim, dtype=torch.float32), persistent=False)
        self.init_tables(torch.device("cpu"))

    def init_tables(self, device: torch.device) -> None:
        head_dim, theta, max_pos, orig_max_pos, short_factor, long_factor, cache_len = self._args
        scale = max_pos / orig_max_pos
        factor = math.sqrt(1.0 + math.log(scale) / math.log(orig_max_pos))
        inv_freq = 1.0 / (theta ** (np.arange(0, head_dim, 2, dtype=np.float32) / head_dim))
        ext = np.array(long_factor if max_pos > orig_max_pos else short_factor, dtype=np.float32)
        freqs = np.outer(np.arange(cache_len, dtype=np.float32), 1.0 / ext) * inv_freq
        angles = np.concatenate([freqs, freqs], axis=-1)
        self.cos = torch.from_numpy((np.cos(angles) * factor).astype(np.float32)).to(device)
        self.sin = torch.from_numpy((np.sin(angles) * factor).astype(np.float32)).to(device)

    def slice(self, length: int, offset: int = 0) -> Tuple[torch.Tensor, torch.Tensor]:
        return self.cos[offset : offset + length], self.sin[offset : offset + length]

    def at(self, pos: int) -> Tuple[torch.Tensor, torch.Tensor]:
        return self.cos[pos][None, None, None, :], self.sin[pos][None, None, None, :]


class Attention(nn.Module):
    def __init__(self, hidden: int, heads: int, kv_heads: int, head_dim: int):
        super().__init__()
        self.heads = heads
        self.kv_heads = kv_heads
        self.head_dim = head_dim
        self.q_dim = heads * head_dim
        self.kv_dim = kv_heads * head_dim
        self.scale = head_dim ** -0.5
        self.qkv_proj = nn.Linear(hidden, self.q_dim + 2 * self.kv_dim, bias=False)
        self.o_proj = nn.Linear(self.q_dim, hidden, bias=False)

    def _attend(self, q, k, v, mask=None):
        grouped = self.heads != self.kv_heads
        if grouped and q.device.type != "cuda":
            # Expand only for attention. Keep the smaller KV cache on MPS and CPU.
            repeats = self.heads // self.kv_heads
            k = k.repeat_interleave(repeats, dim=1)
            v = v.repeat_interleave(repeats, dim=1)
            grouped = False
        return F.scaled_dot_product_attention(
            q, k, v, attn_mask=mask, scale=self.scale, enable_gqa=grouped
        )

    def forward(
        self,
        x: torch.Tensor,
        rope: Optional[Tuple[torch.Tensor, torch.Tensor]],
        causal: bool,
        past_kv: Optional[Tuple[torch.Tensor, torch.Tensor]] = None,
    ) -> Tuple[torch.Tensor, Tuple[torch.Tensor, torch.Tensor]]:
        B, L, _ = x.shape
        q, k, v = self.qkv_proj(x).split((self.q_dim, self.kv_dim, self.kv_dim), dim=-1)
        q = q.view(B, L, self.heads, self.head_dim).transpose(1, 2)
        k = k.view(B, L, self.kv_heads, self.head_dim).transpose(1, 2)
        v = v.view(B, L, self.kv_heads, self.head_dim).transpose(1, 2)
        if rope is not None:
            q, k = _apply_rope(q, k, *rope)
        if past_kv is not None:
            k = torch.cat((past_kv[0], k), dim=2)
            v = torch.cat((past_kv[1], v), dim=2)

        attn_mask = None
        if causal and L > 1:
            total_len = k.shape[2]
            past_len = total_len - L
            q_pos = torch.arange(past_len, total_len, device=x.device)[:, None]
            k_pos = torch.arange(total_len, device=x.device)[None, :]
            attn_mask = k_pos <= q_pos

        out = self._attend(q, k, v, attn_mask)
        return self.o_proj(out.transpose(1, 2).reshape(B, L, self.q_dim)), (k, v)

    def step(
        self,
        x: torch.Tensor,
        rope: Optional[Tuple[torch.Tensor, torch.Tensor]],
        kc: torch.Tensor,
        vc: torch.Tensor,
        pos: int,
    ) -> torch.Tensor:
        B = x.shape[0]
        q, k, v = self.qkv_proj(x).split((self.q_dim, self.kv_dim, self.kv_dim), dim=-1)
        q = q.view(B, 1, self.heads, self.head_dim).transpose(1, 2)
        k = k.view(B, 1, self.kv_heads, self.head_dim).transpose(1, 2)
        v = v.view(B, 1, self.kv_heads, self.head_dim).transpose(1, 2)
        if rope is not None:
            q, k = _apply_rope(q, k, *rope)
        kc[:, :, pos : pos + 1, :].copy_(k)
        vc[:, :, pos : pos + 1, :].copy_(v)
        out = self._attend(q, kc[:, :, : pos + 1, :], vc[:, :, : pos + 1, :])
        return self.o_proj(out.transpose(1, 2).reshape(B, 1, self.q_dim))


class SwiGLU(nn.Module):
    def __init__(self, hidden: int, intermediate: int):
        super().__init__()
        self.intermediate = intermediate
        self.gate_up_proj = nn.Linear(hidden, 2 * intermediate, bias=False)
        self.down_proj = nn.Linear(intermediate, hidden, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        g, u = self.gate_up_proj(x).split((self.intermediate, self.intermediate), dim=-1)
        return self.down_proj(F.silu(g) * u)


class TransformerBlock(nn.Module):
    def __init__(self, hidden: int, intermediate: int, heads: int, kv_heads: int, head_dim: int, eps: float):
        super().__init__()
        self.self_attn = Attention(hidden, heads, kv_heads, head_dim)
        self.mlp = SwiGLU(hidden, intermediate)
        self.input_layernorm = nn.RMSNorm(hidden, eps=eps)
        self.post_attention_layernorm = nn.RMSNorm(hidden, eps=eps)

    def forward(
        self,
        x: torch.Tensor,
        rope: Optional[Tuple[torch.Tensor, torch.Tensor]],
        causal: bool,
        past_kv: Optional[Tuple[torch.Tensor, torch.Tensor]] = None,
    ) -> Tuple[torch.Tensor, Tuple[torch.Tensor, torch.Tensor]]:
        h, kv = self.self_attn(self.input_layernorm(x), rope, causal, past_kv)
        x = x + h
        return x + self.mlp(self.post_attention_layernorm(x)), kv

    def step(
        self,
        x: torch.Tensor,
        rope: Optional[Tuple[torch.Tensor, torch.Tensor]],
        kc: torch.Tensor,
        vc: torch.Tensor,
        pos: int,
    ) -> torch.Tensor:
        x = x + self.self_attn.step(self.input_layernorm(x), rope, kc, vc, pos)
        return x + self.mlp(self.post_attention_layernorm(x))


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
        self.layers = nn.ModuleList(
            TransformerBlock(hidden, intermediate, heads, kv_heads, head_dim, eps) for _ in range(layers)
        )
        self.norm = nn.RMSNorm(hidden, eps=eps)
        self._rope = rope

    def forward(
        self,
        x: torch.Tensor,
        causal: bool = True,
        past_kvs: Optional[Tuple[torch.Tensor, torch.Tensor]] = None,
        pos_offset: int = 0,
    ) -> Tuple[torch.Tensor, List[Tuple[torch.Tensor, torch.Tensor]]]:
        rope = self._rope.slice(x.shape[1], pos_offset) if self._rope is not None else None
        kvs = []
        for i, layer in enumerate(self.layers):
            past = (past_kvs[0][i], past_kvs[1][i]) if past_kvs is not None else None
            x, kv = layer(x, rope, causal, past)
            kvs.append(kv)
        return self.norm(x), kvs

    def step(
        self,
        x: torch.Tensor,
        kcs: List[torch.Tensor],
        vcs: List[torch.Tensor],
        pos: int,
    ) -> torch.Tensor:
        rope = self._rope.at(pos) if self._rope is not None else None
        for i, layer in enumerate(self.layers):
            x = layer.step(x, rope, kcs[i], vcs[i], pos)
        return self.norm(x)


class BottleneckQuantizer(nn.Module):
    def __init__(self, dim: int, latent_dim: int, scale: int):
        super().__init__()
        self.scale = float(scale)
        self.in_proj = nn.Linear(dim, latent_dim, bias=True)
        self.out_proj = nn.Linear(latent_dim, dim, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = torch.tanh(self.in_proj(x))
        return self.out_proj(torch.round(h * self.scale) / self.scale)


class PatchEncoder(nn.Module):
    def __init__(self, cfg: dict, kv_heads: int, eps: float, rope: RotaryTable, feat_dim: int):
        super().__init__()
        h = cfg["hidden_size"]
        self.special_token = nn.Parameter(torch.zeros((1, 1, 1, h)))
        self.in_proj = nn.Linear(feat_dim, h, bias=True)
        self.encoder = TransformerStack(
            h, cfg["intermediate_size"], cfg["num_layers"], cfg["num_heads"], kv_heads, cfg["head_dim"], eps, rope=rope
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, T, P, _ = x.shape
        h = self.in_proj(x)
        cls = self.special_token.to(h.dtype).expand(B, T, 1, h.shape[-1])
        out, _ = self.encoder(torch.cat((cls, h), dim=2).reshape(B * T, P + 1, h.shape[-1]), causal=False)
        return out[:, 0, :].reshape(B, T, -1)


class TimeMLP(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.linear_1 = nn.Linear(dim, dim, bias=True)
        self.linear_2 = nn.Linear(dim, dim, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.linear_2(F.silu(self.linear_1(x)))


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
            h, cfg["intermediate_size"], cfg["num_layers"], cfg["num_heads"], kv_heads, cfg["head_dim"], eps, rope=rope
        )

    def _sin_emb(self, val: float) -> torch.Tensor:
        half = self.hidden // 2
        freq = np.exp(np.arange(half, dtype=np.float32) * -(math.log(10000.0) / (half - 1)))
        ang = 1000.0 * float(val) * freq
        arr = np.concatenate([np.sin(ang), np.cos(ang)])[None, :].astype(np.float32)
        p = self.in_proj.weight
        return torch.from_numpy(arr).to(device=p.device, dtype=p.dtype)

    def time_table(self, t_span: np.ndarray) -> torch.Tensor:
        dt0 = self.delta_time_mlp(self._sin_emb(0.0))
        return torch.stack([self.time_mlp(self._sin_emb(float(t))) + dt0 for t in t_span[:-1]], dim=0)[:, :, None, :]

    def velocity(
        self, x: torch.Tensor, both_mu: torch.Tensor, t_emb: torch.Tensor, both_cond: torch.Tensor
    ) -> torch.Tensor:
        xp = self.in_proj(x)
        seq = torch.cat(
            (both_mu, t_emb.expand(both_mu.shape[0], 1, self.hidden), both_cond, torch.cat((xp, xp), dim=0)),
            dim=1,
        )
        hidden, _ = self.decoder(seq, causal=False)
        return self.out_proj(hidden[:, both_cond.shape[1] + both_mu.shape[1] + 1 :, :])


class CaramelAcousticModel(nn.Module):
    def __init__(self, cfg: dict):
        super().__init__()
        b = cfg["backbone"]
        self._lm_rope = RotaryTable(
            b["head_dim"],
            b["rope_theta"],
            b["max_pos"],
            b["rope_orig_max_pos"],
            b["rope_short_factor"],
            b["rope_long_factor"],
            cfg["max_length"],
        )
        self._local_rope = RotaryTable(
            cfg["flow"]["head_dim"],
            b["rope_theta"],
            b["max_pos"],
            b["rope_orig_max_pos"],
            b["rope_short_factor"],
            b["rope_long_factor"],
            64,
        )
        lm_rope = self._lm_rope
        local_rope = self._local_rope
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
        self.feat_encoder = PatchEncoder(cfg["encoder"], b["num_kv_heads"], b["rms_eps"], local_rope, cfg["feat_dim"])
        self.estimator = FlowEstimator(cfg["flow"], b["num_kv_heads"], b["rms_eps"], local_rope, cfg["feat_dim"])
        self.fsq_layer = BottleneckQuantizer(b["hidden_size"], cfg["fsq_dim"], cfg["fsq_scale"])
        self.enc_to_lm_proj = nn.Linear(cfg["encoder"]["hidden_size"], b["hidden_size"], bias=True)
        self.lm_to_dit_proj = nn.Linear(b["hidden_size"], cfg["flow"]["hidden_size"], bias=True)
        self.res_to_dit_proj = nn.Linear(b["hidden_size"], cfg["flow"]["hidden_size"], bias=True)
        self.fusion_concat_proj = nn.Linear(b["hidden_size"] * 2, b["hidden_size"], bias=True)
        self.stop_proj = nn.Linear(b["hidden_size"], b["hidden_size"], bias=True)
        self.stop_head = nn.Linear(b["hidden_size"], 2, bias=False)

    def load_checkpoint(self, path: Path, dtype: torch.dtype, device: torch.device) -> None:
        self.to(dtype=dtype)
        self.to_empty(device=device)
        self._lm_rope.init_tables(device)
        self._local_rope.init_tables(device)

        params = dict(self.named_parameters())

        qkv_parts: Dict[str, set] = {}
        mlp_parts: Dict[str, set] = {}
        loaded_direct: set = set()

        with safe_open(str(path), framework="pt", device="cpu") as f, torch.no_grad():
            for raw_k in f.keys():
                k = raw_k[len("feat_decoder.") :] if raw_k.startswith("feat_decoder.estimator.") else raw_k
                t = f.get_tensor(raw_k)
                if k.endswith(".self_attn.q_proj.weight"):
                    target = k[: -len("q_proj.weight")] + "qkv_proj.weight"
                    p = params[target]
                    # Note: encoder/decoder have q_dim == 2048, kv_dim == 256 too, inferred dynamically from tensor shape
                    p[: t.shape[0]].copy_(t)
                    qkv_parts.setdefault(target, set()).add("q")
                elif k.endswith(".self_attn.k_proj.weight"):
                    target = k[: -len("k_proj.weight")] + "qkv_proj.weight"
                    p = params[target]
                    # Find parent module q_dim cleanly via total_rows - 2 * kv_dim
                    kv = t.shape[0]
                    qd = p.shape[0] - 2 * kv
                    p[qd : qd + kv].copy_(t)
                    qkv_parts.setdefault(target, set()).add("k")
                elif k.endswith(".self_attn.v_proj.weight"):
                    target = k[: -len("v_proj.weight")] + "qkv_proj.weight"
                    p = params[target]
                    kv = t.shape[0]
                    p[-kv:].copy_(t)
                    qkv_parts.setdefault(target, set()).add("v")
                elif k.endswith(".mlp.gate_proj.weight"):
                    target = k[: -len("gate_proj.weight")] + "gate_up_proj.weight"
                    p = params[target]
                    p[: t.shape[0]].copy_(t)
                    mlp_parts.setdefault(target, set()).add("g")
                elif k.endswith(".mlp.up_proj.weight"):
                    target = k[: -len("up_proj.weight")] + "gate_up_proj.weight"
                    p = params[target]
                    p[t.shape[0] :].copy_(t)
                    mlp_parts.setdefault(target, set()).add("u")
                else:
                    if k not in params:
                        raise KeyError(f"Unexpected checkpoint key: {k}")
                    params[k].copy_(t)
                    loaded_direct.add(k)

        for target, parts in qkv_parts.items():
            if parts != {"q", "k", "v"}:
                raise RuntimeError(f"Incomplete QKV fusion for {target}: {parts}")
        for target, parts in mlp_parts.items():
            if parts != {"g", "u"}:
                raise RuntimeError(f"Incomplete MLP fusion for {target}: {parts}")
        accounted = loaded_direct | set(qkv_parts) | set(mlp_parts)
        missing = set(params) - accounted
        if missing:
            raise RuntimeError(f"Missing parameters from checkpoint: {sorted(missing)}")

        self.eval()


# ---------------------------------------------------------------------------
# Caramel-2 Audio Vocoder (channel-first PyTorch Conv1d / ConvTranspose1d)
# ---------------------------------------------------------------------------

def _snake(x: torch.Tensor, a: torch.Tensor) -> torch.Tensor:
    s = torch.sin(a * x)
    return x + (1.0 / (a + 1e-9)) * (s * s)


def _cconv(
    x: torch.Tensor, w: torch.Tensor, b: torch.Tensor, pad: int, dil: int = 1, groups: int = 1
) -> torch.Tensor:
    if pad > 0:
        x = F.pad(x, (pad, 0))
    return F.conv1d(x, w, bias=b, stride=1, padding=0, dilation=dil, groups=groups)


class CaramelVocoder:
    def __init__(self, path: Path, rates: List[int], device: torch.device):
        raw = safetensors_load(str(path), device="cpu")
        sd = {k: v.to(device=device, dtype=torch.float32) for k, v in raw.items()}
        del raw

        def cw(t: torch.Tensor) -> torch.Tensor:
            # MLX conv1d: (C_out, K, C_in) -> PyTorch: (C_out, C_in, K)
            return t.permute(0, 2, 1).contiguous()

        def tw(t: torch.Tensor) -> torch.Tensor:
            # MLX conv_transpose1d: (C_out, K, C_in) -> PyTorch: (C_in, C_out, K)
            return t.permute(2, 0, 1).contiguous()

        def ch(t: torch.Tensor) -> torch.Tensor:
            # MLX (1, 1, C) -> PyTorch (1, C, 1)
            return t.permute(0, 2, 1).contiguous()

        self.device = device
        self.rates = rates
        self.in0_w, self.in0_b, self.in0_g = cw(sd["in0.w"]), sd["in0.b"], int(sd["in0.w"].shape[0])
        self.in1_w, self.in1_b = cw(sd["in1.w"]), sd["in1.b"]
        self.blocks = []
        for bi, stride in enumerate(rates):
            bp = f"b{bi}"
            pad = math.ceil(stride / 2)
            rus = []
            for ri, dil in enumerate((1, 3, 9)):
                rp = f"{bp}.r{ri}"
                rus.append(
                    (
                        ch(sd[f"{rp}.a0"]),
                        cw(sd[f"{rp}.w1"]),
                        sd[f"{rp}.b1"],
                        int(sd[f"{rp}.w1"].shape[0]),
                        dil,
                        6 * dil,
                        ch(sd[f"{rp}.a2"]),
                        cw(sd[f"{rp}.w3"]),
                        sd[f"{rp}.b3"],
                    )
                )
            self.blocks.append(
                (
                    ch(sd[f"{bp}.sr_scale"]),
                    ch(sd[f"{bp}.sr_bias"]),
                    ch(sd[f"{bp}.up_a"]),
                    tw(sd[f"{bp}.up_w"]),
                    sd[f"{bp}.up_b"].view(1, -1, 1),
                    stride,
                    pad * 2 - (stride % 2),
                    rus,
                )
            )
        self.out_a, self.out_w, self.out_b = ch(sd["out.a"]), cw(sd["out.w"]), sd["out.b"]

    @torch.inference_mode()
    def decode(self, latents: torch.Tensor, state: Optional[dict] = None) -> np.ndarray:
        """Decode (B, T, C) latents into mono float32 PCM waveform."""

        def causal(key, x, w, b, pad, groups=1, dil=1):
            if state is not None:
                if key in state:
                    x = torch.cat((state[key], x), dim=2)
                else:
                    x = F.pad(x, (pad, 0))
                state[key] = x[:, :, -pad:].clone()
                pad = 0
            return _cconv(x, w, b, pad=pad, dil=dil, groups=groups)

        # Transpose (B, T, C) -> (B, C, T)
        x = latents.to(device=self.device, dtype=torch.float32).permute(0, 2, 1).contiguous()
        x = causal("in", x, self.in0_w, self.in0_b, 6, self.in0_g)
        x = _cconv(x, self.in1_w, self.in1_b, pad=0)
        for i, (sr_s, sr_b, up_a, up_w, up_b, stride, trim, rus) in enumerate(self.blocks):
            x = _snake(x * sr_s + sr_b, up_a)
            x = F.conv_transpose1d(x, up_w, bias=None, stride=stride, padding=0)
            if state is not None and trim:
                tail = x[:, :, -trim:].clone()
                x = x[:, :, :-trim]
                if i in state:
                    x = torch.cat((x[:, :, :trim] + state[i], x[:, :, trim:]), dim=2)
                state[i] = tail
            elif trim:
                x = x[:, :, :-trim]
            x = x + up_b
            for j, (a0, w1, b1, g1, dil, pad, a2, w3, b3) in enumerate(rus):
                y = causal((i, j), _snake(x, a0), w1, b1, pad, g1, dil)
                x = x + _cconv(_snake(y, a2), w3, b3, pad=0)
        x = torch.tanh(causal("out", _snake(x, self.out_a), self.out_w, self.out_b, 6))
        return x[0, 0, :].cpu().numpy().astype(np.float32)


# ---------------------------------------------------------------------------
# Output Voice Conditioning & Loudness Mastering
# ---------------------------------------------------------------------------

def _master_audio(audio: np.ndarray, rate: int = SAMPLE_RATE) -> np.ndarray:
    x = np.asarray(audio, dtype=np.float64)
    if np.max(np.abs(x)) < 0.001:
        return x.astype(np.float32)

    # Clean voice high-pass at 72 Hz + subtle +1 dB presence at 2.7 kHz (Q = 0.8)
    sos = signal.butter(2, 72, btype="highpass", fs=rate, output="sos")
    y = signal.sosfilt(sos, x)
    w = 2.0 * math.pi * 2700.0 / rate
    a = 10.0 ** (1.0 / 40.0)
    alpha = math.sin(w) / 1.6
    mid = -2.0 * math.cos(w)
    y = signal.lfilter(
        [1.0 + alpha * a, mid, 1.0 - alpha * a], [1.0 + alpha / a, mid, 1.0 - alpha / a], y
    )

    return (y / max(1.0, np.max(np.abs(y)) / 0.95)).astype(np.float32)


def _guidance_schedule(n_steps: int, name: str = "cosine125_180") -> Tuple[np.ndarray, np.ndarray, int]:
    kind, lo, hi = SCHEDULES[name]
    t = np.linspace(1.0, 0.0, n_steps + 1, dtype=np.float32)
    t = t + (np.cos(math.pi / 2.0 * t) - 1.0 + t)
    zero = max(1, int((n_steps + 1) * 0.04))
    w = [0.0] * zero
    for i in range(n_steps - zero):
        u = i / max(1, n_steps - zero - 1)
        if kind == "cosine":
            u = (1.0 - math.cos(math.pi * u)) / 2.0
        elif kind == "flat":
            u = 0.0
        w.append(lo + (hi - lo) * u)
    return t, np.array(w, dtype=np.float32), zero


def _score_candidates(candidates: list, ref_feat: np.ndarray, sr: int = SAMPLE_RATE) -> int:
    """Rank batched candidates by single-voice clarity, clean pauses, speaker match, and pace consensus."""
    if len(candidates) == 1:
        return 0

    if ref_feat.ndim == 1:
        ref_vec = ref_feat.astype(np.float32)
    else:
        ref_flat = ref_feat.reshape(-1, ref_feat.shape[-1]).astype(np.float32)
        ref_norms = np.linalg.norm(ref_flat, axis=1)
        ref_vec = ref_flat[ref_norms >= np.percentile(ref_norms, 25)].mean(axis=0)
    ref_vec = ref_vec / (np.linalg.norm(ref_vec) + 1e-8)

    sos_voice = signal.butter(3, [80.0, 3400.0], btype="bandpass", fs=sr, output="sos")
    sos_mid = signal.butter(3, [150.0, 3400.0], btype="bandpass", fs=sr, output="sos")
    win, hop, nfft = int(0.030 * sr), int(0.010 * sr), 4096
    lag_lo, lag_hi, fry_lag = int(sr / 400), int(sr / 65), int(sr / 79)

    clean_durs = [len(w) / sr for _, w, stopped in candidates if stopped]
    all_durs = [len(w) / sr for _, w, _ in candidates]
    med_dur = float(np.median(clean_durs if clean_durs else all_durs))

    best_idx, best_score = 0, -1e9
    for idx, (_, wav, stopped) in enumerate(candidates):
        patches_np = candidates[idx][0]
        dur = len(wav) / sr
        if len(wav) < win * 4:
            continue

        band = signal.sosfilt(sos_voice, wav).astype(np.float32)
        n_f = (len(band) - win) // hop + 1
        strides = (band.strides[0] * hop, band.strides[0])
        frames = np.lib.stride_tricks.as_strided(band, shape=(n_f, win), strides=strides)
        frms = np.sqrt(np.mean(frames * frames, axis=1))
        p90 = float(np.percentile(frms, 90)) + 1e-8
        voiced = frames[frms > max(0.012, 0.25 * p90)]
        if len(voiced) >= 4:
            v = voiced - voiced.mean(axis=1, keepdims=True)
            spec = np.fft.rfft(v, n=nfft, axis=1)
            ac = np.fft.irfft(spec.real * spec.real + spec.imag * spec.imag, n=nfft, axis=1)
            e0 = ac[:, 0:1] + 1e-8
            r_win = ac[:, lag_lo:lag_hi] / e0
            peaks = r_win.max(axis=1)
            peak_lags = r_win.argmax(axis=1) + lag_lo
            hnr = float(np.median(peaks))
            fry_frac = float(np.mean(peak_lags > fry_lag))
        else:
            hnr, fry_frac = 0.0, 1.0

        mid = signal.sosfilt(sos_mid, wav).astype(np.float32)
        m_frames = np.lib.stride_tricks.as_strided(mid, shape=(n_f, win), strides=(mid.strides[0] * hop, mid.strides[0]))
        mrms = np.sqrt(np.mean(m_frames * m_frames, axis=1))
        inner = mrms[15:-15] if len(mrms) > 40 else mrms
        mp90 = float(np.percentile(inner, 90)) + 1e-8
        quiet = inner[inner <= np.percentile(inner, 35)]
        bleed = float(np.percentile(quiet, 75)) / mp90 if len(quiet) else 0.0
        bleed_pen = max(0.0, bleed - 0.03)

        flat = patches_np.reshape(-1, patches_np.shape[-1]).astype(np.float32)
        norms = np.linalg.norm(flat, axis=1)
        active = flat[norms >= np.percentile(norms, 25)] if len(flat) > 4 else flat
        cand_vec = active.mean(axis=0)
        sim = float(np.dot(cand_vec, ref_vec) / (np.linalg.norm(cand_vec) + 1e-8))

        dur_dev = abs(dur - med_dur) / max(med_dur, 1.0)
        stop_pen = 0.0 if stopped else 3.5

        score = 2.6 * hnr - 2.2 * fry_frac - 3.5 * bleed_pen + 1.6 * sim - 2.2 * dur_dev - stop_pen
        if score > best_score:
            best_score, best_idx = score, idx

    return best_idx


class CaramelEngine:
    def __init__(self, weights_dir: Path, device: str = "cpu", dtype_name: str = "fp32"):
        self.device = torch.device(device)
        self.dtype = torch.bfloat16 if dtype_name == "bf16" else torch.float32

        self.cfg = json.loads((weights_dir / "config.json").read_text())
        self.patch_size = int(self.cfg["patch_size"])
        self.feat_dim = int(self.cfg["feat_dim"])
        self.max_length = int(self.cfg["max_length"])

        self.tokenizer = CaramelTokenizer(weights_dir / "tokenizer.json")
        raw_voices = safetensors_load(str(weights_dir / "voices.safetensors"), device="cpu")
        self.voices: Dict[str, Dict[str, object]] = {
            v: {
                "bk": raw_voices[f"{v}.bk"].to(device=self.device, dtype=self.dtype),
                "bv": raw_voices[f"{v}.bv"].to(device=self.device, dtype=self.dtype),
                "rk": raw_voices[f"{v}.rk"].to(device=self.device, dtype=self.dtype),
                "rv": raw_voices[f"{v}.rv"].to(device=self.device, dtype=self.dtype),
                "vec": raw_voices[f"{v}.vec"].float().numpy().astype(np.float32),
            }
            for v in VOICES
            if f"{v}.bk" in raw_voices
        }
        del raw_voices

        with torch.device("meta"):
            self.model = CaramelAcousticModel(self.cfg)
        self.model.load_checkpoint(weights_dir / "model.safetensors", dtype=self.dtype, device=self.device)
        self.vocoder = CaramelVocoder(weights_dir / "vocoder.safetensors", self.cfg["vocoder_rates"], self.device)
        self._sched_cache: Dict[Tuple[int, str], Tuple[np.ndarray, np.ndarray, torch.Tensor, int]] = {}

    @torch.inference_mode()
    def _get_schedule(self, n_steps: int, schedule: str = "cosine125_180"):
        key = (n_steps, schedule)
        if key not in self._sched_cache:
            t_span, w_np, zero = _guidance_schedule(n_steps, schedule)
            dts = (t_span[:-1] - t_span[1:]).astype(np.float32)
            t_embs = self.model.estimator.time_table(t_span)
            self._sched_cache[key] = (dts, w_np.astype(np.float32), t_embs, zero)
        return self._sched_cache[key]

    def _flow_step(
        self,
        x: torch.Tensor,
        both_mu: torch.Tensor,
        t_emb: torch.Tensor,
        both_cond: torch.Tensor,
        w_s: float,
        dt_s: float,
    ) -> torch.Tensor:
        b = x.shape[0]
        vel = self.model.estimator.velocity(x, both_mu, t_emb, both_cond)
        pos_v, neg_v = vel[:b], vel[b:]
        pf, nf = pos_v.float().reshape(b, -1), neg_v.float().reshape(b, -1)
        st = (pf * nf).sum(dim=1, keepdim=True) / ((nf * nf).sum(dim=1, keepdim=True) + 1e-8)
        base = neg_v * st.reshape(b, 1, 1).to(pos_v.dtype)
        guided = base + (w_s * (pos_v - base).float()).to(pos_v.dtype)
        return x - dt_s * guided

    def _ar_step(
        self,
        lm_h: torch.Tensor,
        pred_feat: torch.Tensor,
        pos: int,
        bk: List[torch.Tensor],
        bv: List[torch.Tensor],
        rk: List[torch.Tensor],
        rv: List[torch.Tensor],
    ) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        m = self.model
        stop = torch.argmax(m.stop_head(F.silu(m.stop_proj(lm_h))), dim=-1)
        emb = m.enc_to_lm_proj(m.feat_encoder(pred_feat[:, None, :, :]))
        nlm = m.base_lm.step(emb, bk, bv, pos)
        nlm_q = m.fsq_layer(nlm)
        rin = m.fusion_concat_proj(torch.cat((nlm_q, emb), dim=-1))
        nres = m.residual_lm.step(rin, rk, rv, pos)
        return stop, nlm_q[:, 0, :], nres[:, 0, :]

    def _prepare_prefix(self, text: str, voice: str, style: str, schedule: str, batch_size: int = 1):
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
        tok_t = torch.tensor(text_ids, dtype=torch.long, device=self.device)[None, :]
        text_emb = m.base_lm.embed_tokens(tok_t)
        enc_out, base_kvs = m.base_lm(text_emb, causal=True, past_kvs=(v["bk"], v["bv"]), pos_offset=ref_prefix_len)
        lm_h = enc_out[:, -1, :]

        res_in = m.fusion_concat_proj(torch.cat((enc_out, torch.zeros_like(enc_out)), dim=-1))
        res_out, res_kvs = m.residual_lm(res_in, causal=True, past_kvs=(v["rk"], v["rv"]), pos_offset=ref_prefix_len)
        res_h = res_out[:, -1, :]

        b = int(batch_size)
        pad = cache_len - prefix_len

        def alloc_caches(kvs):
            ks, vs = [], []
            for k, v_t in kvs:
                shape = (b, k.shape[1], cache_len, k.shape[3])
                kb = torch.empty(shape, dtype=k.dtype, device=k.device)
                vb = torch.empty(shape, dtype=v_t.dtype, device=v_t.device)
                kb[:, :, :prefix_len, :].copy_(k.expand(b, -1, -1, -1))
                vb[:, :, :prefix_len, :].copy_(v_t.expand(b, -1, -1, -1))
                if pad > 0:
                    kb[:, :, prefix_len:, :].zero_()
                    vb[:, :, prefix_len:, :].zero_()
                ks.append(kb)
                vs.append(vb)
            return ks, vs

        bk, bv = alloc_caches(base_kvs)
        rk, rv = alloc_caches(res_kvs)

        if b > 1:
            lm_h = lm_h.repeat(b, 1).contiguous()
            res_h = res_h.repeat(b, 1).contiguous()

        prefix_cond = torch.zeros((b, self.patch_size, self.feat_dim), dtype=self.dtype, device=self.device)
        return lm_h, res_h, prefix_cond, bk, bv, rk, rv, prefix_len, cap

    @torch.inference_mode()
    def _patches(
        self, text: str, voice: str, seed: int, steps: int, style: str, schedule: str
    ) -> Iterator[torch.Tensor]:
        lm_h, res_h, prefix_cond, bk, bv, rk, rv, prefix_len, cap = self._prepare_prefix(
            text, voice, style, schedule, batch_size=1
        )
        m = self.model
        gen = torch.Generator(device="cpu").manual_seed(int(seed))
        noise = torch.randn((cap, 1, self.patch_size, self.feat_dim), generator=gen, dtype=self.dtype).to(self.device)
        dts, ws, t_embs, zero = self._get_schedule(steps, schedule)

        for i in range(cap):
            mu = torch.cat((m.lm_to_dit_proj(lm_h), m.res_to_dit_proj(res_h)), dim=-1).reshape(1, 2, -1)
            both_mu = torch.cat((mu, torch.zeros_like(mu)), dim=0)
            cp = m.estimator.cond_proj(prefix_cond)
            both_cond = torch.cat((cp, cp), dim=0)

            x = noise[i]
            for j in range(zero, steps):
                x = self._flow_step(x, both_mu, t_embs[j], both_cond, float(ws[j]), float(dts[j]))
            pred = x

            stop, lm_h, res_h = self._ar_step(lm_h, pred, prefix_len + i, bk, bv, rk, rv)
            prefix_cond = pred
            _patch_completed()
            yield pred
            if i > 2 and int(stop[0].item()) == 1:
                break

    @torch.inference_mode()
    def _patches_batch(
        self, text: str, voice: str, seed: int, steps: int, style: str, schedule: str, batch_size: int
    ) -> list:
        """Generate `batch_size` seeds in parallel using one shared prefix prefill."""
        b = max(1, min(4, int(batch_size)))
        if b == 1:
            seq = list(self._patches(text, voice, seed, steps, style, schedule))
            return [(torch.cat(seq, dim=1), True)]

        lm_h, res_h, prefix_cond, bk, bv, rk, rv, prefix_len, cap = self._prepare_prefix(
            text, voice, style, schedule, batch_size=b
        )
        m = self.model

        noises = []
        for k in range(b):
            gen = torch.Generator(device="cpu").manual_seed((int(seed) + k) % (1 << 64))
            noises.append(
                torch.randn((cap, 1, self.patch_size, self.feat_dim), generator=gen, dtype=self.dtype).to(self.device)
            )
        noise = torch.cat(noises, dim=1)

        dts, ws, t_embs, zero = self._get_schedule(steps, schedule)

        seqs = [[] for _ in range(b)]
        done = [False] * b
        finish_lens = []
        runaway_cap = cap

        for i in range(cap):
            mu = torch.cat((m.lm_to_dit_proj(lm_h), m.res_to_dit_proj(res_h)), dim=-1).reshape(b, 2, -1)
            both_mu = torch.cat((mu, torch.zeros_like(mu)), dim=0)
            cp = m.estimator.cond_proj(prefix_cond)
            both_cond = torch.cat((cp, cp), dim=0)

            x = noise[i]
            for j in range(zero, steps):
                x = self._flow_step(x, both_mu, t_embs[j], both_cond, float(ws[j]), float(dts[j]))
            pred = x

            stop, lm_h, res_h = self._ar_step(lm_h, pred, prefix_len + i, bk, bv, rk, rv)
            prefix_cond = pred

            stops = stop.tolist()
            _patch_completed()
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

        return [(torch.cat(seqs[k], dim=1), done[k]) for k in range(b)]

    def stream(self, text: str, voice: str, seed: int, style: str, steps: int = 7) -> Iterator[np.ndarray]:
        state = {}
        pending = []
        for patch in self._patches(text, voice, seed, steps, style, "cosine125_180"):
            pending.append(patch)
            if len(pending) == 2:
                yield self.vocoder.decode(torch.cat(pending, dim=1), state)
                pending.clear()
        if pending:
            yield self.vocoder.decode(pending[0], state)

    @torch.inference_mode()
    def generate(
        self, text: str, voice: str, seed: int, *, steps: int = 16, style: str = "normal",
        schedule: str = "cosine125_180", best_of: int = 4,
    ) -> np.ndarray:
        candidates = self._patches_batch(text, voice, seed, steps, style, schedule, best_of)
        decoded = [
            (patches.float().cpu().numpy(), self.vocoder.decode(patches), stopped)
            for patches, stopped in _cancellable_candidates(candidates)
        ]
        best = _score_candidates(decoded, self.voices[voice]["vec"], SAMPLE_RATE)
        return _master_audio(decoded[best][1])


# MLX arrays and compiled steps retain their creating thread's streams. VoiceStudio
# dispatches file renders and native PCM to different workers, even on one GPU.
class MetalWorker:
    def __init__(self, model_class, weights_dir: Path):
        from concurrent.futures import ThreadPoolExecutor

        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="caramel-mlx")
        self._model = self._run(model_class, weights_dir)

    def _run(self, fn, *args, **kwargs):
        scope = current_cancellation()
        if scope is not None:
            return self._worker.submit(scope.delegate, fn, *args, **kwargs).result()
        return self._worker.submit(fn, *args, **kwargs).result()

    def generate(self, *args, **kwargs) -> np.ndarray:
        return self._run(self._model.generate, *args, **kwargs)

    def stream(self, *args, **kwargs) -> Iterator[np.ndarray]:
        chunks = self._model.stream(*args, **kwargs)

        def next_chunk() -> Optional[np.ndarray]:
            return next(chunks, None)

        try:
            while (audio := self._run(next_chunk)) is not None:
                yield audio
        finally:
            self._worker.submit(chunks.close).result()
