# 저장소 구조 및 제출 파일 관리

1주차 보고서의 소스·장입 비교 기준은 `main`의 `13ae887`입니다. [GitHub 저장소](https://github.com/yooyg031/remote_doorlock) · [기준 커밋](https://github.com/yooyg031/remote_doorlock/commit/13ae88788d2794d8fb8e81f14e103afab44025c0)

```text
remote_doorlock/
├── README.md                      # 실행·장입·시험 안내
├── requirements.txt, .env.example   # Python 의존성과 설정 예시
├── AGENTS.md, CLAUDE.md             # 공동 개발 지침
├── DIRECTION_NOTE.md, CHANGELOG.md  # 작업 인계·리뷰 및 변경 기록
├── server/                        # Raspberry Pi 실행 코드
│   ├── app.py, bridge.py, proto.py  # API·WebSocket·Uno 시리얼
│   ├── camera.py, rfid_test.py      # 영상·OpenCV 및 RC522 처리
│   ├── auth.py, store.py, notifier.py
│   └── static/                    # 로그인 및 디지털 트윈 HTML·JS·CSS
├── models/                        # YuNet 모델과 라이선스
├── firmware/
│   ├── rdl_door/                  # Uno 운영 펌웨어·상태 전이·프로토콜
│   ├── diagnostics/               # 현장 키패드 배선 진단
│   ├── sim/, test/                 # 장비 없는 제어 검증과 펌웨어 시험
│   └── Makefile
├── tests/                         # Python·SIL·배선/프로토콜 회귀 시험
├── deploy/                        # Pi systemd 서비스와 udev 규칙
├── .github/workflows/              # Uno 빌드 및 HEX 산출
├── tools/                         # 배선도와 보고서 생성 도구
└── docs/
    ├── web/README.md               # 웹 소스와 서버 메시지 대응표
    ├── week2/README.md             # 시험 결과와 Colab 링크
    ├── FILE_TREE.md                # 제출 파일 분류와 보관 기준
    ├── collaboration/README.md         # 담당 범위, 작업 인계 및 리뷰 절차
    ├── week2/HANDOFF.md  # 화면 작업 지시 및 실물 시험 순서
    ├── RDL_시스템ICD.md, RDL_코드설계서.md
    ├── RDL_개발이력_및_보고서.md, 설계변경이력.md
    ├── RDL_주간개발보고서_양식.docx, progress.json
    └── img/                       # 배선도 원본과 미리보기
```

| 분류 | 검토 대상 | 관리 기준 |
|---|---|---|
| 제출·재현에 필요 | `server/`, `firmware/rdl_door/`, 설정 예시·의존성·배포 파일, `README.md`, ICD·설계·이력 문서 | 저장소에 유지합니다. 새 환경에서 실행과 장입을 재현할 때 사용합니다. |
| 검증·개발에 필요 | `tests/`, `firmware/diagnostics/`, `firmware/sim/`, `firmware/test/`, `.github/workflows/`, 공동 작업 및 변경 이력 | 런타임과 분리된 위치에 보관합니다. 평가자가 소스와 시험 근거를 함께 확인할 수 있습니다. |
| 문서 생성용 | `tools/`, `docs/progress.json`, 주간보고서 양식, `docs/img/`의 SVG·PNG | 주차별 실적은 `weeks.<주차>.wbs_actual`에 기록합니다. 제출용 보고서는 Colab 사본에서 관리합니다. |
| Git 추적 제외 | `.env`, `data/`의 SQLite 파일, 가상환경·캐시, `firmware/build/`, 재생성 가능한 보고서 출력 | 기존 `.gitignore`를 적용합니다. 펌웨어 HEX는 GitHub Actions 산출물로 제공하며, 사용자 설정·로그·인증 정보는 장비 또는 승인된 별도 위치에서 관리합니다. |
| 보고서 편집용 로컬 자료 | 첨부 PDF 원본, 추출 임시 이미지, 중복 미리보기 | 보존이 필요한 원본은 작업 공간에서 관리합니다. 최종 보고서에서 사용한 이미지만 Colab에 포함합니다. |

새 펌웨어·서버 파일은 각 실행 디렉터리에, 시험은 해당 시험 디렉터리에, 승인된 변경의 근거는 `docs/`에 배치합니다. 런타임 모듈의 위치 변경은 해당 빌드 및 배포 진입점과 함께 검토합니다.
