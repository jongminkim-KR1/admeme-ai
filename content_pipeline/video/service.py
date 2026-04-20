import json
import os
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from content_pipeline.video.client import VideoClient
from content_pipeline.video.config import VideoConfig
from content_pipeline.video.storage import LocalStorageBackend, S3StorageBackend, VideoStorageBackend


@dataclass(frozen=True)
class VideoNodeOutput:
    video_url: str
    storage_path: str
    duration_seconds: float | None
    size_bytes: int
    created_at: str
    model: str


class VideoService:
    """
    영상 생성 및 관리 서비스
    1. 씬별 영상 생성
    2. 통합 관리
    """
    def __init__(self, config: VideoConfig):
        self.config = config
        self.client = VideoClient(config)
        self.storage = self._build_storage_backend(config)

    def generate_video(
        self,
        *,
        prompt: str,
        audio_path: str | None = None,
        audio_url: str | None = None,
        reference_image_path: str | None = None,
        reference_image_url: str | None = None,
        duration_seconds: float | None = None,
        output_path: str | None = None,
        mock_sample_path: str | None = None,
    ) -> VideoNodeOutput:
        """
        1. 씬별 영상 생성
        - 씬 이미지+씬 음성+프롬프트를 기반으로 영상을 생성하고 저장
        - 반환값: 생성된 영상과 메타데이터 경로
        """
        # 영상 생성 API 호출
        result = self.client.generate_video(
            prompt=prompt,
            audio_path=audio_path,
            audio_url=audio_url,
            reference_image_path=reference_image_path,
            reference_image_url=reference_image_url,
            output_path=output_path,
            duration_seconds=duration_seconds,
            mock_sample_path=mock_sample_path,
        )
        return self._upload_result(result)

    def _upload_result(self, result: dict) -> VideoNodeOutput:
        """
        2. 통합 관리
        영상 생성 결과를 스토리지에 업로드하고, 업로드된 영상/메타데이터 정보를 반환
        - 로컬에 생성된 영상 및 메타데이터 파일 로드
        - 스토리지 업로드용 key 생성
        - 영상 파일 업로드
        - 메타데이터에 스토리지 정보 및 접근 URL 반영
        - 업데이트된 메타데이터 파일 업로드
        - 최종 결과 반환        
        """
        # 메타데이터 및 파일 경로
        metadata_path = Path(result["metadata_path"])
        video_path = Path(result["output_path"])
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

        # output_dir 기준 상대 경로를 스토리지 key로 사용
        # (output_dir 외부에 있을 경우 파일명만 사용)
        try:
            relative_key = video_path.relative_to(self.config.output_dir).as_posix()
        except ValueError:
            relative_key = video_path.name

        # 스토리지 prefix 정리 (앞/뒤 슬래시 제거)
        key = self._build_storage_key(kind="scene", relative_key=relative_key)
        # 파일 업로드
        upload = self.storage.upload_file(video_path, key=key, metadata=metadata)

        # 업로드 결과를 메타데이터에 반영
        metadata.update(
            {
                "storage_backend": self.config.storage.backend,
                "video_url": upload.url,
                "storage_path": upload.storage_path,
            }
        )

        # 로컬 메타데이터 파일 갱신
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=True, indent=2), encoding="utf-8")
        # 노드 출력용 결과 객체 반환
        return VideoNodeOutput(
            video_url=upload.url,
            storage_path=upload.storage_path,
            duration_seconds=metadata.get("duration_seconds"),
            size_bytes=upload.size_bytes,
            created_at=upload.created_at,
            model=metadata.get("model", ""),
        )

    def merge_videos(
        self,
        *,
        scene_outputs: list[dict],
        crossfade_seconds: float,
        output_path: str | None,
    ) -> dict:
        # 로컬 또는 원격에서 씬을 병합한 뒤 최종 결과물을 업로드
        if not scene_outputs:
            raise ValueError("scene_outputs is empty")

        use_remote_merge = os.getenv("COMFY_REMOTE_MERGE", "0") == "1"
        output_path_obj = Path(
            output_path
            or self.config.output_dir / f"merged_{int(time.time())}.mp4"
        )

        scene_paths: list[Path] = []
        scene_urls: list[str] = []
        for item in scene_outputs:
            if not isinstance(item, dict):
                raise ValueError("scene output is invalid")
            storage_path = item.get("storage_path")
            video_url = item.get("video_url")
            if use_remote_merge:
                source_url = video_url or storage_path
                if not source_url:
                    raise ValueError("scene output missing video_url")
                scene_urls.append(str(source_url))
            else:
                if not storage_path:
                    raise ValueError("scene output missing storage_path")
                if "://" in str(storage_path):
                    raise ValueError(f"non-local path not supported: {storage_path}")
                scene_paths.append(Path(storage_path))

        # 병합 모드에 따라 소스들을 수집
        if use_remote_merge:    # 1: 원격 merge
            self._remote_merge_scene_videos(scene_urls, output_path_obj, crossfade_seconds)
        else:                   # 0: 로컬 merge
            self._merge_scene_videos(scene_paths, output_path_obj, crossfade_seconds)

        try:
            relative_key = output_path_obj.relative_to(self.config.output_dir).as_posix()
        except ValueError:
            relative_key = output_path_obj.name
        key = self._build_storage_key(kind="final", relative_key=relative_key)
        metadata = {
            "kind": "merged_video",
            "crossfade_seconds": crossfade_seconds,
            "source_paths": [str(p) for p in (scene_paths or scene_urls)],
            "created_at": time.time(),
        }
        upload = self.storage.upload_file(output_path_obj, key=key, metadata=metadata)
        return {
            "merged_output_path": output_path_obj,
            "merged_video_url": upload.url,
            "merged_storage_path": upload.storage_path,
            "size_bytes": upload.size_bytes,
        }

    def _require_tool(self, name: str) -> str:
        path = shutil.which(name)
        if not path:
            raise RuntimeError(f"Required tool not found in PATH: {name}")
        return path

    def _ffprobe_duration(self, ffprobe: str, path: Path) -> float:
        cmd = [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
        result = subprocess.run(cmd, check=True, capture_output=True, text=True)
        return float(result.stdout.strip())

    def _merge_scene_videos(
        self,
        scene_paths: list[Path],
        output_path: Path,
        crossfade_seconds: float,
    ) -> None:
        # 로컬 ffmpeg 기반 크로스페이드 병합
        if not scene_paths:
            raise ValueError("scene_paths is empty")

        ffmpeg = self._require_tool("ffmpeg")
        ffprobe = self._require_tool("ffprobe")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        work_path = output_path.with_suffix(".work.mp4")
        shutil.copyfile(scene_paths[0], work_path)

        for next_path in scene_paths[1:]:
            duration = self._ffprobe_duration(ffprobe, work_path)
            offset = max(0.0, round(duration - crossfade_seconds, 3))
            cmd = [
                ffmpeg,
                "-y",
                "-i",
                str(work_path),
                "-i",
                str(next_path),
                "-filter_complex",
                (
                    f"[0:v][1:v]xfade=transition=fade:duration={crossfade_seconds}:offset={offset}[v];"
                    f"[0:a][1:a]acrossfade=d={crossfade_seconds}[a]"
                ),
                "-map",
                "[v]",
                "-map",
                "[a]",
                str(work_path.with_suffix(".tmp.mp4")),
            ]
            subprocess.run(cmd, check=True)
            work_path.with_suffix(".tmp.mp4").replace(work_path)

        work_path.replace(output_path)

    def _remote_merge_scene_videos(
        self,
        scene_urls: list[str],
        output_path: Path,
        crossfade_seconds: float,
    ) -> None:
        # ComfyUI 서버에서 SSH를 통한 원격 병합
        if not scene_urls:
            raise ValueError("scene_urls is empty")

        host = os.getenv("COMFY_SSH_HOST", "")
        user = os.getenv("COMFY_SSH_USER", "")
        key_path = os.getenv("COMFY_SSH_KEY", "")
        remote_dir = os.getenv("COMFY_REMOTE_MERGE_DIR", "") or os.getenv("COMFY_REMOTE_INPUT_DIR", "")
        if not (host and user and key_path and remote_dir):
            raise RuntimeError("COMFY_SSH_HOST/USER/KEY and COMFY_REMOTE_MERGE_DIR are required for remote merge")

        remote_dir = remote_dir.rstrip("/")
        remote_output = f"{remote_dir}/{output_path.name}"
        remote_work = f"{remote_dir}/merge_work.mp4"

        download_lines = []
        input_files = []
        for idx, url in enumerate(scene_urls, start=1):
            remote_file = f"{remote_dir}/scene_{idx:02d}.mp4"
            download_lines.append(
                f"curl -L --max-time 120 -o {shlex.quote(remote_file)} {shlex.quote(url)}"
            )
            input_files.append(remote_file)

        files_array = " ".join(shlex.quote(p) for p in input_files)
        merge_script = "\n".join(
            [
                "set -e",
                f"mkdir -p {shlex.quote(remote_dir)}",
                *download_lines,
                f"files=({files_array})",
                f"work={shlex.quote(remote_work)}",
                "cp \"${files[0]}\" \"$work\"",
                f"crossfade={crossfade_seconds}",
                "if [ ${#files[@]} -gt 1 ]; then",
                "  for next_file in \"${files[@]:1}\"; do",
                "    duration=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 \"$work\")",
                "    offset=$(awk -v d=\"$duration\" -v c=\"$crossfade\" 'BEGIN{v=d-c; if(v<0)v=0; printf \"%.3f\", v}')",
                "    ffmpeg -y -i \"$work\" -i \"$next_file\" "
                " -filter_complex \"[0:v][1:v]xfade=transition=fade:duration=$crossfade:offset=$offset[v];"
                "[0:a][1:a]acrossfade=d=$crossfade[a]\" "
                " -map \"[v]\" -map \"[a]\" \"${work}.tmp\"",
                "    mv \"${work}.tmp\" \"$work\"",
                "  done",
                "fi",
                f"mv {shlex.quote(remote_work)} {shlex.quote(remote_output)}",
            ]
        )

        remote_cmd = "bash -lc " + shlex.quote(merge_script)

        subprocess.run(
            [
                "ssh",
                "-i",
                key_path,
                "-o",
                "ConnectTimeout=10",
                f"{user}@{host}",
                remote_cmd,
            ],
            check=True,
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "scp",
                "-i",
                key_path,
                f"{user}@{host}:{remote_output}",
                str(output_path),
            ],
            check=True,
        )

    
    def _build_storage_key(self, *, kind: str, relative_key: str) -> str:
        prefix = self.config.storage.prefix.strip("/")
        if kind == "scene":
            key = f"scene_videos/{Path(relative_key).name}"
        elif kind == "final":
            key = f"videos/{relative_key}"
        else:
            key = relative_key
        return f"{prefix}/{key}" if prefix else key

    def _build_storage_backend(self, config: VideoConfig) -> VideoStorageBackend:
        """저장소 백엔드 생성"""
        backend = config.storage.backend.lower()
        if backend == "s3":
            return S3StorageBackend(
                bucket=config.storage.s3_bucket,
                region=config.storage.s3_region,
                public_base_url=config.storage.public_base_url,
            )
        return LocalStorageBackend(
            base_dir=config.storage.base_dir,
            public_base_url=config.storage.public_base_url,
        )
