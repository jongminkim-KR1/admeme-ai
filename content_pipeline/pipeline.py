"""
Content Pipeline using LangGraph Functional API.

팀원 시나리오 코드(scenario_agent.py)를 수정 없이 연결하고,
기존 voice/image 모듈을 task로 래핑하여 orchestrate.
"""
import base64
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from langchain_openai import ChatOpenAI
from langgraph.func import entrypoint, task
from pydantic import BaseModel, Field

# 팀원 시나리오 코드 import (상대 import 해결)
_scenario_path = Path(__file__).parent / "scenario"
if str(_scenario_path) not in sys.path:
    sys.path.insert(0, str(_scenario_path))

from content_pipeline.voice.nodes import design_voice_node, generate_voice_node, _get_service as get_voice_service
from content_pipeline.voice.state import get_initial_state as get_voice_state
from content_pipeline.voice.config import load_voice_config
from content_pipeline.image.nodes import generate_character_image_node, generate_scene_image_node
from content_pipeline.video.config import load_video_config
from content_pipeline.video.nodes import convert_video_prompt_node
from content_pipeline.video.service import VideoService
from content_pipeline.scenario.prompts.generate_scenario_templates import GENERATE_SCENARIO_TEMPLATE_V4
from content_pipeline.scenario.prompts.review_scenario_templates import REVIEW_SCENARIO_TEMPLATE_V1
from content_pipeline.scenario.prompts.regenerate_scenario_templates import REGENERATE_SCENARIO_TEMPLATE_V3
from content_pipeline.scenario.prompts.meme_example_templates import MEME_EXAMPLE_TEMPLATE_V1


# Voice Design용 샘플 텍스트 (ElevenLabs 요구사항: 100자 이상) 
# -> 이걸 사용자에게 들려줘서 검수받음.
VOICE_DESIGN_SAMPLE_TEXT = """안녕하세요, 저는 활기차고 밝은 캐릭터입니다. 오늘도 좋은 하루 보내세요!
여러분과 함께하는 이 시간이 정말 즐겁습니다. 매일매일 새로운 이야기를 들려드릴게요.
앞으로도 많은 응원 부탁드립니다. 감사합니다!"""


# === character_style 분리를 위한 스키마 ===


class CharacterStyleSplit(BaseModel):
    """character_style을 이미지용/음성용으로 분리한 결과."""
    character_prompt: str = Field(
        description="Gemini 이미지 생성용 서술형 프롬프트 (영어, 스타일/조명/분위기 포함)"
    )
    voice_description: str = Field(
        description="ElevenLabs 음성 생성용 프롬프트 (영어, 나이/음색/속도/감정 포함)"
    )


SPLIT_CHARACTER_STYLE_PROMPT = """사용자가 입력한 캐릭터 스타일을 이미지 생성용과 음성 생성용 프롬프트로 변환해주세요.

## 입력
{character_style}

## 출력 규칙

### character_prompt (Gemini 이미지 생성용)
**형식:** 서술형 문장 (키워드 나열 금지)
**필수 포함 요소:**
- 피사체: 나이, 성별, 외모 특징
- 스타일: 입력에서 추론 (귀여운→illustration, 사실적→photorealistic 등)
- 조명: 조명 방향과 분위기
- 구도: 프레이밍 (full body shot 고정)
- 분위기: 전체적인 무드

**예시 1:**
입력: "20대 여성, 밝은 분위기"
출력: "A cheerful young woman in her early 20s with bright eyes and a warm smile. She has a friendly, approachable appearance with soft facial features. The lighting is soft and even, creating a welcoming atmosphere. Photorealistic style with natural skin texture."

**예시 2:**
입력: "귀여운 캐릭터, 애교 있는 말투"
출력: "An adorable young character with big expressive eyes and a cute, playful expression. Illustration style with soft pastel colors and clean line art. The lighting is bright and cheerful, creating a warm, friendly atmosphere."

### voice_description (ElevenLabs 음성 생성용)
**형식:** 자연어 서술
**필수 포함 요소:**
- 나이대: "in their 20s", "middle-aged" 등
- 성별 (또는 음색 특성)
- 음색(timbre): warm, smooth, gravelly, crisp 등
- 말하기 속도(pacing): speaks slowly, conversational pace 등
- 감정/성격: energetic, calm, professional 등

**예시:**
입력: "20대 여성, 밝은 분위기"
출력: "A young woman in her early 20s with a bright, warm voice. She speaks at a natural conversational pace with an energetic and friendly tone. Her voice has a smooth, clear timbre that sounds welcoming and approachable."

## 주의사항
- 입력에 없는 정보는 자연스럽게 추론하여 채워주세요
- character_prompt는 반드시 영어로 작성
- voice_description은 반드시 영어로 작성 (ElevenLabs API 최적화)
- 둘 다 비어있으면 안 됨"""


def split_character_style(character_style: str) -> dict:
    """
    character_style을 이미지용/음성용 프롬프트로 분리 (LLM 사용).

    Args:
        character_style: 사용자 입력 캐릭터 스타일 (예: "젊은 20대 남성, 밝은 표정, 활기찬 목소리")

    Returns:
        {
            "character_prompt": "A cheerful young man in his early 20s with bright eyes...",
            "voice_description": "A young man in his early 20s with an energetic, warm voice..."
        }
    """
    if not character_style or not character_style.strip():
        return {
            "character_prompt": "A friendly young adult with bright eyes and a warm, welcoming smile. The lighting is soft and even, creating a cheerful atmosphere. Photorealistic style with natural features.",
            "voice_description": "A young adult with a bright, friendly voice. They speak at a natural conversational pace with a warm, welcoming tone. Their voice has a smooth, clear timbre.",
        }

    llm = ChatOpenAI(temperature=0, model="gpt-4o-mini")
    structured_llm = llm.with_structured_output(CharacterStyleSplit)

    prompt = SPLIT_CHARACTER_STYLE_PROMPT.format(character_style=character_style)
    result = structured_llm.invoke(prompt)

    return {
        "character_prompt": result.character_prompt,
        "voice_description": result.voice_description,
    }


def _save_voice_sample(audio_base64: str, voice_name: str) -> str:
    """
    Base64 인코딩된 샘플 음성을 디코딩하여 storage에 저장.

    Args:
        audio_base64: Base64 인코딩된 오디오 데이터
        voice_name: 보이스 이름 (파일명에 사용)

    Returns:
        저장된 샘플 음성의 URL
    """
    config = load_voice_config()
    service = get_voice_service()

    audio_bytes = base64.b64decode(audio_base64)

    config.temp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=config.temp_dir, suffix=".mp3", delete=False
    ) as tmp:
        tmp.write(audio_bytes)
        temp_path = Path(tmp.name)

    try:
        timestamp = int(time.time())
        key = f"voice_samples/{voice_name}_{timestamp}.mp3"

        result = service.storage.upload_file(
            temp_path,
            key=key,
            metadata={"voice_name": voice_name, "type": "sample"},
        )
        return result.url
    finally:
        if temp_path.exists():
            temp_path.unlink()


def convert_to_scenes(scenario) -> list[dict]:
    """
    팀원 Scenario (scene1~scene4 구조) → scenes[] 리스트로 변환.

    Args:
        scenario: Scenario Pydantic 모델 (scene1, scene2, scene3, scene4)

    Returns:
        scenes: 4개 씬 딕셔너리 리스트
    """
    scenes = []

    # scene1 (hook), scene2 (body), scene3 (body), scene4 (close)
    scene_attrs = ["scene1", "scene2", "scene3", "scene4"]

    for i, attr in enumerate(scene_attrs, start=1):
        scene = getattr(scenario, attr)
        scenes.append({
            "scene_key": f"scene_{i}",
            "scene_number": i,
            "structure_type": scene.scene_type.value if hasattr(scene.scene_type, 'value') else scene.scene_type,
            "dialogue": scene.dialogue,
            "scenario_prompt": scene.visual_description,
            "duration": scene.duration_seconds,
            "emotion": scene.emotion,
            "action": scene.action,
        })

    return scenes


@task
def generate_scenario_task(ad_id: int, meme_id: int) -> dict:
    """시나리오 생성 (팀원 코드 호출)."""
    from scenario_agent import run_scenario_agent

    result = run_scenario_agent(
        ad_id=ad_id,
        generate_template=GENERATE_SCENARIO_TEMPLATE_V4,
        review_template=REVIEW_SCENARIO_TEMPLATE_V1,
        regenerate_template=REGENERATE_SCENARIO_TEMPLATE_V3,
        meme_example_template=MEME_EXAMPLE_TEMPLATE_V1,
        used_templates=["GENERATE_V4", "REVIEW_V1", "REGENERATE_V3", "MEME_EXAMPLE_V1"],
    )

    if result["status"] == "failed":
        raise Exception(result.get("error", "Scenario generation failed"))

    scenario = result["scenario"]
    company = result.get("company_data", {})
    meme = result.get("meme_data", {})

    return {
        "scenes": convert_to_scenes(scenario),
        "title": scenario.title,
        "total_duration": scenario.total_duration,
        "meme_name": meme.get("meme_name", "Unknown"),
        "company_data": company,
        "meme_data": meme,
        "script_id": result.get("script_id"),
    }


@task
def design_voice_task(
    voice_name: str,
    voice_description: str,
    sample_text: str = None,
) -> dict:
    """Voice Design만 수행 (검수용 샘플 음성 생성)."""
    text = sample_text or VOICE_DESIGN_SAMPLE_TEXT

    result = design_voice_node({
        "text": text,
        "voice_name": voice_name,
        "voice_description": voice_description,
    })

    if result.get("status") == "failed":
        return {"status": "failed", "error": result.get("error")}

    return {
        "status": "ok",
        "voice_id": result.get("voice_id"),
    }


@task
def generate_tts_task(text: str, voice_id: str) -> dict:
    """TTS 생성 (voice_id 필수)."""
    if not voice_id:
        return {"status": "failed", "error": "voice_id is required"}

    result = generate_voice_node({
        "text": text,
        "voice_id": voice_id,
    })

    if result.get("status") == "failed":
        return {"status": "failed", "error": result.get("error")}

    return {
        "status": "ok",
        "audio_url": result.get("audio_url"),
        "duration_seconds": result.get("duration_seconds"),
    }


@task
def generate_character_image_task(prompt: str, aspect_ratio: str = "9:16") -> dict:
    """캐릭터 이미지 생성."""
    result = generate_character_image_node({
        "character_prompt": prompt,
        "aspect_ratio": aspect_ratio,
    })

    if result.get("status") != "ok":
        return {"status": "failed", "error": result.get("error")}

    return {
        "status": "ok",
        "image_url": result.get("character_image_url"),
        "image_path": result.get("character_image_path"),
    }


@task
def generate_scene_image_task(
    scenario_prompt: str,
    character_image_url: str,
    product_image_url: str,
    aspect_ratio: str = "9:16",
) -> dict:
    """씬 이미지 생성."""
    result = generate_scene_image_node({
        "scenario_prompt": scenario_prompt,
        "character_image_url": character_image_url,
        "product_image_url": product_image_url,
        "aspect_ratio": aspect_ratio,
    })

    if result.get("status") != "ok":
        return {"status": "failed", "error": result.get("error")}

    return {
        "status": "ok",
        "image_url": result.get("image_url"),
        "image_path": result.get("output_path"),
    }


@task
def generate_video_task(
    scenes: list[dict],
    scene_assets: list[dict],
    character_image_url: str = None,
    character_image_path: str = None,
) -> dict:
    """씬별 영상 생성 + 병합."""
    config = load_video_config()
    service = VideoService(config)
    scene_videos = []

    for i, (scene, asset) in enumerate(zip(scenes, scene_assets)):
        prompt = scene.get("scenario_prompt", "")
        audio_url = asset.get("audio_url")
        audio_path = asset.get("audio_path")
        duration = asset.get("duration_seconds")

        if not prompt or (not audio_url and not audio_path):
            continue

        prompt = convert_video_prompt_node(prompt)

        try:
            result = service.generate_video(
                prompt=prompt,
                audio_url=audio_url,
                audio_path=audio_path,
                reference_image_url=character_image_url if i == 0 else None,
                reference_image_path=character_image_path if i == 0 else None,
                duration_seconds=duration,
            )
            scene_videos.append({
                "scene_number": i + 1,
                "video_url": result.video_url,
                "storage_path": result.storage_path,
                "duration_seconds": result.duration_seconds,
            })
        except Exception as e:
            return {"status": "failed", "error": f"Scene {i+1} failed: {e}"}

    if not scene_videos:
        return {"status": "failed", "error": "No scenes generated"}

    scene_paths = [Path(v["storage_path"]) for v in scene_videos]
    output_path = config.output_dir / f"merged_{int(time.time())}.mp4"

    try:
        service._merge_scene_videos(scene_paths, output_path, crossfade_seconds=0.3)
    except Exception as e:
        return {"status": "failed", "error": f"Merge failed: {e}"}

    upload = service.storage.upload_file(output_path, key=output_path.name, metadata={})

    return {
        "status": "ok",
        "video_url": upload.url,
        "video_path": str(output_path),
        "scene_videos": scene_videos,
    }


@entrypoint()
def run_content_pipeline(
    ad_id: int,
    meme_id: int,
    voice_id: str,
    character_image_url: str = None,
    character_image_path: str = None,
    product_images: list[str] = None,
) -> dict:
    """
    전체 콘텐츠 파이프라인 (Functional API).

    검수 워크플로우에서 캐릭터/보이스 승인 후 호출됨.
    - voice_id: 필수 (Voice Design 검수 후 받은 ID)
    - character_image_url/path: 캐릭터 이미지 검수 후 받은 URL 또는 경로

    Args:
        ad_id: 광고 요청 ID
        meme_id: 밈 ID
        voice_id: 승인된 보이스 ID (필수)
        character_image_url: 승인된 캐릭터 이미지 URL
        character_image_path: 승인된 캐릭터 이미지 경로
        product_images: 제품 이미지 URL 리스트

    Returns:
        파이프라인 결과 (scenes, scene_assets, ...)
    """
    # 1. 시나리오 생성
    scenario_result = generate_scenario_task(ad_id, meme_id).result()
    scenes = scenario_result["scenes"]

    # 2. TTS 생성 (각 scene별)
    scene_assets = []

    for scene in scenes:
        dialogue = scene.get("dialogue", "")
        if not dialogue:
            scene_assets.append({"scene_key": scene["scene_key"]})
            continue

        tts_result = generate_tts_task(
            text=dialogue,
            voice_id=voice_id,
        ).result()

        asset = {"scene_key": scene["scene_key"]}

        if tts_result.get("status") == "ok":
            asset["audio_url"] = tts_result.get("audio_url")
            asset["duration_seconds"] = tts_result.get("duration_seconds")

        scene_assets.append(asset)

    # 3. 씬 이미지 생성 (첫 씬만, 캐릭터와 제품 이미지 있을 때)
    if character_image_url and product_images:
        img_result = generate_scene_image_task(
            scenario_prompt=scenes[0].get("scenario_prompt", ""),
            character_image_url=character_image_url,
            product_image_url=product_images[0],
        ).result()

        if img_result.get("status") == "ok":
            scene_assets[0]["image_url"] = img_result.get("image_url")

    # 4. Video 생성
    video_result = generate_video_task(
        scenes=scenes,
        scene_assets=scene_assets,
        character_image_url=character_image_url,
        character_image_path=character_image_path,
    ).result()

    return {
        "status": "completed",
        "title": scenario_result.get("title"),
        "meme_name": scenario_result.get("meme_name"),
        "scenes": scenes,
        "scene_assets": scene_assets,
        "total_duration": scenario_result.get("total_duration"),
        "script_id": scenario_result.get("script_id"),
        "character_image_url": character_image_url,
        "voice_id": voice_id,
        "video_url": video_result.get("video_url"),
        "video_path": video_result.get("video_path"),
        "scene_videos": video_result.get("scene_videos"),
    }


# === 단계별 실행 함수 (검수 워크플로우용) ===
# @task는 @entrypoint 내에서만 작동하므로, 직접 내부 로직 호출


def run_scenario_step(ad_id: int, meme_id: int = None) -> dict:
    """시나리오만 생성 (검수용). meme_id는 DB에서 ad_id로 조회."""
    from scenario_agent import run_scenario_agent

    result = run_scenario_agent(
        ad_id=ad_id,
        generate_template=GENERATE_SCENARIO_TEMPLATE_V4,
        review_template=REVIEW_SCENARIO_TEMPLATE_V1,
        regenerate_template=REGENERATE_SCENARIO_TEMPLATE_V3,
        meme_example_template=MEME_EXAMPLE_TEMPLATE_V1,
        used_templates=["GENERATE_V4", "REVIEW_V1", "REGENERATE_V3", "MEME_EXAMPLE_V1"],
    )

    if result["status"] == "failed":
        return {"status": "failed", "error": result.get("error")}

    scenario = result["scenario"]
    company = result.get("company_data", {})
    meme = result.get("meme_data", {})

    return {
        "status": "ok",
        "scenes": convert_to_scenes(scenario),
        "title": scenario.title,
        "total_duration": scenario.total_duration,
        "meme_name": meme.get("meme_name", "Unknown"),
        "script_id": result.get("script_id"),
    }


def run_character_step(
    prompt: str,
    aspect_ratio: str = "9:16",
    # DB 저장용 (optional)
    character_id: int = None,
    script_id: int = None,
) -> dict:
    """캐릭터 이미지만 생성 (검수용)."""
    result = generate_character_image_node({
        "character_prompt": prompt,
        "aspect_ratio": aspect_ratio,
        "character_id": character_id,
        "script_id": script_id,
    })

    if result.get("status") != "ok":
        return {"status": "failed", "error": result.get("error")}

    return {
        "status": "ok",
        "image_url": result.get("character_image_url"),
        "image_path": result.get("character_image_path"),
        "db_image_id": result.get("db_image_id"),
    }


def run_voice_design_step(
    voice_name: str,
    voice_description: str,
    sample_text: str = None,
    # DB 저장용 (optional)
    character_id: int = None,
    scene_key: str = None,
) -> dict:
    """
    Voice Design 수행 후 샘플 음성 저장 (검수용).

    1. design_voice 호출 → 샘플 음성 미리보기 생성
    2. 샘플 음성을 storage에 저장
    3. create_voice 호출 → voice_id 발급

    Returns:
        {
            "status": "ok",
            "voice_id": "...",
            "voice_sample_url": "..."  # 검수용 샘플 음성 URL
        }
    """
    text = sample_text or VOICE_DESIGN_SAMPLE_TEXT

    if not voice_name or not voice_name.strip():
        return {"status": "failed", "error": "voice_name is required"}
    if not voice_description or not voice_description.strip():
        return {"status": "failed", "error": "voice_description is required"}

    max_retries = 2
    for attempt in range(max_retries + 1):
        try:
            service = get_voice_service()

            # 1. Voice Design 호출 (샘플 음성 미리보기 생성)
            design_response = service.design_voice(
                voice_description=voice_description,
                text=text,
            )

            if not design_response.previews:
                return {"status": "failed", "error": "No voice previews generated"}

            # 2. 첫 번째 미리보기의 샘플 음성 저장
            preview = design_response.previews[0]
            voice_sample_url = _save_voice_sample(
                audio_base64=preview.audio_base_64,
                voice_name=voice_name,
            )

            # 3. Voice 생성 및 등록 (voice_id 발급)
            create_response = service.create_voice(
                voice_name=voice_name,
                voice_description=voice_description,
                generated_voice_id=preview.generated_voice_id,
            )

            # 4. DB 저장 (character_id가 있으면)
            if character_id and create_response.voice_id:
                from content_pipeline.db import update_elevenlabs_voice_id
                update_elevenlabs_voice_id(character_id, create_response.voice_id)

            return {
                "status": "ok",
                "voice_id": create_response.voice_id,
                "voice_sample_url": voice_sample_url,
            }
        except Exception as e:
            if attempt < max_retries and "timed out" in str(e).lower():
                time.sleep(2 ** attempt)
                continue
            return {"status": "failed", "error": str(e)}


def run_tts_step(
    text: str,
    voice_id: str,
    # DB 저장용 (optional)
    character_id: int = None,
    script_id: int = None,
    scene_key: str = None,
) -> dict:
    """TTS 생성 (voice_id 필수)."""
    if not voice_id:
        return {"status": "failed", "error": "voice_id is required"}

    result = generate_voice_node({
        "text": text,
        "voice_id": voice_id,
        "character_id": character_id,
        "script_id": script_id,
        "scene_key": scene_key,
    })

    if result.get("status") == "failed":
        return {"status": "failed", "error": result.get("error")}

    return {
        "status": "ok",
        "audio_url": result.get("audio_url"),
        "duration_seconds": result.get("duration_seconds"),
        "db_voice_gen_id": result.get("db_voice_gen_id"),
    }


def run_scene_image_step(
    scenario_prompt: str,
    character_image_url: str = None,
    character_image_path: str = None,
    product_image_url: str = None,
    product_image_path: str = None,
    # DB 저장용 (optional)
    script_id: int = None,
    scene_key: str = None,
) -> dict:
    """씬 이미지만 생성 (검수용). URL 또는 path 중 하나 필요."""
    result = generate_scene_image_node({
        "scenario_prompt": scenario_prompt,
        "character_image_url": character_image_url,
        "character_image_path": character_image_path,
        "product_image_url": product_image_url,
        "product_image_path": product_image_path,
        "aspect_ratio": "9:16",
        "script_id": script_id,
        "scene_key": scene_key,
    })

    if result.get("status") != "ok":
        return {"status": "failed", "error": result.get("error")}

    return {
        "status": "ok",
        "image_url": result.get("image_url"),
        "image_path": result.get("output_path"),
        "db_image_id": result.get("db_image_id"),
    }


def run_video_step(
    scenes: list[dict],
    scene_assets: list[dict],
    character_image_url: str = None,
    character_image_path: str = None,
    # DB 저장용 (optional)
    script_id: int = None,
    company_id: int = None,
    ad_id: int = None,
    title: str = None,
) -> dict:
    """영상 생성 (검수용). 씬별 영상 생성 후 병합."""
    config = load_video_config()
    service = VideoService(config)
    scene_videos = []

    for i, (scene, asset) in enumerate(zip(scenes, scene_assets)):
        prompt = scene.get("scenario_prompt", "")
        audio_url = asset.get("audio_url")
        audio_path = asset.get("audio_path")
        duration = asset.get("duration_seconds")

        if not prompt or (not audio_url and not audio_path):
            continue

        prompt = convert_video_prompt_node(prompt)

        try:
            result = service.generate_video(
                prompt=prompt,
                audio_url=audio_url,
                audio_path=audio_path,
                reference_image_url=character_image_url if i == 0 else None,
                reference_image_path=character_image_path if i == 0 else None,
                duration_seconds=duration,
            )
            scene_videos.append({
                "scene_number": i + 1,
                "video_url": result.video_url,
                "storage_path": result.storage_path,
                "duration_seconds": result.duration_seconds,
            })
        except Exception as e:
            return {"status": "failed", "error": f"Scene {i+1} failed: {e}"}

    if not scene_videos:
        return {"status": "failed", "error": "No scenes generated"}

    scene_paths = [Path(v["storage_path"]) for v in scene_videos]
    output_path = config.output_dir / f"merged_{int(time.time())}.mp4"

    try:
        service._merge_scene_videos(scene_paths, output_path, crossfade_seconds=0.3)
    except Exception as e:
        return {"status": "failed", "error": f"Merge failed: {e}"}

    upload = service.storage.upload_file(output_path, key=output_path.name, metadata={})

    # DB 저장 (company_id가 있으면)
    db_video_id = None
    if company_id:
        from content_pipeline.db import insert_final_video
        total_duration = sum(v.get("duration_seconds", 0) for v in scene_videos)
        db_video_id = insert_final_video(
            company_id=company_id,
            title=title or "Generated Video",
            s3_url=upload.url,
            script_id=script_id,
            ad_id=ad_id,
            duration_seconds=int(total_duration) if total_duration else None,
            status="completed",
        )

    return {
        "status": "ok",
        "video_url": upload.url,
        "video_path": str(output_path),
        "scene_videos": scene_videos,
        "db_video_id": db_video_id,
    }


# === 1단계: 캐릭터 + 음성 동시 생성 ===


def run_asset_generation_step(
    character_style: str,
    voice_name: str,
    aspect_ratio: str = "9:16",
) -> dict:
    """
    캐릭터 이미지 + 음성 디자인 동시 생성 (1단계 검수용).

    1. character_style 분리 (LLM)
    2. 캐릭터 이미지 생성 (병렬)
    3. 음성 디자인 생성 (병렬)
    4. 결과 통합 반환

    Args:
        character_style: 사용자 입력 캐릭터 스타일 (예: "젊은 20대 남성, 활기찬 목소리")
        voice_name: 보이스 이름 (ElevenLabs에 등록될 이름)
        aspect_ratio: 이미지 비율 (기본 9:16 세로형)

    Returns:
        {
            "status": "ok",
            "character_image_url": "...",
            "character_image_path": "...",
            "voice_id": "...",
            "voice_sample_url": "...",
        }
    """
    # 1. character_style 분리
    try:
        split = split_character_style(character_style)
        character_prompt = split["character_prompt"]
        voice_description = split["voice_description"]
    except Exception as e:
        return {"status": "failed", "error": f"character_style 분리 실패: {e}"}

    # 2. 캐릭터 이미지 + 음성 디자인 병렬 생성
    results = {}
    errors = []

    def generate_character():
        return run_character_step(character_prompt, aspect_ratio)

    def generate_voice():
        return run_voice_design_step(voice_name, voice_description)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = {
            executor.submit(generate_character): "character",
            executor.submit(generate_voice): "voice",
        }

        for future in as_completed(futures):
            task_name = futures[future]
            try:
                result = future.result()
                results[task_name] = result
                if result.get("status") == "failed":
                    errors.append(f"{task_name}: {result.get('error')}")
            except Exception as e:
                errors.append(f"{task_name}: {e}")

    if errors:
        return {"status": "failed", "error": "; ".join(errors)}

    character_result = results.get("character", {})
    voice_result = results.get("voice", {})

    return {
        "status": "ok",
        "character_image_url": character_result.get("image_url"),
        "character_image_path": character_result.get("image_path"),
        "voice_id": voice_result.get("voice_id"),
        "voice_sample_url": voice_result.get("voice_sample_url"),
        "character_prompt": character_prompt,
        "voice_description": voice_description,
    }


# === 2단계: 시나리오 → TTS → 영상 통합 생성 ===


def run_content_generation_step(
    ad_id: int,
    meme_id: int,
    voice_id: str,
    character_image_url: str = None,
    character_image_path: str = None,
    product_image_url: str = None,
) -> dict:
    """
    검수 완료된 asset으로 콘텐츠 생성 (2단계).

    1. 시나리오 생성
    2. TTS 생성 (씬별)
    3. 영상 생성 (씬별) + 병합

    Args:
        ad_id: 광고 요청 ID
        meme_id: 밈 ID
        voice_id: 승인된 보이스 ID (필수)
        character_image_url: 승인된 캐릭터 이미지 URL
        character_image_path: 승인된 캐릭터 이미지 경로
        product_image_url: 제품 이미지 URL

    Returns:
        {
            "status": "ok",
            "scenes": [...],
            "scene_assets": [...],
            "video_url": "...",
            "video_path": "...",
            "title": "...",
            "meme_name": "...",
            "script_id": ...,
        }
    """
    if not voice_id:
        return {"status": "failed", "error": "voice_id is required"}

    # 1. 시나리오 생성
    scenario_result = run_scenario_step(ad_id, meme_id)
    if scenario_result.get("status") == "failed":
        return scenario_result

    scenes = scenario_result["scenes"]

    # 2. TTS 생성 (씬별)
    scene_assets = []
    for scene in scenes:
        dialogue = scene.get("dialogue", "")
        asset = {"scene_key": scene["scene_key"]}

        if dialogue:
            tts_result = run_tts_step(text=dialogue, voice_id=voice_id)
            if tts_result.get("status") == "ok":
                asset["audio_url"] = tts_result.get("audio_url")
                asset["duration_seconds"] = tts_result.get("duration_seconds")

        scene_assets.append(asset)

    # 3. 영상 생성 + 병합
    video_result = run_video_step(
        scenes=scenes,
        scene_assets=scene_assets,
        character_image_url=character_image_url,
        character_image_path=character_image_path,
    )

    if video_result.get("status") == "failed":
        return video_result

    return {
        "status": "ok",
        "scenes": scenes,
        "scene_assets": scene_assets,
        "video_url": video_result.get("video_url"),
        "video_path": video_result.get("video_path"),
        "scene_videos": video_result.get("scene_videos"),
        "title": scenario_result.get("title"),
        "meme_name": scenario_result.get("meme_name"),
        "total_duration": scenario_result.get("total_duration"),
        "script_id": scenario_result.get("script_id"),
    }


# === 피드백 기반 재생성 함수 ===


def run_scenario_regenerate_step(ad_id: int) -> dict:
    """
    피드백 기반 시나리오 재생성 (DB에 저장된 human_feedback 사용).

    사전 조건:
        - Backend에서 scenario_scripts.review_result에 human_feedback 저장 완료
        - review_result.feedback_type == "human_feedback"

    Args:
        ad_id: 광고 요청 ID

    Returns:
        {
            "status": "ok",
            "script_id": 새로 생성된 script_id,
            "scenes": 재생성된 씬 리스트,
            "title": 시나리오 제목,
            ...
        }
    """
    from content_pipeline.scenario.scenario_database import (
        get_db_connection, load_company_data, load_meme_data,
        save_scenario_to_db,
    )
    from content_pipeline.scenario.scenario_schemas import Scenario
    from content_pipeline.scenario.scenario_nodes import regenerate_scenario_node
    from psycopg2.extras import RealDictCursor

    try:
        # 1. 가장 최근 시나리오 + human_feedback 로드
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            cur.execute("""
                SELECT script_id, title, scenes, total_duration, meme_id, review_result
                FROM scenario_scripts
                WHERE ad_id = %s
                ORDER BY created_at DESC, script_id DESC
                LIMIT 1
            """, (ad_id,))
            row = cur.fetchone()
        finally:
            cur.close()
            conn.close()

        if not row:
            return {"status": "failed", "error": f"ad_id={ad_id}의 시나리오를 찾을 수 없음"}

        previous_scenario = Scenario(**row["scenes"])
        review_result = row.get("review_result") or {}

        # 2. company/meme 데이터 로드
        company_data = load_company_data(ad_id)
        meme_id = company_data.pop("meme_id", row["meme_id"])
        meme_data = load_meme_data(meme_id, MEME_EXAMPLE_TEMPLATE_V1)

        # 3. 재생성 노드에 전달할 state 구성
        state = {
            "ad_id": ad_id,
            "meme_id": meme_id,
            "company_data": company_data,
            "meme_data": meme_data,
            "scenario": previous_scenario,
            "generation_type": "human_v1",
            "review_result": review_result,
            "retry_count": 0,
            "human_retry_count": 0,
            "script_id": row["script_id"],
            "generate_template": GENERATE_SCENARIO_TEMPLATE_V4,
            "review_template": REVIEW_SCENARIO_TEMPLATE_V1,
            "regenerate_template": REGENERATE_SCENARIO_TEMPLATE_V3,
            "meme_example_template": MEME_EXAMPLE_TEMPLATE_V1,
            "used_templates": [],
            "error": None,
            "status": "reviewed",
        }

        # 4. 재생성 실행
        state = regenerate_scenario_node(state)
        if state["status"] == "failed":
            return {"status": "failed", "error": state.get("error")}

        # 5. 새 시나리오 DB 저장
        new_scenario = state["scenario"]
        script_id = save_scenario_to_db(
            scenario=new_scenario.model_dump(),
            ad_id=ad_id,
            meme_id=meme_id,
            generation_type=state["generation_type"],
        )

        scenes = convert_to_scenes(new_scenario)

        return {
            "status": "ok",
            "script_id": script_id,
            "scenes": scenes,
            "title": new_scenario.title,
            "description": new_scenario.description,
            "total_duration": new_scenario.total_duration,
            "meme_id": meme_id,
        }

    except Exception as e:
        return {"status": "failed", "error": str(e)}


def run_image_regeneration_step(
    modification_request: str,
    original_image_url: str,
    *,
    script_id: int = None,
    scene_number: int = None,
    scene_key: str = None,
    character_id: int = None,
    scenario_prompt: str = None,
    character_image_path: str = None,
    character_image_url: str = None,
    product_image_path: str = None,
    product_image_url: str = None,
    aspect_ratio: str = "9:16",
    output_dir: str = None,
    output_path: str = None,
) -> dict:
    """이미지 재생성 + GPT-5 검수 + 자동 재시도."""
    from content_pipeline.image.runner import run_image_regeneration_with_verification

    return run_image_regeneration_with_verification(
        modification_request=modification_request,
        original_image_url=original_image_url,
        script_id=script_id,
        scene_number=scene_number,
        scene_key=scene_key,
        character_id=character_id,
        scenario_prompt=scenario_prompt,
        character_image_path=character_image_path,
        character_image_url=character_image_url,
        product_image_path=product_image_path,
        product_image_url=product_image_url,
        aspect_ratio=aspect_ratio,
        output_dir=output_dir,
        output_path=output_path,
    )


def run_video_regeneration_step(
    modification_request: str,
    original_video_url: str,
    *,
    scenes_path: str = None,
    script_id: int = None,
    title: str = "Regenerated Video",
    description: str = "",
    company_id: int = 0,
    ad_id: int = None,
    account_id: int = None,
    use_db_prompts: bool = True,
    crossfade: float = 0.3,
    merged_output_path: str = None,
) -> dict:
    """영상 재생성 + Gemini 검수 + 자동 재시도."""
    from content_pipeline.video.runner import run_video_regeneration_with_verification

    return run_video_regeneration_with_verification(
        modification_request=modification_request,
        original_video_url=original_video_url,
        scenes_path=scenes_path,
        script_id=script_id,
        title=title,
        description=description,
        company_id=company_id,
        ad_id=ad_id,
        account_id=account_id,
        use_db_prompts=use_db_prompts,
        crossfade=crossfade,
        merged_output_path=merged_output_path,
    )


def run_content_regenerate_step(
    ad_id: int,
    voice_id: str,
    character_image_url: str = None,
    character_image_path: str = None,
    product_image_url: str = None,
) -> dict:
    """
    피드백 기반 콘텐츠 재생성 (시나리오 + TTS + 영상).

    사전 조건:
        - Backend에서 scenario_scripts.review_result에 human_feedback 저장 완료

    Args:
        ad_id: 광고 요청 ID
        voice_id: 승인된 보이스 ID (1단계에서 받은 것)
        character_image_url: 승인된 캐릭터 이미지 URL
        character_image_path: 승인된 캐릭터 이미지 경로
        product_image_url: 제품 이미지 URL

    Returns:
        {
            "status": "ok",
            "scenes": [...],
            "scene_assets": [...],
            "video_url": "...",
            "script_id": ...,
        }
    """
    if not voice_id:
        return {"status": "failed", "error": "voice_id is required"}

    # 1. 시나리오 재생성
    scenario_result = run_scenario_regenerate_step(ad_id)
    if scenario_result.get("status") == "failed":
        return scenario_result

    scenes = scenario_result["scenes"]

    # 2. TTS 재생성 (씬별)
    scene_assets = []
    for scene in scenes:
        dialogue = scene.get("dialogue", "")
        asset = {"scene_key": scene["scene_key"]}

        if dialogue:
            tts_result = run_tts_step(text=dialogue, voice_id=voice_id)
            if tts_result.get("status") == "ok":
                asset["audio_url"] = tts_result.get("audio_url")
                asset["duration_seconds"] = tts_result.get("duration_seconds")

        scene_assets.append(asset)

    # 3. 영상 재생성 + 병합
    video_result = run_video_step(
        scenes=scenes,
        scene_assets=scene_assets,
        character_image_url=character_image_url,
        character_image_path=character_image_path,
    )

    if video_result.get("status") == "failed":
        return video_result

    return {
        "status": "ok",
        "scenes": scenes,
        "scene_assets": scene_assets,
        "video_url": video_result.get("video_url"),
        "video_path": video_result.get("video_path"),
        "scene_videos": video_result.get("scene_videos"),
        "title": scenario_result.get("title"),
        "meme_name": scenario_result.get("meme_name"),
        "total_duration": scenario_result.get("total_duration"),
        "script_id": scenario_result.get("script_id"),
    }
