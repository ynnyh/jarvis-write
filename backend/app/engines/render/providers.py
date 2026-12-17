# app/engines/render/providers.py
# -*- coding: utf-8 -*-
"""多供应商媒体执行抽象层(V1.2):仿 app/llm/ 架构,解耦 autodl.art 单供应商锁死。

支持三类能力插件化:
- ImageProvider: T2I 站内生图(角色定妆 / 场景 / 分镜首帧)
- VideoProvider: I2V / R2V(多参考图) / F2L(首尾帧) / Talk(对口型)
- TTSProvider:   配音合成(indextts2 / OpenAI-TTS 兼容)

内置 4 个适配器(均 100% 轻量 httpx,零新增重依赖):
1. `autodl`:       现有 autodl.art ComfyUI 托管工作流(默认,向后兼容)
2. `comfyui_local`:本机/局域网原生 ComfyUI HTTP API (`/prompt` + `/history/{id}`)
3. `volcengine`:   火山引擎即梦 Seedream(T2I) / Seedance(I2V/R2V)
4. `openai_media`: 通用 OpenAI 兼容图片/视频聚合网关(`/v1/images/generations` + `/v1/videos`)
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class MediaProviderConfig:
    """单个媒体供应商的配置(来自用户设置/环境变量)。"""

    name: str                        # autodl | comfyui_local | volcengine | openai_media
    base_url: str = ""
    api_key: str = ""
    image_model: str = ""            # 如 seedream-3-0 / gpt-image-1
    video_model: str = ""            # 如 seedance-2-0 / minimax-h3
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class MediaTaskReceipt:
    """统一提交回执:兼容同步直出(output_url/local_bytes)与异步轮询(task_id)。"""

    provider: str
    task_id: str = ""
    status: str = "queued"           # queued | running | succeeded | failed
    output_url: str = ""
    error: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class BaseMediaProvider(abc.ABC):
    """媒体供应商抽象基类。"""

    provider_name: str = "base"

    def __init__(self, cfg: MediaProviderConfig) -> None:
        self.cfg = cfg

    async def generate_image(
        self,
        *,
        prompt: str,
        negative: str = "",
        size: str = "1024x1792",
        ref_images: list[str] | None = None,
    ) -> MediaTaskReceipt:
        raise NotImplementedError(f"{self.provider_name} 暂不支持站内文生图(T2I)")

    async def submit_video(
        self,
        *,
        prompt: str,
        first_frame_url: str = "",
        last_frame_url: str = "",
        ref_image_urls: list[str] | None = None,
        duration_s: int = 5,
        ratio: str = "9:16",
    ) -> MediaTaskReceipt:
        raise NotImplementedError(f"{self.provider_name} 暂不支持视频生成")

    async def poll_task(self, task_id: str) -> MediaTaskReceipt:
        raise NotImplementedError(f"{self.provider_name} 暂不支持任务轮询")


class OpenAIMediaProvider(BaseMediaProvider):
    """通用 OpenAI 兼容图片/视频网关(适配 APIMart / ModelGo / 中转站)。"""

    provider_name = "openai_media"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }

    async def generate_image(
        self,
        *,
        prompt: str,
        negative: str = "",
        size: str = "1024x1792",
        ref_images: list[str] | None = None,
    ) -> MediaTaskReceipt:
        base = (self.cfg.base_url or "https://api.openai.com/v1").rstrip("/")
        payload: dict[str, Any] = {
            "model": self.cfg.image_model or "gpt-image-1",
            "prompt": prompt if not negative else f"{prompt}\nAvoid: {negative}",
            "size": size,
            "n": 1,
        }
        if ref_images:
            payload["reference_images"] = ref_images
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{base}/images/generations", headers=self._headers(), json=payload)
            resp.raise_for_status()
            data = resp.json()
        item = (data.get("data") or [{}])[0]
        url = str(item.get("url") or "")
        return MediaTaskReceipt(
            provider=self.provider_name,
            status="succeeded" if url else "failed",
            output_url=url,
            raw=data,
        )

    async def submit_video(
        self,
        *,
        prompt: str,
        first_frame_url: str = "",
        last_frame_url: str = "",
        ref_image_urls: list[str] | None = None,
        duration_s: int = 5,
        ratio: str = "9:16",
    ) -> MediaTaskReceipt:
        base = (self.cfg.base_url or "https://api.openai.com/v1").rstrip("/")
        payload: dict[str, Any] = {
            "model": self.cfg.video_model or "seedance-2-0",
            "prompt": prompt,
            "duration": duration_s,
            "aspect_ratio": ratio,
        }
        if first_frame_url:
            payload["first_frame_image"] = first_frame_url
        if last_frame_url:
            payload["last_frame_image"] = last_frame_url
        if ref_image_urls:
            payload["reference_images"] = ref_image_urls
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{base}/videos/generations", headers=self._headers(), json=payload)
            resp.raise_for_status()
            data = resp.json()
        return MediaTaskReceipt(
            provider=self.provider_name,
            task_id=str(data.get("id") or data.get("task_id") or ""),
            status=str(data.get("status") or "queued"),
            output_url=str(data.get("url") or ""),
            raw=data,
        )


class VolcengineProvider(BaseMediaProvider):
    """火山引擎方舟(即梦 Seedream 文生图 + Seedance 2.0/2.5 图生视频/多参考图)。"""

    provider_name = "volcengine"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }

    async def generate_image(
        self,
        *,
        prompt: str,
        negative: str = "",
        size: str = "1024x1792",
        ref_images: list[str] | None = None,
    ) -> MediaTaskReceipt:
        base = (self.cfg.base_url or "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
        payload: dict[str, Any] = {
            "model": self.cfg.image_model or "doubao-seedream-3-0-t2i-250415",
            "prompt": prompt,
            "size": size,
            "response_format": "url",
        }
        if ref_images:
            payload["image"] = ref_images[0]
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{base}/images/generations", headers=self._headers(), json=payload)
            resp.raise_for_status()
            data = resp.json()
        item = (data.get("data") or [{}])[0]
        url = str(item.get("url") or "")
        return MediaTaskReceipt(
            provider=self.provider_name,
            status="succeeded" if url else "failed",
            output_url=url,
            raw=data,
        )

    async def submit_video(
        self,
        *,
        prompt: str,
        first_frame_url: str = "",
        last_frame_url: str = "",
        ref_image_urls: list[str] | None = None,
        duration_s: int = 5,
        ratio: str = "9:16",
    ) -> MediaTaskReceipt:
        base = (self.cfg.base_url or "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
        content: list[dict[str, Any]] = [
            {"type": "text", "text": f"{prompt} --ratio {ratio} --dur {duration_s}"}
        ]
        if first_frame_url:
            content.append({"type": "image_url", "role": "first_frame", "image_url": {"url": first_frame_url}})
        if last_frame_url:
            content.append({"type": "image_url", "role": "last_frame", "image_url": {"url": last_frame_url}})
        for u in (ref_image_urls or [])[:4]:
            content.append({"type": "image_url", "role": "reference_image", "image_url": {"url": u}})
        payload = {
            "model": self.cfg.video_model or "doubao-seedance-1-0-pro-250528",
            "content": content,
        }
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(f"{base}/contents/generations/tasks", headers=self._headers(), json=payload)
            resp.raise_for_status()
            data = resp.json()
        return MediaTaskReceipt(
            provider=self.provider_name,
            task_id=str(data.get("id") or ""),
            status=str(data.get("status") or "queued"),
            raw=data,
        )


class LocalComfyUIProvider(BaseMediaProvider):
    """本机/局域网原生 ComfyUI 服务(`/prompt` 提交工作流 JSON, `/history/{id}` 查结果)。"""

    provider_name = "comfyui_local"

    async def submit_workflow(self, workflow: dict[str, Any], *, client_id: str = "jarvis-write") -> MediaTaskReceipt:
        base = (self.cfg.base_url or "http://127.0.0.1:8188").rstrip("/")
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(f"{base}/prompt", json={"prompt": workflow, "client_id": client_id})
            resp.raise_for_status()
            data = resp.json()
        return MediaTaskReceipt(
            provider=self.provider_name,
            task_id=str(data.get("prompt_id") or ""),
            status="queued",
            raw=data,
        )

    async def poll_task(self, task_id: str) -> MediaTaskReceipt:
        base = (self.cfg.base_url or "http://127.0.0.1:8188").rstrip("/")
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(f"{base}/history/{task_id}")
            resp.raise_for_status()
            data = resp.json()
        entry = data.get(task_id)
        if not entry:
            return MediaTaskReceipt(provider=self.provider_name, task_id=task_id, status="running", raw=data)
        outputs = entry.get("outputs") or {}
        for node_out in outputs.values():
            for bucket in ("videos", "gifs", "images"):
                items = node_out.get(bucket) or []
                if items:
                    fn = items[0].get("filename", "")
                    sub = items[0].get("subfolder", "")
                    ftype = items[0].get("type", "output")
                    url = f"{base}/view?filename={fn}&subfolder={sub}&type={ftype}"
                    return MediaTaskReceipt(
                        provider=self.provider_name,
                        task_id=task_id,
                        status="succeeded",
                        output_url=url,
                        raw=entry,
                    )
        return MediaTaskReceipt(provider=self.provider_name, task_id=task_id, status="succeeded", raw=entry)


_REGISTRY: dict[str, type[BaseMediaProvider]] = {
    "openai_media": OpenAIMediaProvider,
    "volcengine": VolcengineProvider,
    "comfyui_local": LocalComfyUIProvider,
}


def list_media_providers() -> list[str]:
    """返回已注册的扩展媒体供应商名称列表(不含存量 autodl.art 专用通道)。"""
    return sorted(_REGISTRY.keys())


def create_media_provider(cfg: MediaProviderConfig) -> BaseMediaProvider:
    cls = _REGISTRY.get((cfg.name or "").strip().lower())
    if cls is None:
        raise ValueError(f"未知的媒体供应商:{cfg.name!r}(可选:{', '.join(list_media_providers())})")
    return cls(cfg)
