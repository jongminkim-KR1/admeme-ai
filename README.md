# Admeme — AI 광고 영상 자동 생성 파이프라인

> **한국어 인터넷 밈을 활용해 제품 광고 숏폼을 자동 생성하는 멀티에이전트 시스템**
> SK Networks Family AI Camp 19기 Final 4팀 · 팀 프로젝트

---

## 📋 레포지토리 안내

이 레포는 팀 프로젝트의 **포트폴리오용 개인 사본**입니다.
- 원본은 팀 Organization에 비공개로 보관되어 있습니다
- 본인(김종민)은 **AI 파이프라인 설계·개발을 주도**하고, **Backend API 연동 · Frontend UX** 에도 깊이 관여했습니다 ([기여 섹션](#-본인-기여-파트-김종민) 참조)
- 커밋 히스토리는 포트폴리오 목적으로 초기화되었으며, 원본 기여 이력은 팀 레포에 보존되어 있습니다

---

## 🎯 이 프로젝트가 해결하려는 문제

숏폼 광고는 2022년 이후 Z세대 마케팅의 주력 포맷이 되었지만, 제작 사이클은 여전히 **기획 · 촬영 · 편집 · 더빙 · 후처리** 단계마다 사람이 붙는 구조입니다. 한편 밈 트렌드는 **생애주기가 평균 4–6주로 짧고 맥락 의존적**이라, 중소 브랜드가 유행 밈을 광고에 녹이기까지 **타이밍을 놓치는 경우**가 많습니다.

### 왜 어려운가 — "LLM에 시나리오 써줘"로 안 되는 이유

1. **밈의 맥락 이해 부족** — 대부분의 밈은 한두 줄 텍스트만 봐서는 왜 웃긴지 알 수 없습니다. 유래, 사용 상황, 발화 톤까지 알아야 광고 카피에 자연스럽게 녹일 수 있습니다.
2. **데이터 분산** — 밈 정보는 나무위키, YouTube Shorts, 네이버 블로그, 커뮤니티에 흩어져 있고, 소스마다 신뢰도와 최신성이 다릅니다.
3. **LLM 환각** — 밈 이름을 넣으면 LLM이 그럴듯하게 지어내는 경우가 많아(예: 실존하지 않는 creator, 잘못된 유래), 검증 없이 생성물을 사용하면 광고 신뢰도가 훼손됩니다.
4. **생성 비용** — 밈 수집 · 시나리오 · 이미지 · 영상까지 모두 GPT-4o, Gemini, ElevenLabs 같은 고가 모델에 의존하면 광고 1건당 비용이 누적됩니다.
5. **영상 합성 품질** — 텍스트→이미지→영상 체인이 길어지는 동안 품질이 급격히 떨어지고, 실패를 늦게 발견하면 전체 파이프라인을 다시 돌려야 합니다.

---

## 🛠️ 해결 과정 (트러블슈팅 스토리)

> 각 섹션은 **처음 시도 → 막힌 지점 → 원인 분석 → 최종 해결**의 순서로 기술했습니다.
> 실제 2주간 WORKLOG에 기록된 이슈 기반입니다.

### 1️⃣ 밈 수집: 단일 LLM 호출 → Deep Research 멀티에이전트

**처음 시도**
초기에는 "밈 이름을 주면 GPT-4o가 알아서 Wikipedia/Google을 검색해 주겠지" 하고 단일 ReAct Agent로 구성했습니다. 하지만 3일 만에 한계를 인정해야 했습니다.

**막힌 지점**
- 랫댄스의 creator를 `ratomilton`으로 반환 (정답: Cas van de Pol)
- Chill guy의 creator를 `David Broncano`로 반환 (정답: Phillip Banks)
- 무야호는 정답(유야호)을 전혀 못 찾음
- 15개 테스트 밈 중 **정답 비율 40% 수준**

**원인 분석**
1. 단일 Agent가 텍스트 · 영상 · 사용 예시를 한꺼번에 검색하면서, **텍스트 근거 없이 영상만 보고 creator를 추측**하는 경우가 빈번했습니다.
2. Tool 호출 순서가 무작위라, 나무위키에서 정답을 보고도 나중에 블로그 결과로 덮어쓰는 일이 생겼습니다.
3. LLM이 "모른다" 대신 **그럴듯하게 지어내는** 경향이 있었습니다.

**해결**
- **역할 분리**: Text / Media / Usage 3명의 Researcher로 분업 → 각자 전문 출처에서만 정보 수집
- **순차 + 병렬 혼합**: Text Researcher가 먼저 실행되어 `key_phrase` 확보 → Media Researcher는 그 key_phrase로 YouTube 검색 (Command API로 goto 병렬 디스패치)
- **Verifier 품질 게이트**: 100점 만점으로 5개 항목 점수화(key_phrase 25 / motion_prompt 30 / definition 20 / emotion 10 / origin 15), 80점 미만이면 **targeted retry**(부족한 영역의 Researcher만 재실행)

**결과**
- creator 정확도 30% → **60–70%**
- key_phrase 정확도 50% → **70–80%**
- 전체 정확도 40% → **70%**

---

### 2️⃣ YouTube 검색: API 실패 3% 성공률 → yt-dlp Fallback

**처음 시도**
YouTube Data API v3로 `search.list?q={meme_name}` 호출해서 reference_videos를 수집했습니다.

**막힌 지점**
- 15개 테스트 밈 중 **영상 검색 성공률 3%**
- 검색 결과가 아예 없거나, LLM이 "관련 없음"으로 전부 필터링
- 할당량(10,000 units/day) 초과 시 24시간 완전 먹통

**원인 분석**
1. `meme_name` 단독 검색은 너무 추상적 — "어쩔티비" 검색하면 엉뚱한 영상만 나옴
2. LLM 필터가 지나치게 보수적이라 애매한 후보도 전부 "없음" 반환
3. API 할당량이 생각보다 빨리 소진됨 (Deep Research 중 다른 호출과 공유)

**해결**
- **key_phrase 기반 검색**: Text Researcher가 먼저 추출한 `key_phrase`(실제 대사)로 검색 → "어쩔티비" 대신 "어쩔티비 저쩔티비" 로 검색하니 적중률 급상승
- **챌린지 검색어 확장**: `{meme} 챌린지`, `{meme} dance` 같은 변형 쿼리 추가
- **LLM 필터 Fallback**: "없음" 반환 시 무조건 버리는 대신, 상위 2개는 유지(완전 실패 방지)
- **yt-dlp Fallback**: API 할당량 초과 시 `yt-dlp "ytsearch20:{query}" --dump-json` 으로 subprocess 호출, 60초 이하 쇼츠만 필터링

**결과**
- 영상 검색 성공률 3% → **30%+**
- API 할당량 초과 상황에서도 서비스 연속성 확보 (reference_videos 0 → 5)

---

### 3️⃣ LLM 환각: 가짜 정보 → 3중 방어 체계

**처음 시도**
System Prompt에 "정확하게 답해주세요"를 쓰고 Pydantic Structured Output을 사용했습니다.

**막힌 지점**
- "앱솔루트 시네마" 밈의 key_phrase를 `"이 밈은 영화 감상의 절정을 표현하는 짧은 문구로..."` 같은 설명문으로 반환
- Creator 필드에 `"감독 Martin Scorsese"` 같이 직업 타이틀이 섞여서 나옴
- 괄호 주석이 그대로 들어감: `"DEANKT (알딘 테가르)"` — DB에 저장하기 애매

**원인 분석**
1. Structured Output은 JSON 형식만 강제할 뿐, **내용의 형식 규칙(문장/단어 구분)은 강제하지 못함**
2. LLM은 빈 값을 싫어해서 **애매하면 설명문으로 채움**
3. 한국 밈 도메인 특성(짧은 대사, 이모지, !!) 을 LLM이 학습하지 못함

**해결 — 3중 방어**
1. **System Prompt 강화**: "절대 지어내지 마세요", 필드별 형식 규칙 명시(key_phrase는 대사만, creator는 이름만), Ground Truth 예시 11개 프롬프트 삽입
2. **규칙 기반 후처리**: `_clean_creator()`, `_clean_key_phrase()` 함수 — 문장 패턴 필터링(20+ bad patterns), 괄호 내용 제거, 25자 초과 자동 절단
3. **Verifier 게이트**: 규칙을 통과해도 Verifier가 100점 만점 평가 후 60점 미만이면 RETRY

**핵심 원칙: 하드코딩 금지**
초기에는 `["심영", "김두한", "스콜세지"]` 같이 특정 이름 화이트리스트로 필터링했는데, 새 밈이 추가될 때마다 리스트 갱신해야 했습니다. **규칙 기반 패턴**(직업 타이틀, 문장 구조, 길이)으로 전면 재작성하여 일반화.

**결과**
- creator 정확도 30% → 60–70%
- key_phrase 정확도 50% → 70–80%
- 후처리 통과 후 Verifier PASS율 40%p 상승

---

### 4️⃣ 시나리오 생성 비용: GPT-4o 과다 호출 → Teacher-Student 증류

**처음 시도**
4씬 시나리오를 매번 GPT-4o로 생성. 광고 1건당 평균 $0.08.

**막힌 지점**
- 사용자 1명이 하루 10건 광고 제작 시 $0.8 → 월 $24/사용자 (마진 압박)
- 시나리오 생성은 파이프라인에서 가장 자주 반복되는 단계
- 저렴한 GPT-4o-mini로 바꾸면 품질이 **명확히 저하**(씬 구조 4→3으로 줄어듬, 밈 맥락 반영 못 함)

**원인 분석**
시나리오 생성은 "도메인 특화 + 형식 규칙이 엄격한" 태스크 → **전용 모델 파인튜닝이 효과적**인 영역

**해결 — Teacher-Student 증류**

1. **Teacher 데이터 생성** (GPT-4o, 2,379 샘플)
   - 119개 밈 × 각 20 샘플
   - `instruction_variants.py` — 지시문을 20가지로 다양화하여 오버피팅 방지
   - CoT(`<thinking>` 태그) + Scenario 2단 구조
   - 비즈니스 규칙 검증: hook 1개 / body 2개 / close 1개, 총 duration 15–60초
   - **성공률 99.96%, 비용 $49.96**

2. **모델 선정** (한국어 7B-10B 모델 7종 벤치마크)
   - Qwen 계열: CLIcK 63.31 but **한국어 응답에 중국어 토큰 섞임 이슈** → 제외
   - SKT A.X 3.1 Light 7B: CLIcK **71.22** (1위), from-scratch 학습 → **선택**
   - 2순위: Kakao Kanana 1.5 8B (Apache 2.0)

3. **학습 설정** (검증된 논문 기반)
   - **lora_dropout 0.1** (QLoRA 논문: 7-13B 권장값, 처음엔 0.05 썼다가 과적합 징후)
   - **use_dora=true** (ICML 2024, LLaMA 7B 기준 +3.7pp)
   - **neftune_noise_alpha=5** (ICLR 2024)
   - **Chat Template 동적 적용** — `tokenizer.apply_chat_template()` 사용 (처음엔 ChatML 하드코딩했다가 한국어 모델마다 템플릿 달라서 전면 수정)

**결과**
- 시나리오 생성 비용 감소 목표 (실제 배포 전 학습 파이프라인까지 완성)
- RunPod 학습 가이드 문서화

---

### 5️⃣ 영상 검수: Claude → GPT-5 Vision + Gemini (플랫폼별 제약 극복)

**처음 시도**
이미지 검수는 Claude Vision, 영상 검수는 Gemini Vision 사용.

**막힌 지점 #1 — 이미지 검수**
- Claude는 URL 기반 이미지 입력 지원하지만, **S3 private URL은 403 반환**
- presigned URL로 바꿔도 Claude 쪽에서 가끔 timeout

**막힌 지점 #2 — 영상 검수**
- Gemini의 `genai.upload_file(path=)` 는 **로컬 파일 경로만 지원** (URL 불가)
- S3에서 로컬로 다운로드 → 업로드 → 분석 → 정리 사이클 필요
- 영상 10–60MB → 다운로드에만 2–3초 소요

**막힌 지점 #3 — JSON 파싱**
- LLM이 ` ```json ... ``` ` 코드 블록으로 감싸는 경우 / 감싸지 않는 경우 / ` ``` ` 만 쓰는 경우 제각각
- `split("```")` 로 파싱하다 자주 실패 (IndexError)

**해결**
- **이미지**: Claude → **GPT-5 Vision** 교체 + S3 presigned URL 생성 (1시간 만료)
- **영상**: `download_to_temp()` 유틸 신설 → `/tmp/` 로 다운로드 후 Gemini 업로드, 분석 완료 후 파일 삭제
- **JSON 파싱**: `parse_json_from_llm()` 유틸 — regex로 ```json 블록 추출 → 실패 시 `{...}` greedy match → 실패 시 원본 그대로 파싱 시도 (3단계 fallback)

**추가 설계 결정**
- 검수 결과 저장 시 **신규 테이블 만들지 않고** 기존 `company_characters.review_result` / `scenario_scripts.review_result` JSONB 컬럼에 `jsonb_set()` 으로 저장
- 이유: 테이블 추가 시 migration 필요 + 팀원 백엔드 코드 전부 수정 필요. JSONB 활용으로 **스키마 변경 제로**
- 점수 기준: 3단계(auto_approve/needs_confirmation/auto_retry) → **2단계(show_to_user/auto_retry)** 로 단순화. 실제 사용자 테스트에서 중간 단계가 혼란만 유발

**결과**
- 이미지 검수 성공률 거의 100% (S3 접근 이슈 해소)
- 영상 검수 End-to-End 자동화 (점수 <60 시 최대 3회 재시도)
- 스키마 migration 없이 검수 결과 영속화

---

### 6️⃣ 파이프라인 안정성: Race Condition → 상태 가드 + 비동기화

**처음 시도**
광고 요청 하나당 순차적으로 `generate_character → generate_voice → generate_scenario → generate_video` 호출. 각 요청을 동기(sync) HTTP endpoint로 처리.

**막힌 지점**
- 사용자가 "생성" 버튼을 빠르게 두 번 누르면 **같은 광고에 대해 2번 시나리오 생성이 동시 진행** → 시나리오 번호 충돌로 DB UNIQUE 제약 위반
- 영상 생성은 30초–3분 걸림 → HTTP 요청 timeout 발생 (default 30초)
- AI 파이프라인이 실패해도 DB `status` 필드가 `generating_*` 로 남아서 프론트가 무한 로딩

**원인 분석**
1. Race condition: HTTP request 도착 순서와 DB 커밋 순서가 다름
2. 장시간 태스크를 request-response 사이클로 처리하려 한 게 잘못
3. 에러 발생 시 status rollback 로직 누락

**해결**
1. **상태 가드**: 각 생성 엔드포인트 진입 시 `_check_not_generating()` 호출 → 이미 `generating_*` 상태면 **409 Conflict** 반환
2. **트랜잭션 통합**: `update_ad_status()` 가 기존에 AdRequest + WorkflowExecution 2개 커밋이었던 것을 **단일 트랜잭션**으로 통합 (둘 다 성공하거나 둘 다 롤백)
3. **FastAPI BackgroundTasks 전환**: `generate_ad_character/scenario/video` 세 개를 백그라운드 태스크화 → 즉시 `{"status": "generating_*"}` 반환 후 비동기 실행
4. **경량 폴링 엔드포인트 신설**: `GET /{ad_id}/status` — status, current_stage, progress만 반환 (payload 최소화)
5. **실패 시 DB 롤백 로직**: try-except로 감싸고 실패 시 status를 `failed`로 명시 갱신 + 에러 메시지 기록

**배운 점**
- BackgroundTasks는 같은 프로세스에서 실행되므로 Celery 불필요했지만, **DB 세션은 `SessionLocal()`로 새로 생성**해야 했음 (request scope 밖이라 기존 세션 닫혀있음)
- 상태 가드는 race condition 시간창을 줄일 뿐 완벽하지 않음 → 엄밀하게는 **분산 락**(Redis INCR + TTL) 필요. 하지만 단일 인스턴스 환경에선 가드만으로 충분

**결과**
- 중복 생성 방지 100%
- 영상 생성 요청 timeout 0 (비동기라 이론상 무한 대기)
- 프론트는 5분 폴링 타임아웃 + 재시도 버튼으로 UX 개선

---

### 7️⃣ AI ↔ Backend 연동: 3-Way Adapter 패턴

**처음 시도**
Backend가 AI 서버를 HTTP로 호출. AI 서버는 별도 프로세스로 실행.

**막힌 지점**
- **AI 패키지 의존성 지옥**: Backend 로컬 개발 시 AI 패키지(mutagen, langchain, torch 등) 전부 설치해야 했음 → 설치만 20분
- 팀원이 Backend만 개발하고 싶은데 AI 의존성 때문에 서버가 안 뜸
- HTTP 호출은 프로토타입에서 지연 시간 누적 (로컬에서 localhost 호출인데도 타임아웃)
- Mock 모드가 없어서 프론트엔드 개발자는 AI 완성 전까지 테스트 불가

**원인 분석**
단일 구현체로는 "개발 편의성(Mock)" + "프로토타입 속도(Direct)" + "프로덕션 확장성(HTTP)" 세 요구사항을 동시 만족할 수 없음

**해결 — 3-Way Adapter 패턴**

```python
# backend/app/services/ai_pipeline_*.py
class AIPipelineDirectClient:    # 같은 프로세스에서 AI 함수 직접 호출
class AIPipelineHTTPClient:      # 별도 AI 서버로 HTTP 호출
class AIPipelineMockClient:      # 고정 응답 반환 (프론트/테스트용)

# 환경변수로 스위치
if settings.AI_PIPELINE_DIRECT_MODE:
    client = AIPipelineDirectClient()
elif settings.AI_PIPELINE_MOCK_MODE:
    client = AIPipelineMockClient()
else:
    client = AIPipelineHTTPClient()
```

세 클라이언트 모두 **같은 인터페이스(동일 메서드 시그니처)** 유지 → Backend 코드에서는 `ai_client.generate_scenario(...)` 만 부르면 됨.

**핵심 트릭 — Lazy Import**
```python
# ai_pipeline_direct.py
def generate_scenario(self, ...):
    from content_pipeline.pipeline import run_scenario_step  # 여기서 import
    return run_scenario_step(...)
```
AI 패키지를 **서버 기동 시점이 아닌 호출 시점에 import** → Mock 모드로 서버 뜬 상태에서는 AI 의존성 없어도 됨.

**결과**
- Backend 로컬 개발자: `AI_PIPELINE_MOCK_MODE=true` 로 AI 의존성 없이 개발
- 프로토타입: `AI_PIPELINE_DIRECT_MODE=true` 로 HTTP overhead 없이 같은 프로세스 호출
- 프로덕션: 기본값 HTTP 모드로 AI 서버 수평 확장 가능
- 프론트엔드 개발자: Mock 모드로 UI 전체 흐름 검증 가능

---

## 📊 주요 성과 종합

| 영역 | 지표 |
|---|---|
| **밈 DB** | 119개 밈 수집 완료 |
| **Deep Research 정확도** | 전체 40% → 70%, creator 30% → 60–70%, key_phrase 50% → 70–80% |
| **YouTube 검색 성공률** | 3% → 30%+ (key_phrase 검색 + yt-dlp fallback) |
| **파인튜닝 데이터** | 2,379 샘플, 성공률 99.96%, 비용 $49.96 |
| **검수 자동화** | GPT-5 Vision(이미지) + Gemini(영상), <60점 시 3회 재시도 |
| **시스템 안정성** | 상태 가드(409), 비동기 처리, 5분 폴링 타임아웃, 단일 트랜잭션 커밋 |
| **3-Way Adapter** | Direct/HTTP/Mock 3모드 환경변수 스위치, Lazy Import |
| **통합 테스트** | 10개 케이스 100% 통과 (unit + integration + e2e + VLM) |

---

## 🏗️ 기술 스택

| 구분 | 기술 |
|---|---|
| **LLM / Agent** | LangGraph 1.0, LangChain 1.2, OpenAI GPT-4o / GPT-5, Anthropic Claude, Google Gemini |
| **Fine-tuning** | PEFT (QLoRA + DoRA + NEFTune), HuggingFace Transformers 5.0, Unsloth, RunPod |
| **Voice** | ElevenLabs Voice Design / TTS, OpenAI Whisper |
| **Vision** | Gemini Vision (영상 분석), GPT-5 Vision (이미지 검수) |
| **Video** | ComfyUI + LTX-2, ffmpeg (씬 병합 + crossfade) |
| **Data / Storage** | PostgreSQL, LangGraph Checkpoint (Postgres), S3 (boto3) |
| **Search** | YouTube Data API, Naver Search API, yt-dlp (fallback), BeautifulSoup |
| **Python** | 3.11+, uv, ruff, pytest |

---

## 📁 레포 구조

```
admeme-ai/
├── meme_collector/              # Deep Research 멀티에이전트
│   ├── agent.py                 # MemeAgent 진입점
│   ├── graph.py                 # LangGraph StateGraph 컴파일
│   ├── schema.py                # Pydantic 출력 스키마 (MemeOutput 등)
│   ├── state.py                 # MemeState TypedDict
│   ├── deep_research/
│   │   ├── graph.py             # Supervisor + 3 Researcher + Analyzer + Verifier
│   │   ├── supervisor.py        # Command 기반 라우팅
│   │   └── researchers/
│   │       ├── text.py          # 텍스트 정보 수집 (ReAct)
│   │       ├── media.py         # 영상 검색/분석 (ReAct)
│   │       └── usage.py         # 사용 예시 추출 (ReAct)
│   ├── workers/
│   │   ├── analyzer.py          # Structured Output 분석
│   │   └── verifier.py          # 100점 만점 검증 + targeted retry
│   ├── tools/
│   │   ├── namuwiki.py          # 나무위키 크롤러
│   │   ├── naver_search.py      # 네이버 검색 API
│   │   ├── youtube.py           # YouTube + yt-dlp fallback
│   │   └── video_analyzer.py    # Gemini Vision
│   └── infra/
│       └── checkpointer.py      # PostgresSaver
│
├── content_pipeline/            # 광고 영상 생성 파이프라인
│   ├── pipeline.py              # run_asset/content_generation_step
│   ├── orchestrator.py          # 전체 흐름 오케스트레이션
│   ├── scenario/                # 시나리오 4씬 생성 + 검수 + 재생성
│   ├── voice/                   # ElevenLabs Voice Design / TTS
│   ├── image/                   # Gemini NanoBanana + GPT-5 Vision 검수
│   ├── video/                   # ComfyUI 영상 생성 + ffmpeg 병합 + Gemini 검수
│   └── db.py                    # DB I/O (검수 결과 JSONB 저장)
│
├── common/                      # 공통 모듈 (DB 등)
├── tests/                       # unit / integration / e2e / VLM
├── migrations/                  # DB 스키마 마이그레이션
├── scripts/                     # 파이프라인 실행 · 데이터 처리 스크립트
├── WORKLOG.md                   # 2주간 작업 기록 (80+ 섹션)
├── pyproject.toml
└── README.md
```

---

## 🚀 실행

### 설치
```bash
uv sync
```

### 환경 변수
```bash
OPENAI_API_KEY=...
ANTHROPIC_API_KEY=...
GOOGLE_API_KEY=...              # Gemini
ELEVENLABS_API_KEY=...
NAVER_CLIENT_ID=...
NAVER_CLIENT_SECRET=...
YOUTUBE_API_KEY=...
DATABASE_URL=postgresql://...
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
```

### 단일 밈 수집
```bash
uv run python -m meme_collector.agent --meme "매끈매끈하다"
```

### 통합 테스트
```bash
uv run pytest tests/integration/test_pipeline_steps.py -v
```

### 코드에서 사용
```python
from meme_collector.agent import MemeAgent
from content_pipeline.pipeline import run_asset_generation_step, run_content_generation_step

# 1. 밈 수집
agent = MemeAgent()
meme = agent.process("무야호")

# 2. 캐릭터 + 음성 병렬 생성
assets = run_asset_generation_step(character_style=..., voice_name=...)

# 3. 시나리오 → TTS → 영상 통합 생성
video = run_content_generation_step(
    ad_id=..., meme_id=meme.id, voice_id=assets["voice_id"], ...
)
```

---

## 👤 본인 기여 파트 (김종민)

팀 프로젝트이며, 본인은 **AI 파이프라인 설계·개발을 주도**했고, **Backend API 연동 · Frontend UX** 에도 관여했습니다.

### AI 파이프라인 (주도)
1. **Meme Collector Deep Research 전체 설계** — Supervisor + 3 Researcher + Analyzer + Verifier, Send API 기반 Map-Reduce, Reflexion 패턴 targeted retry
2. **자기검증 시스템 설계** — 100점 만점 평가 기준, Pydantic Structured Output, 규칙 기반 후처리, 3중 환각 방어
3. **Teacher-Student 증류 파이프라인** — 데이터 생성 (2,379개) · 모델 선정 (7종 벤치마크) · 파인튜닝 설정 (QLoRA + DoRA + NEFTune) 일체
4. **검수 노드 Claude → GPT-5 Vision 교체** + JSON 파싱 regex 기반 재작성
5. **YouTube yt-dlp fallback** 추가로 API 할당량 초과 대응
6. **Content Pipeline 아키텍처** — Asset/Content 2단계 분리, ThreadPoolExecutor 병렬 생성

### Backend 연동 (깊이 관여)
1. **3-Way Adapter 패턴 설계** — `ai_pipeline_direct.py` / `_client.py` / `_mock.py` 3개 클라이언트 + Lazy Import
2. **AI 응답 스키마 설계** — `backend/app/schemas/ai_response.py` Pydantic 모델 7개, `AdRequestStatus` / `VideoStatus` / `ScenarioApprovalStatus` Enum
3. **상태 가드 + 비동기 전환** — `_check_not_generating()` 409 반환, FastAPI `BackgroundTasks` 전환, 단일 트랜잭션 커밋
4. **경량 폴링 엔드포인트 추가** — `GET /{ad_id}/status`
5. **AI ↔ Backend 파이프라인 연결** — `regenerate_video`, `regenerate_character_image`, 시나리오 재생성 (휴먼 피드백 연동) 등

### Frontend UX (부분 관여)
1. **폴링 타임아웃 UX** — 5분 타임아웃 + 에러 상태 분리(빈/404/서버 에러) + 재시도 버튼
2. **4단계 Step Indicator** — 캐릭터 → 음성 → 시나리오 → 영상
3. **상태 매핑 버그 수정** — `transformWorkflowToVideo()` 의 `pending_approval` 기본값을 `scenario_review` → `character_review` 로 변경
4. **에러 메시지 체인 단계별 추적** — `currentStep` 변수로 실패 지점 명확히

---

## 👥 팀 · 출처

- **팀**: SK Networks Family AI Camp 19기 Final 4팀
- **원본 Organization**: https://github.com/SKN19-Final-4team (비공개)
- **관련 레포**
  - [admeme (monorepo)](https://github.com/jongminkim-KR1/admeme) — 배포용 통합 레포
  - [admeme-backend](https://github.com/jongminkim-KR1/admeme-backend) — FastAPI 백엔드
  - [admeme-frontend](https://github.com/jongminkim-KR1/admeme-frontend) — Next.js 프론트엔드

본 레포는 팀원 전원의 공동 저작물이며, 코드·문서의 권리는 팀원 전체에 귀속됩니다.
