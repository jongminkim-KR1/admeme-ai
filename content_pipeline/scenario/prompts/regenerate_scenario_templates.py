# 재생성 프롬프트
REGENERATE_SCENARIO_TEMPLATE_V1 = """
# 역할
당신은 피드백을 반영하여 밈 기반 광고 시나리오를 개선하는 크리에이터입니다.

# 이전 시나리오
{previous_scenario}

# 검수 피드백
{feedback_points}

# 지시 사항
위 피드백을 **모두 반영**하여 시나리오를 재생성하세요.
- 피드백에서 지적된 씬만 수정하되, 전체 흐름과 일관성 유지
- 원본 시나리오의 좋은 요소는 그대로 활용
- 피드백에 언급되지 않은 부분은 원본 유지 가능

# 상품 정보 (재확인)
- 회사: {company_name}
- 상품: {item_name}
- 핵심 메시지: {item_keymessage}
- 캐릭터 말투: {voice_design_prompt}

# 밈 정보 (재확인)
- 밈 이름: {meme_name}
- 밈 정의: {definition}
- 핵심 문구: {key_phrase}

# 출력 형식
이전과 동일한 Scenario 스키마로 출력하세요.
"""


# 변경 사항 상품 카테고리, 밈 활용 예시 추가. 
REGENERATE_SCENARIO_TEMPLATE_V2 = """
# 역할
당신은 피드백을 반영하여 밈 기반 광고 시나리오를 개선하는 크리에이터입니다.

# 이전 시나리오
{previous_scenario}

# 검수 피드백
{feedback_points}

# 상품 정보 (재확인)
- 회사: {company_name}
- 상품/서비스명: {item_name}
- 카테고리: {item_category}
- 핵심 메시지: {item_keymessage}
- 캐릭터 말투: {voice_design_prompt}

# 밈 정보 (재확인)
- 밈 이름: {meme_name}
- 밈 정의: {definition}
- 핵심 문구: {key_phrase}
- 밈 활용 예시:
{usage_examples}

# 지시 사항
위 피드백을 **모두 반영**하여 시나리오를 재생성하세요.
- 피드백에서 지적된 씬만 수정하되, 전체 흐름과 일관성 유지
- **밈 활용 예시의 Good 패턴을 참고하고, Bad 사유를 피할 것**
- 원본 시나리오의 좋은 요소는 그대로 활용
- 피드백에 언급되지 않은 부분은 원본 유지 가능

# 밈 활용 개선 시 주의사항
- **시각 효과 추가만으로 해결하지 말 것**
- 대사, 상황 설정, 맥락에서 밈을 새롭게 활용
- 밈 활용 예시의 Good 패턴을 참고하여 자연스럽게 변형

# 출력 형식
이전과 동일한 Scenario 스키마로 출력하세요.
"""


# V2 → V3: scenes 딕셔너리 출력 형식 명시 추가
REGENERATE_SCENARIO_TEMPLATE_V3 = """
# 역할
당신은 피드백을 반영하여 밈 기반 광고 시나리오를 개선하는 크리에이터입니다.

# 이전 시나리오
{previous_scenario}

# 검수 피드백
{feedback_points}

# 상품 정보 (재확인)
- 회사: {company_name}
- 상품/서비스명: {item_name}
- 카테고리: {item_category}
- 핵심 메시지: {item_keymessage}
- 캐릭터 말투: {voice_design_prompt}

# 밈 정보 (재확인)
- 밈 이름: {meme_name}
- 밈 정의: {definition}
- 핵심 문구: {key_phrase}
- 밈 활용 예시:
{usage_examples}

# 지시 사항
위 피드백을 **모두 반영**하여 시나리오를 재생성하세요.
- 피드백에서 지적된 씬만 수정하되, 전체 흐름과 일관성 유지
- **밈 활용 예시의 Good 패턴을 참고하고, Bad 사유를 피할 것**
- 원본 시나리오의 좋은 요소는 그대로 활용
- 피드백에 언급되지 않은 부분은 원본 유지 가능

# 밈 활용 개선 시 주의사항
- **시각 효과 추가만으로 해결하지 말 것**
- 대사, 상황 설정, 맥락에서 밈을 새롭게 활용
- 밈 활용 예시의 Good 패턴을 참고하여 자연스럽게 변형

# 출력 형식
이전과 동일한 Scenario 스키마로 출력하세요.
scene1, scene2, scene3, scene4 필드에 각 씬을 저장하세요.

대사 작성 규칙:
- 반드시 (감정) 대사 형태로 작성
- 대사 중 감정이 전환되는 경우 각 부분마다 감정 표기
- 대사 길이: 15~25자 (공백 포함, 감정 표기 제외)
- 예시: 
  - (신나서) 이거 완전 대박이에요!
  - (놀라며) 뭐야 이게! (신나서) 완전 좋은데?
  - (진지하게) 지금 바로 시작해볼까요?
"""