# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""HTTP client for ComfyUI. Execution is polled via /history (no wait in the host)."""

from __future__ import annotations

import io
import time
import uuid
from typing import Any

import requests


class ComfyError(RuntimeError):
    pass


def execution_error_message(messages: Any) -> str:
    """One line from ComfyUI's execution log, naming the node that failed."""
    if isinstance(messages, list):
        for event in messages:
            if not isinstance(event, (list, tuple)) or len(event) < 2:
                continue
            if event[0] != "execution_error" or not isinstance(event[1], dict):
                continue
            payload = event[1]
            node = str(payload.get("node_type") or payload.get("node_id") or "a node")
            text = str(payload.get("exception_message") or payload.get("exception_type") or "failed")
            return f"{node}: {text.strip()}"
    text = str(messages).strip()
    return text[:500] if text else "the workflow failed"


class ComfyClient:
    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.client_id = str(uuid.uuid4())

    def _url(self, path: str) -> str:
        return self.base_url + path

    def get_json(self, path: str) -> Any:
        try:
            r = self.session.get(self._url(path), timeout=self.timeout)
        except requests.RequestException as exc:
            raise ComfyError(f"cannot reach ComfyUI at {self.base_url}: {exc}") from exc
        if r.status_code >= 400:
            raise ComfyError(f"GET {path} failed ({r.status_code}): {r.text[:500]}")
        return r.json()

    def post_json(self, path: str, payload: dict[str, Any]) -> Any:
        response = self.post(path, payload)
        try:
            return response.json()
        except ValueError as exc:
            raise ComfyError(f"POST {path} returned non-JSON ({response.status_code})") from exc

    def post(self, path: str, payload: dict[str, Any]) -> requests.Response:
        try:
            response = self.session.post(self._url(path), json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ComfyError(f"POST {path} failed: {exc}") from exc
        if response.status_code >= 400:
            raise ComfyError(f"POST {path} failed ({response.status_code}): {response.text[:500]}")
        return response

    def object_info(self) -> dict[str, Any]:
        data = self.get_json("/object_info")
        if not isinstance(data, dict):
            raise ComfyError("object_info did not return an object")
        return data

    def upload_image(self, filename: str, body: bytes, content_type: str = "application/octet-stream") -> str:
        files = {"image": (filename, io.BytesIO(body), content_type)}
        data = {"overwrite": "true"}
        try:
            r = self.session.post(
                self._url("/upload/image"),
                files=files,
                data=data,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ComfyError(f"upload failed: {exc}") from exc
        if r.status_code >= 400:
            raise ComfyError(f"upload failed ({r.status_code}): {r.text[:500]}")
        payload = r.json()
        name = payload.get("name") or filename
        sub = payload.get("subfolder") or ""
        return f"{sub}/{name}" if sub else str(name)

    def upload_png(self, filename: str, png_bytes: bytes) -> str:
        return self.upload_image(filename, png_bytes, "image/png")

    def submit_prompt(self, prompt: dict[str, Any]) -> str:
        body = {"prompt": prompt, "client_id": self.client_id}
        try:
            r = self.session.post(self._url("/prompt"), json=body, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ComfyError(f"POST /prompt failed: {exc}") from exc
        try:
            payload = r.json()
        except ValueError as exc:
            raise ComfyError(f"POST /prompt returned non-JSON ({r.status_code})") from exc
        if r.status_code >= 400:
            node_errors = payload.get("node_errors") or payload.get("error") or payload
            raise ComfyError(f"ComfyUI rejected the prompt: {node_errors}")
        prompt_id = payload.get("prompt_id")
        if not prompt_id:
            raise ComfyError(f"POST /prompt missing prompt_id: {payload}")
        node_errors = payload.get("node_errors") or {}
        if node_errors:
            raise ComfyError(f"ComfyUI node_errors: {node_errors}")
        return str(prompt_id)

    def history(self, prompt_id: str) -> dict[str, Any]:
        data = self.get_json(f"/history/{prompt_id}")
        if not isinstance(data, dict):
            return {}
        return data.get(prompt_id) or data

    def histories(self, max_items: int = 50) -> dict[str, Any]:
        data = self.get_json(f"/history?max_items={max(1, int(max_items))}")
        return data if isinstance(data, dict) else {}

    def wait_history(self, prompt_id: str, timeout_s: float = 600.0, interval_s: float = 0.4) -> dict[str, Any]:
        deadline = time.time() + timeout_s
        last: dict[str, Any] = {}
        while time.time() < deadline:
            last = self.history(prompt_id)
            status = (last.get("status") or {}) if last else {}
            if last.get("outputs"):
                if status.get("completed", True) or "status_str" in status:
                    if status.get("status_str") == "error":
                        raise ComfyError(execution_error_message(status.get("messages") or []))
                    return last
            if status.get("status_str") == "error":
                raise ComfyError(execution_error_message(status.get("messages")))
            time.sleep(interval_s)
        raise ComfyError(f"timed out waiting for prompt {prompt_id}")

    def view(self, image_info: dict[str, Any]) -> bytes:
        params = {
            "filename": image_info.get("filename"),
            "subfolder": image_info.get("subfolder") or "",
            "type": image_info.get("type") or "output",
        }
        try:
            r = self.session.get(self._url("/view"), params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ComfyError(f"/view failed: {exc}") from exc
        if r.status_code >= 400:
            raise ComfyError(f"/view failed ({r.status_code}): {r.text[:200]}")
        return r.content
