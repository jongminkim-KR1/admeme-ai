import hashlib
import os
from urllib.parse import urlparse
from typing import Any

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json

load_dotenv()


def get_db_connection():
    """
    PostgreSQL DB 연결 생성
    
    Returns:
        psycopg2 connection 객체
    """
    return psycopg2.connect(
        host=os.getenv("DB_HOST"),
        port=os.getenv("DB_PORT"),
        database=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
    )


def test_db_connection() -> tuple[str, str, str]:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_user, now()")
            db_name, db_user, now = cur.fetchone()
            return str(db_name), str(db_user), str(now)
    finally:
        conn.close()


def load_scenario_prompts(script_id: int, *, prompt_kind: str = "visual") -> list[str]:
    # scenario_scripts.scenes에서 씬별 프롬프트 후보를 추출
    # - scene1~N 또는 scenes[] 형태 모두 지원
    # - prompt_kind: visual(이미지용) / action(영상용)
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT scenes FROM scenario_scripts WHERE script_id = %s",
                (script_id,),
            )
            row = cur.fetchone()
            scenes = row[0] if row else None
    finally:
        conn.close()

    scenes_list = _normalize_scenes_payload(scenes)

    prompts: list[str] = []
    for scene in scenes_list:
        if not isinstance(scene, dict):
            prompts.append("")
            continue
        if prompt_kind == "action":
            prompt = scene.get("action") or scene.get("scene_motion_prompt") or ""
        else:
            prompt = scene.get("visual_description") or scene.get("scene_motion_prompt") or ""
        if not prompt:
            parts = []
            if prompt_kind == "action":
                parts.extend([scene.get("emotion") or "", scene.get("purpose") or ""])
            else:
                parts.extend([scene.get("action") or "", scene.get("emotion") or ""])
            prompt = " ".join([p for p in parts if p]).strip()
        if not prompt:
            beat_texts = []
            for beat in scene.get("beats", []) or []:
                if isinstance(beat, dict) and beat.get("text"):
                    beat_texts.append(beat["text"])
            prompt = " ".join(beat_texts).strip()
        prompts.append(str(prompt).strip())
    return prompts


def load_scene_prompt(script_id: int, scene_index: int) -> str:
    # 특정 씬 인덱스의 프롬프트를 안전하게 반환
    # - 범위를 벗어나면 빈 문자열 반환
    prompts = load_scenario_prompts(script_id)
    if 0 <= scene_index < len(prompts):
        return prompts[scene_index]
    return ""


def load_character_prompt(character_id: int) -> str:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT image_prompt
                FROM company_characters
                WHERE character_id = %s
                """,
                (character_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()

    if not row:
        return ""
    return str(row[0]).strip() if row[0] else ""


def load_voice_description(character_id: int) -> str:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT voice_design_prompt
                FROM company_characters
                WHERE character_id = %s
                """,
                (character_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return ""
    return str(row[0]).strip() if row[0] else ""


def load_elevenlabs_voice_id(character_id: int) -> str:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT elevenlabs_voice_id
                FROM company_characters
                WHERE character_id = %s
                """,
                (character_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return ""
    return str(row[0]).strip() if row[0] else ""


def load_character_image_url(character_id: int) -> str:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT image_url
                FROM company_characters
                WHERE character_id = %s
                """,
                (character_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return ""
    return _maybe_presign_s3_url(str(row[0]).strip()) if row[0] else ""


def load_ad_request_item_images(ad_id: int) -> list[str]:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT item_images
                FROM ad_requests
                WHERE ad_id = %s
                """,
                (ad_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        return []
    if isinstance(row[0], list):
        items = [_maybe_presign_s3_url(str(item)) for item in row[0] if item]
        # placeholder.com? ??? ?? ???, ???? ?? ??
        items = [i for i in items if "placeholder.com" not in i] + [i for i in items if "placeholder.com" in i]
        return items
    return [_maybe_presign_s3_url(str(row[0]))]


def _maybe_presign_s3_url(url: str) -> str:
    bucket, key, region = _parse_s3_location(url)
    if not bucket or not key:
        return url
    try:
        import boto3
    except Exception:
        return url
    expires = int(os.getenv("NANO_BANANA_S3_PRESIGN_EXPIRES", "3600") or "3600")
    client = boto3.client("s3", region_name=region or None)
    return client.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=expires,
    )


def _parse_s3_location(url: str) -> tuple[str | None, str | None, str | None]:
    if url.startswith("s3://"):
        parsed = urlparse(url)
        bucket = parsed.netloc
        key = parsed.path.lstrip("/")
        return bucket or None, key or None, os.getenv("NANO_BANANA_S3_REGION") or None

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return None, None, None
    host = parsed.netloc
    path = parsed.path.lstrip("/")
    if not host:
        return None, None, None

    if host.endswith(".amazonaws.com"):
        parts = host.split(".")
        if len(parts) >= 4 and parts[1] == "s3":
            bucket = parts[0]
            region = parts[2] if parts[2] != "amazonaws" else None
            return bucket or None, path or None, region or os.getenv("NANO_BANANA_S3_REGION") or None
        if parts[0] == "s3":
            # path-style: s3.amazonaws.com/bucket/key or s3.<region>.amazonaws.com/bucket/key
            if len(parts) >= 4:
                region = parts[1]
            else:
                region = None
            if "/" in path:
                bucket, key = path.split("/", 1)
                return bucket or None, key or None, region or os.getenv("NANO_BANANA_S3_REGION") or None
    return None, None, None


def load_latest_script_id_by_ad_id(ad_id: int) -> int | None:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT script_id
                FROM scenario_scripts
                WHERE ad_id = %s
                ORDER BY created_at DESC, script_id DESC
                LIMIT 1
                """,
                (ad_id,),
            )
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def update_elevenlabs_voice_id(character_id: int, voice_id: str) -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            UPDATE company_characters
            SET elevenlabs_voice_id = %s,
                updated_at = now()
            WHERE character_id = %s
            """,
            (voice_id, character_id),
        )
        conn.commit()
    finally:
        cur.close()
        conn.close()


def update_company_character_image_url(character_id: int, image_url: str) -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            UPDATE company_characters
            SET image_url = %s,
                updated_at = now()
            WHERE character_id = %s
            """,
            (image_url, character_id),
        )
        conn.commit()
    finally:
        cur.close()
        conn.close()


def load_voice_text(script_id: int, scene_index: int) -> str:
    # 음성 합성용 텍스트를 씬 대사/비트/키메시지 순으로 조회
    # - 씬별 dialogue가 있으면 최우선 사용
    # - 없으면 beats 텍스트를 이어 붙임
    # - 그래도 없으면 ad_requests.item_keymessage를 사용
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT scenes, ad_id FROM scenario_scripts WHERE script_id = %s",
                (script_id,),
            )
            row = cur.fetchone()
            scenes = row[0] if row else None
            ad_id = row[1] if row else None

            if scenes is not None:
                scenes_list = _normalize_scenes_payload(scenes)
                if 0 <= scene_index < len(scenes_list):
                    scene = scenes_list[scene_index]
                    if isinstance(scene, dict):
                        dialogue = scene.get("dialogue")
                        if dialogue:
                            return str(dialogue).strip()
                        beat_texts = []
                        for beat in scene.get("beats", []) or []:
                            if isinstance(beat, dict) and beat.get("text"):
                                beat_texts.append(beat["text"])
                        text = " ".join(beat_texts).strip()
                        if text:
                            return text

            if ad_id:
                cur.execute(
                    "SELECT item_keymessage FROM ad_requests WHERE ad_id = %s",
                    (ad_id,),
                )
                row = cur.fetchone()
                if row and row[0]:
                    return str(row[0]).strip()
    finally:
        conn.close()
    return ""


def _normalize_scenes_payload(scenes: Any) -> list[dict]:
    # scenes가 list 또는 scene1~ 형태 dict여도 동일한 리스트로 정규화
    # - dict인 경우 scene 번호 기준으로 정렬해 리스트로 반환
    if isinstance(scenes, list):
        return scenes
    if isinstance(scenes, dict):
        if isinstance(scenes.get("scenes"), list):
            return scenes.get("scenes") or []
        scene_items: list[tuple[int, dict]] = []
        for key, value in scenes.items():
            if not isinstance(key, str) or not key.startswith("scene"):
                continue
            suffix = key.replace("scene", "", 1)
            if not suffix.isdigit():
                continue
            if isinstance(value, dict):
                scene_items.append((int(suffix), value))
        scene_items.sort(key=lambda item: item[0])
        return [item[1] for item in scene_items]
    return []


def upsert_voice_generation(
    *,
    character_id: int,
    script_id: int | None,
    scene_key: str,
    text_content: str,
    text_hash: str | None,
    audio_url: str | None,
    duration_seconds: float | None,
    size_bytes: int | None,
    settings: dict[str, Any] | None,
) -> int:
    """
    생성된 음성을 voice_generation 테이블에 저장
    
    Args:
        character_id: 캐릭터 ID
        script_id: 시나리오 ID
        scene_key: 시나리오 내 장면 구분 키
        text_content: 음성 합성 대상 텍스트 원문
        text_hash: 텍스트 내용 기준 중복 방지용 해시 (없으면 NULL)
        audio_url: 생성된 음성 파일 URL (없으면 NULL)
        duration_seconds: 음성 길이(초)
        size_bytes: 음성 파일 크기(byte)
        settings: 합성 설정/파라미터 메타데이터
    Returns:
        저장된 voice_gen_id
    """
    if text_hash:
        text_hash = hashlib.sha256(f"{scene_key}|{text_hash}".encode("utf-8")).hexdigest()[:12]
    else:
        text_hash = hashlib.sha256(f"{scene_key}|{text_content}".encode("utf-8")).hexdigest()[:12]

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO voice_generations (
                character_id,
                script_id,
                scene_key,
                text_content,
                text_hash,
                audio_url,
                duration_seconds,
                size_bytes,
                settings_json
            )
            VALUES (
                %(character_id)s,
                %(script_id)s,
                %(scene_key)s,
                %(text_content)s,
                %(text_hash)s,
                %(audio_url)s,
                %(duration_seconds)s,
                %(size_bytes)s,
                %(settings_json)s
            )
            ON CONFLICT (character_id, text_hash)
            DO UPDATE SET
                script_id = EXCLUDED.script_id,
                scene_key = EXCLUDED.scene_key,
                text_content = EXCLUDED.text_content,
                audio_url = EXCLUDED.audio_url,
                duration_seconds = EXCLUDED.duration_seconds,
                size_bytes = EXCLUDED.size_bytes,
                settings_json = EXCLUDED.settings_json,
                created_at = now()
            RETURNING voice_gen_id
            """,
            {
                "character_id": character_id,
                "script_id": script_id,
                "scene_key": scene_key,
                "text_content": text_content,
                "text_hash": text_hash,
                "audio_url": audio_url,
                "duration_seconds": duration_seconds,
                "size_bytes": size_bytes,
                "settings_json": Json(settings or {}),
            },
        )
        voice_gen_id = cur.fetchone()[0]
        conn.commit()
        return voice_gen_id
    finally:
        cur.close()
        conn.close()


def upsert_image_generation(
    *,
    character_id: int,
    script_id: int,
    prompt: str | None,
    model: str | None,
    image_url: str | None,
    size_bytes: int | None,
    metadata: dict[str, Any] | None,
) -> int:
    """
    생성된 이미지를 image_generations 테이블에 저장
    
    Args:
        character_id: 캐릭터 ID
        script_id: 시나리오 ID
        prompt: 이미지 생성 프롬프트 (없으면 NULL)
        model: 사용한 이미지 모델 식별자 (없으면 NULL)
        image_url: 생성된 이미지 URL (없으면 NULL)
        size_bytes: 이미지 파일 크기(byte)
        metadata: 생성 메타데이터(시드, 파라미터 등)
    Returns:
        저장된 image_id
    """
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO image_generations (
                character_id,
                script_id,
                prompt,
                model,
                image_url,
                size_bytes,
                metadata_json
            )
            VALUES (
                %(character_id)s,
                %(script_id)s,
                %(prompt)s,
                %(model)s,
                %(image_url)s,
                %(size_bytes)s,
                %(metadata_json)s
            )
            ON CONFLICT (script_id)
            DO UPDATE SET
                character_id = EXCLUDED.character_id,
                prompt = EXCLUDED.prompt,
                model = EXCLUDED.model,
                image_url = EXCLUDED.image_url,
                size_bytes = EXCLUDED.size_bytes,
                metadata_json = EXCLUDED.metadata_json,
                created_at = now()
            RETURNING image_id
            """,
            {
                "character_id": character_id,
                "script_id": script_id,
                "prompt": prompt,
                "model": model,
                "image_url": image_url,
                "size_bytes": size_bytes,
                "metadata_json": Json(metadata or {}),
            },
        )
        image_id = cur.fetchone()[0]
        conn.commit()
        return image_id
    finally:
        cur.close()
        conn.close()


def upsert_scene_video(
    *,
    script_id: int,
    scene_key: str,
    voice_gen_id: int | None,
    image_id: int | None,
    video_url: str | None,
    duration_seconds: float | None,
    size_bytes: int | None,
    generation_model: str | None,
    generation_metadata: dict[str, Any] | None,
) -> int:
    """
    장면 영상 정보를 scene_videos 테이블에 저장
    
    Args:
        script_id: 시나리오 ID
        scene_key: 시나리오 내 장면 구분 키
        voice_gen_id: 연결된 음성 생성 ID (없으면 NULL)
        image_id: 연결된 이미지 생성 ID (없으면 NULL)
        video_url: 생성된 영상 URL (없으면 NULL)
        duration_seconds: 영상 길이(초)
        size_bytes: 영상 파일 크기(byte)
        generation_model: 사용한 영상 생성 모델 식별자
        generation_metadata: 생성 메타데이터(프롬프트, 파라미터 등)
    Returns:
        저장된 scene_video_id
    """
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO scene_videos (
                script_id,
                scene_key,
                voice_gen_id,
                image_id,
                video_url,
                duration_seconds,
                size_bytes,
                generation_model,
                generation_metadata
            )
            VALUES (
                %(script_id)s,
                %(scene_key)s,
                %(voice_gen_id)s,
                %(image_id)s,
                %(video_url)s,
                %(duration_seconds)s,
                %(size_bytes)s,
                %(generation_model)s,
                %(generation_metadata)s
            )
            ON CONFLICT (script_id, scene_key)
            DO UPDATE SET
                voice_gen_id = EXCLUDED.voice_gen_id,
                image_id = EXCLUDED.image_id,
                video_url = EXCLUDED.video_url,
                duration_seconds = EXCLUDED.duration_seconds,
                size_bytes = EXCLUDED.size_bytes,
                generation_model = EXCLUDED.generation_model,
                generation_metadata = EXCLUDED.generation_metadata,
                created_at = now()
            RETURNING scene_video_id
            """,
            {
                "script_id": script_id,
                "scene_key": scene_key,
                "voice_gen_id": voice_gen_id,
                "image_id": image_id,
                "video_url": video_url,
                "duration_seconds": duration_seconds,
                "size_bytes": size_bytes,
                "generation_model": generation_model,
                "generation_metadata": Json(generation_metadata or {}),
            },
        )
        scene_video_id = cur.fetchone()[0]
        conn.commit()
        return scene_video_id
    finally:
        cur.close()
        conn.close()


def insert_image_generation(
    *,
    character_id: int,
    script_id: int,
    prompt: str | None,
    model: str | None,
    image_url: str | None,
    size_bytes: int | None,
    metadata: dict[str, Any] | None,
) -> int:
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO image_generations (
                character_id,
                script_id,
                prompt,
                model,
                image_url,
                size_bytes,
                metadata_json
            )
            VALUES (
                %(character_id)s,
                %(script_id)s,
                %(prompt)s,
                %(model)s,
                %(image_url)s,
                %(size_bytes)s,
                %(metadata_json)s
            )
            ON CONFLICT (script_id)
            DO UPDATE SET
                character_id = EXCLUDED.character_id,
                prompt = EXCLUDED.prompt,
                model = EXCLUDED.model,
                image_url = EXCLUDED.image_url,
                size_bytes = EXCLUDED.size_bytes,
                metadata_json = EXCLUDED.metadata_json,
                created_at = now()
            RETURNING image_id
            """,
            {
                "character_id": character_id,
                "script_id": script_id,
                "prompt": prompt,
                "model": model,
                "image_url": image_url,
                "size_bytes": size_bytes,
                "metadata_json": Json(metadata or {}),
            },
        )
        image_id = cur.fetchone()[0]
        conn.commit()
        return image_id
    finally:
        cur.close()
        conn.close()


def save_verification_result(
    *,
    media_type: str,
    score: int,
    confidence: float,
    decision: str,
    analysis: str,
    missing_elements: list[str],
    retry_count: int,
    modification_request: str,
    character_id: int | None = None,
    script_id: int | None = None,
) -> None:
    """검수 결과를 기존 review_result JSONB 컬럼에 저장.

    image → company_characters.review_result  (character_id 기준)
    video → scenario_scripts.review_result    (script_id 기준)
    """
    payload = Json({
        "score": score,
        "confidence": confidence,
        "decision": decision,
        "analysis": analysis,
        "missing_elements": missing_elements or [],
        "retry_count": retry_count,
        "modification_request": modification_request,
    })

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        if media_type == "image" and character_id:
            cur.execute(
                """
                UPDATE company_characters
                SET review_result = jsonb_set(
                    COALESCE(review_result, '{}'::jsonb),
                    '{ai_verification_image}',
                    %s
                ),
                updated_at = now()
                WHERE character_id = %s
                """,
                (payload, character_id),
            )
        elif media_type == "video" and script_id:
            cur.execute(
                """
                UPDATE scenario_scripts
                SET review_result = jsonb_set(
                    COALESCE(review_result, '{}'::jsonb),
                    '{ai_verification_video}',
                    %s
                ),
                updated_at = now()
                WHERE script_id = %s
                """,
                (payload, script_id),
            )
        conn.commit()
    finally:
        cur.close()
        conn.close()


def load_video_by_id(video_id: int) -> dict | None:
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT video_id, s3_url, script_id, company_id, ad_id, account_id, title
                FROM videos
                WHERE video_id = %s
                """,
                (video_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "video_id": row[0],
                "s3_url": row[1],
                "script_id": row[2],
                "company_id": row[3],
                "ad_id": row[4],
                "account_id": row[5],
                "title": row[6],
            }
    finally:
        conn.close()


def insert_final_video(
    *,
    company_id: int,
    title: str,
    s3_url: str,
    script_id: int | None = None,
    ad_id: int | None = None,
    account_id: int | None = None,
    description: str | None = None,
    file_size_bytes: int | None = None,
    duration_seconds: int | None = None,
    resolution: str | None = None,
    fmt: str | None = None,
    status: str = "completed",
) -> int:
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO videos (
                ad_id,
                company_id,
                account_id,
                title,
                description,
                s3_url,
                file_size_bytes,
                duration_seconds,
                resolution,
                format,
                status,
                script_id
            )
            VALUES (
                %(ad_id)s,
                %(company_id)s,
                %(account_id)s,
                %(title)s,
                %(description)s,
                %(s3_url)s,
                %(file_size_bytes)s,
                %(duration_seconds)s,
                %(resolution)s,
                %(format)s,
                %(status)s,
                %(script_id)s
            )
            RETURNING video_id
            """,
            {
                "ad_id": ad_id,
                "company_id": company_id,
                "account_id": account_id,
                "title": title,
                "description": description,
                "s3_url": s3_url,
                "file_size_bytes": file_size_bytes,
                "duration_seconds": duration_seconds,
                "resolution": resolution,
                "format": fmt,
                "status": status,
                "script_id": script_id,
            },
        )
        video_id = cur.fetchone()[0]
        conn.commit()
        return video_id
    finally:
        cur.close()
        conn.close()
