import tempfile
from functools import lru_cache
import time
import os
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

from content_pipeline.video.config import load_video_config
from content_pipeline.video.service import VideoService
from content_pipeline.video.state import VideoState
from content_pipeline.db import insert_final_video, save_verification_result, upsert_scene_video
from content_pipeline.video.utils import build_scene_inputs_from_db
from content_pipeline.utils import download_to_temp, parse_json_from_llm

load_dotenv()


@lru_cache(maxsize=1)
def _get_service() -> VideoService:
    config = load_video_config()
    return VideoService(config)


def _build_scene_prompt(state: VideoState, scene_index: int) -> str:
    """
    시나리오 기반 프롬프트 생성 로직
    - 시나리오의 제목, 설명, 씬별 세부 내용을 조합하여 최종 생성용 텍스트 프롬프트 구축
    """
    scenario = state.get("scenario")
    if not scenario or not scenario.scenes:
        return ""
    scene = scenario.scenes[scene_index]
    parts = [scenario.title]                # 기초 프롬프트에 제목 추가
    if scenario.description:
        parts.append(scenario.description)  # 시나리오 전체 설명 추가

    # 씬 고유 정보(순서, 목적, 모션, 코미디 요소, 세부 비트) 조합
    scene_bits = [f"scene {scene.scene_number}"]
    if scene.purpose:
        scene_bits.append(scene.purpose)
    if scene.comedy_beat:
        scene_bits.append(scene.comedy_beat)
    if scene.beats:
        for beat in scene.beats:
            if beat.text:
                scene_bits.append(beat.text)

    # 비트 단위 정보는 ' - '로 연결하고, 전체 문맥은 줄바꿈으로 구분
    parts.append(" - ".join(filter(None, scene_bits)))
    return "\n".join(parts).strip()


def convert_video_prompt_node(prompt: str) -> str:
    """
    LTX 입력 프롬프트 가공 노드
    - 한글 시나리오 → LTX용 영문 I2V 프롬프트로 변환하는 어댑터
    """
    text = (prompt or "").strip()
    if not text:
        return ""

    service = _get_service()
    config = service.config
    client = OpenAI(api_key=config.openai_api_key)

    system_prompt  = f"""
You convert a structured scene JSON into a cinematic video prompt for LTX.

### Rules ###
- High-quality cinematic video, realistic motion, consistent character.
- Start with: "A cinematic scene begins"
- Describe actions step by step in chronological order
- Reflect the scene_type tone (hook = energetic and eye-catching)
- Integrate action, dialogue mood, and visual_description naturally
- Use only ONE character
- Do NOT add any new characters
- Natural body motion, realistic timing
- Specify camera framing and angle
- Describe lighting and color effects
- Translate Korean content into fluent English
- Output ONE paragraph only (no line breaks, no bullet points)

### Format ### 
Input JSON:
{text}

Output:


### Example ### 
Input: 
{
  "action": "양손을 위로 올리며 환호",
  "dialogue": "(신나서) 무야호~!",
  "scene_type": "hook",
  "visual_description": "밝은 조명의 모던한 방, 클로즈업, 화면 중앙에서 카메라를 정면으로 바라보며 양손을 위로 올리는 모습, 주위에 컬러풀한 조명이 번쩍임"
}

Output: 
A cinematic scene begins as a single character stands centered in a brightly lit modern room, then suddenly raises both hands high above their head in an energetic cheer, expressing pure excitement. The character looks directly into the camera with a wide, joyful expression, shouting enthusiastically as their body moves naturally with the gesture. The camera holds a tight close-up framing from the front, keeping the character perfectly centered to maximize impact. Colorful lights flash dynamically around the scene, enhancing the lively hook moment. Lighting is bright and vivid, creating a high-energy, attention-grabbing commercial feel with realistic motion and stable framing.

"""

    response = client.chat.completions.create(
        model=config.openai_model_id,
        messages=[
            {"role": "system", "content": "You are a professional cinematic prompt engineer for video generation models."},
            {"role": "user", "content": system_prompt},
        ],
        temperature=0.3,
        max_tokens=220,
    )

    return response.choices[0].message.content.strip()



def generate_video_node(state: VideoState) -> dict:
    """
    실제 비디오 생성 실행 노드
    - 씬 단위로 반복 생성
    """
    scenario = state.get("scenario")
    if not scenario:
        return {"status": "failed", "error": "scenario is required", "output": None}
    if not scenario.scenes:
        return {"status": "failed", "error": "scenario.scenes is empty", "output": None}

    scene_count = len(scenario.scenes)
    outputs: list[dict] = []
    service = _get_service()
    scene_inputs = state.get("scene_inputs") or []
    if not scene_inputs and scenario.script_id:
        scene_inputs = build_scene_inputs_from_db(
            script_id=scenario.script_id,
            output_dir=service.config.output_dir,
            scene_key_map=state.get("scene_key_map"),
        )

    # 각 씬(Scene)을 하나씩 생성
    for idx in range(scene_count):
        prompt = _build_scene_prompt(state, idx)
        if idx < len(scene_inputs) and isinstance(scene_inputs[idx], dict):
            prompt = scene_inputs[idx].get("prompt") or prompt
        if not prompt:
            return {"status": "failed", "error": f"scene {idx} prompt is empty", "output": None}
        prompt = convert_video_prompt_node(prompt)
        audio_path = state.get("audio_path")
        audio_url = state.get("audio_url")
        if idx < len(scene_inputs) and isinstance(scene_inputs[idx], dict):
            audio_path = scene_inputs[idx].get("audio_path") or audio_path
            audio_url = scene_inputs[idx].get("audio_url") or audio_url
        if not audio_path and not audio_url:
            return {"status": "failed", "error": "audio_path or audio_url is required", "output": None}
        reference_image_path = None
        reference_image_url = None
        duration_seconds = None
        output_path = None
        scene_key = None
        voice_gen_id = None
        image_id = None
        if idx < len(scene_inputs) and isinstance(scene_inputs[idx], dict):
            reference_image_path = scene_inputs[idx].get("reference_image_path")
            reference_image_url = scene_inputs[idx].get("reference_image_url")
            duration_seconds = scene_inputs[idx].get("duration_seconds")
            output_path = scene_inputs[idx].get("output_path")
            scene_key = scene_inputs[idx].get("scene_key")
            voice_gen_id = scene_inputs[idx].get("voice_gen_id")
            image_id = scene_inputs[idx].get("image_id")
        try:
            # VideoService를 통해 비디오 생성 요청
            result = service.generate_video(
                prompt=prompt,
                audio_path=audio_path,
                audio_url=audio_url,
                reference_image_path=reference_image_path,
                reference_image_url=reference_image_url,
                duration_seconds=duration_seconds,
                output_path=output_path,
            )
        except Exception as exc:
            # 생성 실패 시 현재까지 성공한 리스트와 에러 메시지 반환
            return {
                "status": "failed",
                "error": f"scene {idx} generation failed: {exc}",
                "scene_outputs": outputs,
                "output": None,                 # 현재는 씬 단위 영상만 생성하고 최종 합성(output)은 아직 없음
            }
        
        # 성공 시 결과(URL, 경로, 재생시간 등) 저장
        outputs.append(
            {
                "scene_number": scenario.scenes[idx].scene_number,
                "video_url": result.video_url,
                "duration_seconds": result.duration_seconds or 0.0,
                "storage_path": result.storage_path,
                "model": result.model,
            }
        )
        try:
            script_id = scenario.script_id
            if not script_id:
                outputs[-1]["db_error"] = "missing required field: script_id"
                continue
            if not scene_key:
                scene_key = f"{scenario.scenes[idx].scene_type}_{scenario.scenes[idx].scene_number:02d}"
            # 오디오/이미지와의 연계 및 추적을 위해 씬 영상 결과 저장
            scene_video_id = upsert_scene_video(
                script_id=script_id,
                scene_key=scene_key,
                voice_gen_id=voice_gen_id,
                image_id=image_id,
                video_url=result.video_url,
                duration_seconds=result.duration_seconds,
                size_bytes=result.size_bytes,
                generation_model=result.model,
                generation_metadata={
                    "prompt": prompt,
                    "reference_image_path": reference_image_path,
                    "reference_image_url": reference_image_url,
                    "audio_path": audio_path,
                    "audio_url": audio_url,
                },
            )
            outputs[-1]["db_scene_video_id"] = scene_video_id
            # 최종 병합 및 상태 추적을 위해 씬 단위 영상 필드 저장
        except Exception as exc:
            outputs[-1]["db_error"] = str(exc)

    # 모든 씬 생성 완료 시 'ok' 상태와 결과 리스트 반환
    return {"status": "ok", "scene_outputs": outputs, "output": None}


def merge_video_node(state: VideoState) -> dict:
    """
    씬 영상을 병합하는 최종 합성 노드
    - 크로스페이드 적용
    """
    scene_outputs = state.get("scene_outputs") or []
    if not scene_outputs:
        return {"status": "failed", "error": "scene_outputs is empty", "output": None}

    service = _get_service()
    crossfade = float(state.get("crossfade_seconds") or 0.3)
    output_path = state.get("merged_output_path")

    merge_result = service.merge_videos(
        scene_outputs=scene_outputs,
        crossfade_seconds=crossfade,
        output_path=output_path,
    )
    output_path = merge_result["merged_output_path"]
    upload_url = merge_result["merged_video_url"]
    storage_path = merge_result["merged_storage_path"]

    response = {
        "status": "ok",
        "merged_output_path": str(output_path),
        "merged_video_url": upload_url,
        "merged_storage_path": storage_path,
        "output": None,
    }
    try:
        # Insert merged video metadata into videos table when required keys exist.
        company_id = state.get("company_id")
        title = state.get("title") or (state.get("scenario").title if state.get("scenario") else None)
        if not company_id or not title:
            missing = []
            if not company_id:
                missing.append("company_id")
            if not title:
                missing.append("title")
            response["db_error"] = f"missing required fields: {', '.join(missing)}"
            return response
        video_id = insert_final_video(
            ad_id=state.get("ad_id"),
            company_id=company_id,
            account_id=state.get("account_id"),
            title=title,
            description=state.get("description"),
            s3_url=upload_url,
            file_size_bytes=merge_result["size_bytes"],
            duration_seconds=None,
            resolution=None,
            fmt=None,
            status="completed",
            script_id=state.get("scenario").script_id if state.get("scenario") else None,
        )
        response["db_video_id"] = video_id
    except Exception as exc:
        response["db_error"] = str(exc)
    return response



def verify_video_node(state: VideoState) -> dict:
    """
    영상 물리 법칙 검증 노드 - Gemini 2.5 Pro 사용
    - 생성된 영상의 물리적/해부학적 오류를 자동 검증
    - 검증 대상: 해부학적 오류, 물리 법칙 위반, 불가능한 동작, 부자연스러운 움직임
    - 점수 기준: ≥60점(사용자 제시), <60점(재생성, 최대 3회)
    - 사용자 피드백 무관, 생성 직후 자동 실행
    """
    video_url = (state.get("merged_video_url") or "").strip()
    retry_count = state.get("retry_count", 0)

    # 필수 입력값 확인
    if not video_url:
        return {"status": "failed", "error": "merged_video_url is required"}

    try:
        from google import genai
        from google.genai import types
        import time

        api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or os.getenv("NANO_BANANA_API_KEY")
        if not api_key:
            return {"status": "failed", "error": "GOOGLE_API_KEY, GEMINI_API_KEY, or NANO_BANANA_API_KEY is required"}
        
        client = genai.Client(api_key=api_key)
        model_name = "gemini-2.5-pro"

        # 비디오 파일 업로드
        uploaded = client.files.upload(file=video_url)
        
        # 파일이 ACTIVE 상태가 될 때까지 대기
        max_wait = 60
        wait_interval = 2
        elapsed = 0
        
        while uploaded.state.name != "ACTIVE":
            if elapsed >= max_wait:
                return {"status": "failed", "error": f"File upload timeout after {max_wait}s"}
            time.sleep(wait_interval)
            elapsed += wait_interval
            uploaded = client.files.get(name=uploaded.name)

        prompt = """다음 영상에서 **물리적/해부학적 오류**를 찾아주세요.

중요: 영상의 품질(해상도, 프레임 수)이 아니라 **내용의 오류**만 평가하세요!

검증 대상 (오류만 찾기):
1. 해부학적 오류: 손가락 6개, 팔 3개, 관절이 이상한 방향으로 꺾임 등
2. 물리 법칙 위반: 음료를 코로 마심, 물체가 공중에 떠있음, 중력 무시 등
3. 불가능한 동작: 사람이 할 수 없는 자세나 움직임
4. 부자연스러운 상호작용: 물체를 잡지 않고 들고 있는 것처럼 보임 등

채점 기준 및 예시:
- 0-20점: 심각한 오류 (예: 음료를 코로 마심, 손가락 7개, 팔이 3개)
- 21-40점: 명확한 오류 (예: 물체가 손에 닿지 않는데 들고 있음, 관절이 반대로 꺾임)
- 41-60점: 눈에 띄는 부자연스러움 (예: 움직임이 매우 어색함, 물리 법칙 약간 위반)
- 61-80점: 약간의 이상함 (예: 손 위치가 약간 어색함)
- 81-100점: 거의 완벽하거나 완벽함

주의사항:
- 영상이 정지 이미지로 구성되어 있거나 프레임이 적은 것은 감점 대상이 아닙니다!
- 영상 품질, 해상도, 부드러움은 평가하지 마세요!
- 오직 **내용의 물리적/해부학적 오류**만 찾으세요!

영상을 프레임별로 자세히 분석하여 오류를 찾아주세요.

응답 형식 (JSON):
{"score": 0-100 정수, "analysis": "발견된 구체적인 오류 설명 (오류가 없으면 '오류 없음')"}
"""

        response = client.models.generate_content(
            model=model_name,
            contents=[
                uploaded,
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json"
            ),
        )

        # JSON 응답 파싱
        import json
        result_text = response.text or "{}"
        verification_result = json.loads(result_text)
        score = verification_result.get("score", 0)
        analysis = verification_result.get("analysis", "")

        # 점수 기준에 따른 결정
        if score >= 60:
            decision = "present_to_user"
            message = f"AI 분석 점수: {score}점. 확인해주세요."
        else:
            if retry_count >= 3:
                decision = "present_to_user"
                message = f"재생성 한도 초과. AI 분석 점수: {score}점. 이대로 진행하시겠습니까?"
            else:
                decision = "auto_retry"
                message = f"물리적 오류 발견 (점수: {score}점). 자동으로 재생성합니다."

        return {
            "status": "ok",
            "verification_result": verification_result,
            "decision": decision,
            "message": message,
            "score": score,
            "analysis": analysis,
            "retry_count": retry_count,
        }

    except Exception as exc:
        return {"status": "failed", "error": str(exc)}
        return {"status": "failed", "error": str(exc)}
