import json
import pathlib
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

from content_pipeline.video.config import VideoConfig


# --- 1. 유틸리티 함수 ---
def _download_image(url: str, temp_dir: Path) -> Path:
    """URL로부터 이미지를 다운로드하여 임시 디렉토리에 저장"""
    # 다운로드 요청
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix or ".png"
    # 임시 디렉토리 생성
    temp_dir.mkdir(parents=True, exist_ok=True)
    # 임시 파일 생성
    with tempfile.NamedTemporaryFile(dir=temp_dir, suffix=suffix, delete=False) as tmp:
        tmp.write(response.content)
        return Path(tmp.name)


def _write_metadata(metadata_path: Path, metadata: dict) -> None:
    """메타데이터를 JSON 파일로 저장"""
    # 디렉토리 생성
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    # JSON 파일로 저장
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=True, indent=2), encoding="utf-8")


def _download_audio(url: str, temp_dir: Path) -> Path:
    """temp 디렉토리에 오디오를 다운로드하고 경로 반환"""
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix or ".wav"
    temp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=temp_dir, suffix=suffix, delete=False) as tmp:
        tmp.write(response.content)
        return Path(tmp.name)


def _download_remote_input(
    url: str,
    *,
    remote_dir: str,
    prefix: str,
    default_suffix: str,
) -> str:
    """S3/URL을 ComfyUI 원격 입력 디렉터리로 다운로드하고 파일명 반환"""
    host = os.getenv("COMFY_SSH_HOST", "")
    user = os.getenv("COMFY_SSH_USER", "")
    key_path = os.getenv("COMFY_SSH_KEY", "")
    if not (host and user and key_path and remote_dir):
        raise RuntimeError("COMFY_SSH_HOST/USER/KEY/REMOTE_INPUT_DIR are required for remote download")

    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix or default_suffix
    filename = Path(parsed.path).name or f"{prefix}_{int(time.time())}{suffix}"
    remote_path = f"{remote_dir.rstrip('/')}/{filename}"

    # 원격 호스트에서 직접 다운로드하여 로컬 임시 파일 생성을 방지
    cmd = [
        "ssh",
        "-i",
        key_path,
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        f"{user}@{host}",
        f"mkdir -p {remote_dir} && curl -L --max-time 60 -o {remote_path} '{url}'",
    ]
    subprocess.run(cmd, check=True)
    return filename


def _write_mock_video(output_path: Path, duration_seconds: float | None) -> None:
    """테스트용 가짜(Mock) 비디오 파일을 생성 (OpenCV 사용)"""
    try:
        import cv2
        import numpy as np
    except Exception:
        with open(output_path, "wb") as handle:
            handle.write(b"MOCKVIDEO")
        return

    fps = 24
    duration = max(float(duration_seconds or 2.0), 1.0)
    frame_count = int(fps * duration)
    width, height = 640, 360
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(output_path), fourcc, fps, (width, height))

    if not writer.isOpened():
        with open(output_path, "wb") as handle:
            handle.write(b"MOCKVIDEO")
        return

    for idx in range(frame_count):
        intensity = int(255 * (idx / max(frame_count - 1, 1)))
        frame = np.full((height, width, 3), (intensity, 30, 120), dtype=np.uint8)
        cv2.putText(
            frame,
            f"mock scene {idx+1}",
            (20, height // 2),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        writer.write(frame)
    writer.release()


# --- 2. ComfyUI 영상 생성 클라이언트 클래스 ---
class VideoClient:
    """내부 관리 및 통신 메서드"""
    def __init__(self, config: VideoConfig):
        self.config = config

    def _load_workflow(self) -> dict:
        """ComfyUI JSON 워크플로우 파일을 로드"""
        path = self.config.comfyui_workflow_path

        # 상대 경로인 경우 현재 작업 디렉토리 기준으로 절대 경로 변환
        if path and not path.is_absolute():
            path = (Path.cwd() / path).resolve()

        # 경로가 없거나 파일이 존재하지 않으면 예외 발생
        if not path or not path.exists():
            raise FileNotFoundError(
                f"COMFY_WORKFLOW_PATH is not set or file does not exist: {path}"
            )
        
        # 파일 읽기
        raw = path.read_text(encoding="utf-8")
        # JSON 파싱
        payload = json.loads(raw)
        # prompt를 찾아 반환 
        # - payload가 dict 형태라면 내부에 prompt가 있는지 확인
        if isinstance(payload, dict):
            extra = payload.get("extra")
            if isinstance(extra, dict) and isinstance(extra.get("prompt"), dict):
                return extra["prompt"]
            if isinstance(payload.get("prompt"), dict):
                return payload["prompt"]
        return payload

    def _render_workflow(
        self,
        workflow: dict,
        *,
        prompt: str,
        reference_image_name: str | None,
        reference_audio_name: str | None,
        audio_url: str | None,
        duration_seconds: float | None,
    ) -> dict:
        """워크플로우 내의 플레이스홀더({{prompt}} 등)를 실제 값으로 치환"""
        # 워크플로우 내의 FPS 설정을 찾아 초 단위 길이를 프레임 수로 계산
        def is_negative_prompt(text: str) -> bool:
            lowered = text.lower()
            return any(
                token in lowered
                for token in (
                    "blurry",
                    "out of focus",
                    "low quality",
                    "deformed",
                    "extra limbs",
                    "artifacts",
                    "noise",
                )
            )

        def find_frame_rate(nodes: dict) -> float:
            """
            workflow 노드에서 frame_rate 값을 찾아 반환

            - frame_rate가 직접 숫자로 입력된 경우
            - frame_rate가 다른 노드의 출력값을 참조하는 경우
            - 노드가 FloatConstant / PrimitiveFloat 타입이며 제목이 "Frame Rate"인 경우
            - 위 경우 모두 해당되지 않으면 기본값 24.0 반환
            """
            # 1) 모든 노드를 순회하며 frame_rate 입력값을 찾음
            for node in nodes.values():
                if not isinstance(node, dict):
                    continue
                inputs = node.get("inputs", {})
                if "frame_rate" not in inputs:
                    continue
                frame_rate = inputs.get("frame_rate")

                # 1-1) frame_rate가 숫자라면 바로 반환
                if isinstance(frame_rate, (int, float)):
                    return float(frame_rate)
                
                # 1-2) frame_rate가 [src_id, ...] 형태로 참조되는 경우 처리
                if isinstance(frame_rate, list) and frame_rate:
                    src_id = str(frame_rate[0])
                    src = nodes.get(src_id)

                    # 참조된 노드가 존재하고, 그 노드의 value가 숫자라면 반환
                    if isinstance(src, dict):
                        value = src.get("inputs", {}).get("value")
                        if isinstance(value, (int, float)):
                            return float(value)
                        
            # 2) frame_rate가 직접 입력으로 없을 경우
            # FloatConstant / PrimitiveFloat 노드를 찾아서 "Frame Rate" 메타정보가 있는지 확인
            for node in nodes.values():
                if not isinstance(node, dict):
                    continue
                if node.get("class_type") in ("FloatConstant", "PrimitiveFloat"):
                    meta = node.get("_meta", {})
                    
                    # meta.title에 "Frame Rate"가 포함되어 있으면 해당 노드의 value를 사용
                    if "Frame Rate" in (meta.get("title") or ""):
                        value = node.get("inputs", {}).get("value")
                        if isinstance(value, (int, float)):
                            return float(value)
                        
            # 3) 위에서 찾지 못하면 기본값 24fps 반환
            return 24.0

        fps = find_frame_rate(workflow)

        duration_frames = None
        if duration_seconds:
            duration_frames = max(1, round(float(duration_seconds) * float(fps)))

        def replace_value(value):
            """재귀적으로 딕셔너리/리스트를 탐색하며 문자열 치환"""
            if isinstance(value, str):
                if value.strip() == "{{duration_seconds}}":
                    return duration_frames if duration_frames is not None else value
                return (
                    value.replace("{{prompt}}", prompt)
                    .replace("{{reference_image}}", reference_image_name or "")
                    .replace("{{audio}}", reference_audio_name or "")
                    .replace("{{audio_url}}", audio_url or "")
                    .replace("{{duration_seconds}}", str(duration_seconds or ""))
                )
            if isinstance(value, list):
                return [replace_value(v) for v in value]
            if isinstance(value, dict):
                return {k: replace_value(v) for k, v in value.items()}
            return value

        rendered = {}

        # 워크플로 입력값을 실제 값으로 덮어쓰는 로직
        # - ComfyUI 워크플로우의 노드들에서 prompt, 이미지/오디오 파일명, duration_frames를 주입하는 로직
        for node_id, node in workflow.items():
            if not isinstance(node, dict):
                continue
            rendered[node_id] = {
                "class_type": node.get("class_type"),
                "_meta": node.get("_meta"),
                "inputs": replace_value(node.get("inputs", {})),
            }

            class_type = rendered[node_id]["class_type"]
            inputs = rendered[node_id]["inputs"]

            # 1) 텍스트 프롬프트 주입 (CLIPTextEncode 노드)
            if class_type == "CLIPTextEncode" and isinstance(inputs.get("text"), str):
                if not is_negative_prompt(inputs["text"]):
                    inputs["text"] = prompt
            # 2) 이미지 파일명 주입 (LoadImage 노드)
            if class_type == "LoadImage" and reference_image_name and "image" in inputs:
                inputs["image"] = reference_image_name
            # 3) 오디오 파일명 주입 (LoadAudio 또는 VHS_LoadAudioUpload 노드)
            if class_type in ("LoadAudio", "VHS_LoadAudioUpload") and reference_audio_name and "audio" in inputs:
                inputs["audio"] = reference_audio_name
            # 4) 오디오 URL 주입이 가능한 경우 (audio_url 입력이 있는 노드)
            if reference_audio_name and "audio_url" in inputs:
                inputs["audio_url"] = reference_audio_name

        # 5) duration_frames가 주어졌을 때 프레임 관련 입력값을 모두 갱신
        if duration_frames is not None:
            frame_inputs = {"length", "frames_number", "num_frames", "frames"}
            for node_id, node in rendered.items():
                inputs = node.get("inputs", {})
                for input_name, input_value in list(inputs.items()):
                    if input_name not in frame_inputs:
                        continue
                    # 5-1) 숫자 형태로 직접 입력된 경우
                    if isinstance(input_value, (int, float)):
                        inputs[input_name] = int(duration_frames)
                        # 5-2) 다른 노드의 출력값을 참조하는 경우
                    elif isinstance(input_value, list) and input_value:
                        src_id = str(input_value[0])
                        src = rendered.get(src_id)
                        if src and "inputs" in src and "value" in src["inputs"]:
                            src["inputs"]["value"] = int(duration_frames)
        return rendered

    def _upload_reference_image(self, path: Path) -> str:
        """ComfyUI 서버에 참조 이미지를 업로드"""
        if not self.config.comfyui_base_url:
            raise ValueError("COMFY_COMFYUI_BASE_URL is required for ComfyUI mode")
        url = f"{self.config.comfyui_base_url.rstrip('/')}/upload/image"
        with path.open("rb") as handle:
            files = {"image": (path.name, handle)}
            resp = requests.post(url, files=files, timeout=self.config.request_timeout)
        resp.raise_for_status()
        payload = resp.json()
        return payload.get("name", path.name)

    def _submit_prompt(self, workflow: dict) -> str:
        """ComfyUI 서버에 프롬프트를 업로드"""
        url = f"{self.config.comfyui_base_url.rstrip('/')}/prompt"
        resp = requests.post(url, json={"prompt": workflow}, timeout=self.config.request_timeout)
        if not resp.ok:
            raise RuntimeError(f"ComfyUI /prompt failed: {resp.status_code} {resp.text}")
        payload = resp.json()
        prompt_id = payload.get("prompt_id")
        if not prompt_id:
            raise RuntimeError(f"Missing prompt_id in ComfyUI response: {payload}")
        return prompt_id

    def _upload_reference_audio(self, path: Path) -> str:
        """ComfyUI 서버에 오디오 업로드"""
        if not self.config.comfyui_base_url:
            raise ValueError("COMFY_COMFYUI_BASE_URL is required for ComfyUI mode")
        url = f"{self.config.comfyui_base_url.rstrip('/')}/upload/audio"
        with path.open("rb") as handle:
            files = {"audio": (path.name, handle)}
            resp = requests.post(url, files=files, timeout=self.config.request_timeout)
        # /upload/audio 405: ?? ComfyUI input ??? ??
        if resp.status_code == 405:
            host = os.getenv("COMFY_SSH_HOST", "")
            user = os.getenv("COMFY_SSH_USER", "")
            key_path = os.getenv("COMFY_SSH_KEY", "")
            remote_input = os.getenv("COMFY_REMOTE_INPUT_DIR", "")
            if not (host and user and key_path and remote_input):
                raise RuntimeError("/upload/audio not supported and COMFY_SSH_HOST/USER/KEY/REMOTE_INPUT_DIR are not set")
            remote_target = f"{user}@{host}:{remote_input.rstrip('/')}/{path.name}"
            cmd = ["scp", "-i", key_path, str(path), remote_target]
            subprocess.run(cmd, check=True)
            return path.name
        resp.raise_for_status()
        resp.raise_for_status()
        payload = resp.json()
        return payload.get("name", path.name)


    def _poll_history(self, prompt_id: str) -> dict:
        """작업 완료 여부를 확인하기 위해 History API를 폴링(대기)"""
        url = f"{self.config.comfyui_base_url.rstrip('/')}/history/{prompt_id}"
        deadline = time.time() + self.config.comfyui_max_wait
        while time.time() < deadline:
            resp = requests.get(url, timeout=self.config.request_timeout)
            resp.raise_for_status()
            payload = resp.json()
            if payload and prompt_id in payload and payload[prompt_id].get("outputs"):
                return payload[prompt_id]
            time.sleep(self.config.comfyui_poll_interval)
        raise TimeoutError("ComfyUI history polling timed out")

    def _download_output(self, output_info: dict, output_path: Path) -> None:
        url = f"{self.config.comfyui_base_url.rstrip('/')}/view"
        params = {
            "filename": output_info.get("filename"),
            "subfolder": output_info.get("subfolder", ""),
            "type": output_info.get("type", "output"),
        }
        resp = requests.get(url, params=params, timeout=self.config.request_timeout)
        resp.raise_for_status()
        output_path.write_bytes(resp.content)

    def _select_video_output(self, outputs: dict) -> dict | None:
        for _, node in outputs.items():
            videos = node.get("videos") if isinstance(node, dict) else None
            if videos:
                return videos[0]
            images = node.get("images") if isinstance(node, dict) else None
            if images:
                return images[0]
        return None

    def generate_video(
        self,
        *,
        prompt: str,
        audio_path: str | None = None,
        audio_url: str | None = None,
        reference_image_path: str | None = None,
        reference_image_url: str | None = None,
        output_path: str | None = None,
        duration_seconds: float | None = None,
        model_name: str = "ltx2",                         # ltx2 | wan2.6
        mock_sample_path: str | None = None,
    ) -> dict:
        """
        전체 프로세스 조율
        1. 유효성 검사 및 경로 설정
        2. 이미지 준비 (URL일 경우 다운로드)
        3. 실행 모드 분기 (Mock 모드 vs ComfyUI 모드)
        """
        if not prompt.strip():
            raise ValueError("prompt is required")

        temp_paths: list[Path] = []

        if not output_path:
            filename = f"scene_{int(time.time())}.mp4"
            output_path = str(self.config.output_dir / filename)
        output_path = str(Path(output_path))
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        # 가짜 영상 생성 로직 실행
        if self.config.mode == "mock":
            if mock_sample_path:
                sample_path = Path(mock_sample_path)
                if not sample_path.exists():
                    raise FileNotFoundError(f"mock_sample_path not found: {mock_sample_path}")
                Path(output_path).write_bytes(sample_path.read_bytes())
            else:
                _write_mock_video(Path(output_path), duration_seconds)
        # 진짜 영상 생성 로직 실행
        elif self.config.mode == "comfyui":
            remote_input_dir = os.getenv("COMFY_REMOTE_INPUT_DIR", "").strip()
            use_remote_input = bool(
                remote_input_dir
                and os.getenv("COMFY_SSH_HOST")
                and os.getenv("COMFY_SSH_USER")
                and os.getenv("COMFY_SSH_KEY")
            )

            # (1) 워크플로우 로드
            if not self.config.comfyui_base_url:
                raise ValueError(
                    "COMFY_COMFYUI_BASE_URL is required for ComfyUI mode"
                )
            workflow = self._load_workflow()

            # (2) 이미지 업로드
            reference_image_name = None
            reference_audio_name = None
            if reference_image_path:
                reference_image_name = self._upload_reference_image(Path(reference_image_path))
            elif reference_image_url:
                if use_remote_input:
                    reference_image_name = _download_remote_input(
                        reference_image_url,
                        remote_dir=remote_input_dir,
                        prefix="image",
                        default_suffix=".png",
                    )
                else:
                    temp_path = _download_image(reference_image_url, self.config.temp_dir)
                    temp_paths.append(temp_path)
                    reference_image_name = self._upload_reference_image(temp_path)

            # (3) 음성 업로드
            if audio_path:
                audio_path_obj = Path(audio_path)
                reference_audio_name = self._upload_reference_audio(audio_path_obj)
            elif audio_url:
                if use_remote_input:
                    reference_audio_name = _download_remote_input(
                        audio_url,
                        remote_dir=remote_input_dir,
                        prefix="audio",
                        default_suffix=".wav",
                    )
                else:
                    temp_path = _download_audio(audio_url, self.config.temp_dir)
                    temp_paths.append(temp_path)
                    reference_audio_name = self._upload_reference_audio(temp_path)

            # (4) 프롬프트 치환 및 API 제출
            workflow = self._render_workflow(
                workflow,
                prompt=prompt,
                reference_image_name=reference_image_name,
                reference_audio_name=reference_audio_name,
                audio_url=audio_url,
                duration_seconds=duration_seconds,
            )

            prompt_id = self._submit_prompt(workflow)
            history = self._poll_history(prompt_id)            
            output_info = self._select_video_output(history.get("outputs", {}))

            # (5) 완료 대기(Polling) 및 결과물 다운로드
            if not output_info:
                raise RuntimeError(f"No video outputs found in history: {history.get('outputs')}")
            self._download_output(output_info, Path(output_path))
        else:
            raise NotImplementedError("ComfyUI integration is not implemented yet.")

        # 4. 메타데이터(.json) 파일 작성
        size_bytes = Path(output_path).stat().st_size
        created_at = datetime.now(timezone.utc).isoformat()
        metadata_path = str(Path(output_path).with_suffix(".json"))
        metadata = {
            "model": model_name,
            "prompt": prompt,
            "reference_image_path": reference_image_path,
            "reference_image_url": reference_image_url,
            "audio_path": audio_path,
            "audio_url": audio_url,
            "duration_seconds": duration_seconds,
            "output_path": output_path,
            "size_bytes": size_bytes,
            "created_at": created_at,
        }
        _write_metadata(Path(metadata_path), metadata)

        for temp_path in temp_paths:
            if temp_path.exists():
                temp_path.unlink()

        # 5. 임시 파일 삭제 및 결과 정보 반환
        return {
            "output_path": output_path,
            "metadata_path": metadata_path,
            "size_bytes": size_bytes,
            "created_at": created_at,
            "model": model_name,
            "duration_seconds": duration_seconds,
        }
