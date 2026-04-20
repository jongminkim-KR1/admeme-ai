import hashlib
from functools import lru_cache
from openai import OpenAI

from content_pipeline.voice.config import load_voice_config
from content_pipeline.db import (
    load_elevenlabs_voice_id,
    update_elevenlabs_voice_id,
    upsert_voice_generation,
)
from content_pipeline.voice.service import VoiceService, VoiceSettings
from content_pipeline.voice.state import VoiceState


@lru_cache(maxsize=1)
def _get_service() -> VoiceService:
    config = load_voice_config()
    return VoiceService(config)


def _build_settings(settings_data: dict | None) -> VoiceSettings:
    """
    튜닝 파라미터가 많고 재사용성이 높아 VoiceSettings 타입을 사용하며,
    외부 입력은 dict 형태로 전달되므로 dict → VoiceSettings 변환 로직이 필요
    """
    if not settings_data:
        return VoiceSettings()
    allowed = VoiceSettings.__dataclass_fields__.keys()
    filtered = {k: v for k, v in settings_data.items() if k in allowed}
    return VoiceSettings(**filtered)


def design_voice_node(state: VoiceState) -> dict:
    """
    새로운 음성 디자인 및 생성 노드
    - 사용자가 입력한 설명과 텍스트를 바탕으로 음성 디자인을 생성하고 음성을 생성
    - 필수 입력값: text, voice_name, voice_description
    - 반환값: 생성된 voice_id
    """
    text = (state.get("text") or "").strip()
    design_text = (state.get("design_text") or "").strip() or text
    voice_name = (state.get("voice_name") or "").strip()
    voice_description = (state.get("voice_description") or "").strip()
    preview_index = state.get("preview_index", 0)
    ttv_model_id = (state.get("ttv_model_id") or "").strip() or None

    # 필수 입력값 확인
    if not text:
        return {"status": "failed", "error": "text is required"}
    if not voice_name:
        return {"status": "failed", "error": "voice_name is required"}
    if not voice_description:
        return {"status": "failed", "error": "voice_description is required"}

    # 보이스 디자인 및 생성 시도
    try:
        service = _get_service()
        voice_id = service.design_and_create_voice(
            voice_name=voice_name,
            voice_description=voice_description,
            text=design_text,
            preview_index=preview_index,
            model_id=ttv_model_id,
        )
        response = {"voice_id": voice_id}
        try:
            character_id = state.get("character_id")
            scene_key = state.get("scene_key")
            scene_number = state.get("scene_number")
            if not scene_key and scene_number is not None:
                scene_key = f"scene_{scene_number:02d}"
            if not character_id or not scene_key:
                missing = []
                if not character_id:
                    missing.append("character_id")
                if not scene_key:
                    missing.append("scene_key")
                response["db_error"] = f"missing required fields: {', '.join(missing)}"
                return response
            if character_id:
                update_elevenlabs_voice_id(character_id, voice_id)
            text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
            voice_gen_id = upsert_voice_generation(
                character_id=character_id,
                script_id=state.get("script_id"),
                scene_key=scene_key,
                text_content=text,
                text_hash=text_hash,
                audio_url=None,
                duration_seconds=None,
                size_bytes=None,
                settings={
                    "voice_id": voice_id,
                    "voice_name": voice_name,
                    "voice_description": voice_description,
                    "preview_index": preview_index,
                    "model_id": service.config.elevenlabs_ttv_model_id,
                },
            )
            response["db_voice_gen_id"] = voice_gen_id
        except Exception as exc:
            response["db_error"] = str(exc)
        return response
    except Exception as exc:
        return {"status": "failed", "error": str(exc)}


def generate_voice_node(state: VoiceState) -> dict:
    """
    기존 음성으로부터 음성 생성 노드
    - 사용자가 입력한 텍스트와 기존 voice_id를 바탕으로 최종 음성 파일을 생성 및 저장
    - 필수 입력값: text, voice_id
    - 반환값: 생성된 오디오 파일의 URL 및 메타데이터
    """
    text = (state.get("text") or "").strip()
    voice_id = (state.get("voice_id") or "").strip()
    if not voice_id:
        character_id = state.get("character_id")
        if character_id:
            voice_id = load_elevenlabs_voice_id(character_id)
    user_id = (state.get("user_id") or "").strip() or None
    settings = _build_settings(state.get("settings"))

    # 필수 입력값 확인
    if not text:
        return {"status": "failed", "error": "text is required"}
    if not voice_id:
        return {"status": "failed", "error": "voice_id is required"}

    # 음성 생성 시도
    try:
        service = _get_service()
        result = service.generate_voice(
            text=text,
            voice_id=voice_id,
            user_id=user_id,
            settings=settings,
        )
        # 로컬 스토리지 모드에서 실행 시 로컬 경로를 대체 URL로 사용
        audio_url = result.audio_url or result.storage_path
        response = {
            "status": "ok",
            "audio_url": audio_url,
            "storage_path": result.storage_path,
            "duration_seconds": result.duration_seconds,
            "size_bytes": result.size_bytes,
            "created_at": result.created_at,
            "text_hash": result.text_hash,
        }
        try:
            character_id = state.get("character_id")
            scene_key = state.get("scene_key")
            scene_number = state.get("scene_number")
            if not scene_key and scene_number is not None:
                scene_key = f"scene_{scene_number:02d}"
            script_id = state.get("script_id")
            if not character_id or not scene_key:
                missing = []
                if not character_id:
                    missing.append("character_id")
                if not scene_key:
                    missing.append("scene_key")
                response["db_error"] = f"missing required fields: {', '.join(missing)}"
                return response
            # 추적 가능성을 위해 음성 생성 상세 정보 저장
            voice_gen_id = upsert_voice_generation(
                character_id=character_id,
                script_id=script_id,
                scene_key=scene_key,
                text_content=text,
                text_hash=result.text_hash,
                audio_url=audio_url,
                duration_seconds=result.duration_seconds,
                size_bytes=result.size_bytes,
                settings=settings.__dict__,
            )
            response["db_voice_gen_id"] = voice_gen_id
            if not script_id:
                return response
        except Exception as exc:
            response["db_error"] = str(exc)
        return response
    except Exception as exc:
        return {"status": "failed", "error": str(exc)}

def convert_to_tts_node(dialogue: str) -> str:
    """
    (감정) 대사 → [tag] 대사 변환
    
    Example:
        >>> convert_to_tts_prompt("(기쁨) 오늘 날씨가 정말 좋네!")
        "[excited] 오늘 날씨가 정말 좋네!"
    """
    text = (dialogue or "").strip()
    if not text:
        return ""

    service = _get_service()
    config = service.config
    client = OpenAI(api_key=config.openai_api_key)

    prompt = f"""다음 대사를 ElevenLabs v3 형식으로 변환하세요.

규칙:
- (감정) 제거하고 영어 태그로 변환
- 대사 내용은 절대 변경 금지
- 한 줄로만 출력

예시:
입력: (기쁨) 오늘 날씨가 정말 좋네!
출력: [excited] 오늘 날씨가 정말 좋네!

입력: (슬픔) 이제 정말 끝인가봐...
출력: [sad] 이제 정말 끝인가봐...

입력: {dialogue}
출력:"""
    
    response = client.chat.completions.create(
        model=config.openai_model_id,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
        max_tokens=200
    )
    
    return response.choices[0].message.content.strip().split('\n')[0]


# scenario: dict  # 또는 ScenarioOutput - 시나리오 데이터
# total_duration: float  # 시나리오의 총 길이 (초)
# bgm_asset_id: int  # DB 저장 후 반환되는 asset_id
# state에 추가해야 되는 것들.
def generate_bgm_node(state: VoiceState) -> dict:
    """elevenlabs의 뮤직 생성 모델에 들어갈 프롬프트를 생성하는 노드"""
    import json
    import tempfile
    from pathlib import Path
    from datetime import datetime, timezone
    from langchain_openai import ChatOpenAI
    from elevenlabs.client import ElevenLabs
    from content_pipeline.voice.prompts.generate_music_prompt import GENERATE_MUSIC_PROMPT_TEMPLATE_V2
    from content_pipeline.db import upsert_scene_assets

    service = _get_service()
    config = service.config

    # 1. 시나리오 확인
    scenario = state.get("scenario")
    if not scenario:
        return {"status": "failed", "error": "scenario is required"}
    
    # 2. Pydantic 모델을 dict로 변환 후 JSON 문자열로
    if hasattr(scenario, 'model_dump'):
        scenario_json = json.dumps(scenario.model_dump(), ensure_ascii=False, indent=2)
    else:
        scenario_json = json.dumps(scenario, ensure_ascii=False, indent=2)

    # 3. 프롬프트 생성
    prompt = GENERATE_MUSIC_PROMPT_TEMPLATE_V2.format(scenario_json=scenario_json)

    # 4. LLM 호출해서 음악 프롬프트 생성
    llm = ChatOpenAI(temperature=0.7, model=config.openai_model_id, openai_api_key=config.openai_api_key)
    music_prompt_response = llm.invoke(prompt)
    music_prompt = music_prompt_response.content.strip()

    # 5. 음악 길이 계산 (총 duration을 ms단위로.)
    music_length_ms = int(state["total_duration"] * 1000)

    try:
        # 6. ElevenLabs Music API 호출
        elevenlabs = ElevenLabs(
            api_key=config.elevenlabs_music_api_key
        )
        track = elevenlabs.music.compose(
            prompt=music_prompt, 
            music_length_ms=music_length_ms
        )

        # 7. 임시 파일로 저장
        config.temp_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=config.temp_dir, 
            suffix=".mp3", 
            delete=False
        ) as tmp:
            for chunk in track:
                tmp.write(chunk)
            temp_path = Path(tmp.name)

        # 8. 메타데이터 생성
        script_id = state.get("script_id")
        created_at = datetime.now(timezone.utc).isoformat()
        metadata = {
            "type": "bgm",
            "script_id": script_id or "unknown",
            "music_prompt": music_prompt,
            "duration_ms": music_length_ms,
        }

        # 9. S3 또는 로컬 스토리지에 업로드 (config에 따라 자동 선택)
        key = f"bgm/{script_id}/{created_at.replace(':', '')}.mp3"
        storage_result = service.storage.upload_file(
            temp_path, 
            key=key, 
            metadata=metadata
        )

        # 10. 임시 파일 삭제
        if temp_path.exists():
            temp_path.unlink()

        # 11. DB에 저장 (scene_assets 테이블)
        try:
            asset_id = upsert_scene_assets(
                script_id=script_id,
                scene_key="bgm",  # BGM 전용 특수 키
                audio_url=storage_result.url,
                audio_duration_seconds=music_length_ms / 1000,
                audio_storage_path=storage_result.storage_path,
                character_image_url=None,
                character_image_storage_path=None,
                scene_video_url=None,
                scene_video_storage_path=None,
                scene_video_duration=None,
                generation_model="elevenlabs_music",
                generation_cost=None,
            )
            return {
                "status": "ok",
                "bgm_asset_id": asset_id,
            }
        except Exception as db_exc:
            return {
                "status": "failed", 
                "error": f"DB save failed: {str(db_exc)}"
            }

    except Exception as exc:
        return {"status": "failed", "error": f"BGM generation failed: {str(exc)}"}

