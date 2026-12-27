# CardMaker

**PDF · 스캔본 단어장 → Anki 학습 카드 자동 생성 데스크톱 앱**  
**PDF / 扫描件单词书 → Anki 学习卡片自动生成桌面应用**

[한국어](#한국어) · [中文](#中文)

---

<a id="한국어"></a>
## 한국어

### 소개
**CardMaker**는 PDF(텍스트 PDF·스캔본 단어장·읽기 자료)에서 단어를 추출하고, **사전 대조 검증**을 거친 뒤 **Anki 학습 카드**로 만들어 주는 Python + PySide6 데스크톱 프로그램입니다.  
(한국교통대학교 소프트웨어전공 졸업작품 · 유지원 / LIU ZHIYUAN)

> **심사 후 직접 수정 기록 (`ai-baseline` 이후)**  
> 11월 12일 면담 이후 `liu/after-review` 브랜치에서 Windows 호환(`os.getuid`, 권한 테스트, 시스템 음성), 오프라인 사전 3종(한국어 위키낱말사전·ECDICT·PanLex) 클라이언트, 뜻 비교·오탐 방지·손글씨 버그 수정을 직접 작성하고 검증했습니다. AI가 작성한 테스트·스크립트·설정 커밋에는 모두 `(AI)` 또는 `(AI 협업)`을 표시했습니다.

### 화면 미리보기

| 1단계 · 용도 선택 | 2단계 · 자료 및 옵션 선택 |
| :---: | :---: |
| ![용도 선택](docs/screenshots/01_purpose.png) | ![자료 선택](docs/screenshots/02_source.png) |

| 4단계 · 사전 확인 및 Anki 가져오기 | Anki 카드 미리보기 (발음 포함) |
| :---: | :---: |
| ![확인 및 가져오기](docs/screenshots/04_review.png) | ![Anki 카드](docs/screenshots/08_anki.png) |

### 주요 기능

**0.3.1에서 달라진 점**

- 사전에 등재된 뜻 중 하나와 일치하면 원문의 문맥과 관계없이 유지합니다. 뜻이 없거나 교재의 풀이 언어가 다르면 사전 번역을 사용합니다. 한중 번역의 경우 동형어 37개는 국립국어원의 [한국어 학습용 어휘 목록](https://www.korean.go.kr/front/etcData/etcDataView.do?etc_seq=70&mn_id=216&pageIndex=1)에 있는 빈도 순위를 참고합니다.
- 사전과 일치하지 않는 뜻, 의심스러운 글자, AI가 생성한 예문과 번역은 직접 확인해야 합니다. 전체 선택으로도 자동 선택되지 않습니다. 사전 대조를 끄면 모든 단어 카드를 직접 확인해야 합니다. 예문 추가와 원문 번역은 기본적으로 꺼져 있습니다.
- 설정에서 Google Gemini 공식 주소와 사전 대조를 선택하면 [Gemini Decision 2](https://aistudio.google.com/docs/decisions-api)를 켤 수 있습니다. 기본값은 꺼짐입니다. 뜻 보충 시 후보가 여럿이면 단어와 사전 후보만 Google로 보내 흔히 쓰이는 뜻을 고릅니다. 신뢰도 90% 미만이거나 유효한 답이 없으면 직접 확인해야 합니다. [별도 요금과 데이터 사용 조건](https://aistudio.google.com/docs/pricing#gemini-decision-2)을 확인하세요.
- 새 작업은 재개해도 편집, 삭제, 선택 및 가져오기 상태를 유지합니다. 검색 상태에서는 화면에 표시된 카드만 일괄 선택합니다. 모델 제공업체 또는 주소 변경 시 키를 다시 입력하세요.

- **텍스트 추출 + OCR**: 텍스트 층이 있으면 바로 읽고, 스캔본은 로컬 OCR(Qota-OCR / RapidOCR) 또는 설정에서 멀티모달 LLM API OCR을 선택할 수 있습니다.
- **이중언어 사전 검증 (환각 억제)**: 단어 언어와 뜻 언어(한·영·중 6개 방향)에 따라 사전을 자동 선택합니다.
  - 한국어 단어 → 국립국어원 한국어기초사전(krdict API)
  - 영어 → 중국어: 로컬 **ECDICT** (`ecdict.sqlite`)
  - 영어/중국어 → 한국어: 로컬 **한국어 위키낱말사전** (`kowiktionary.sqlite`) → 없을 시 **PanLex** (`panlex_ko.sqlite`) 보조 검색
  - 중국어 → 영어: 영어판 위키낱말사전
  - 사전 확인을 통과하지 못한 카드는 자동 선택에서 제외되어 사용자가 검토하거나 AI로 다시 인식할 수 있습니다.
- **Windows / macOS 지원**: 시스템 기본 음성 발음(Windows PowerShell `System.Speech` / macOS `say`), 클라우드 TTS, 한국어·중국어·영어 3개 언어 UI를 지원합니다.
- **Anki 연동**: AnkiConnect로 바로 가져오거나 `.apkg` 파일로 내보낼 수 있습니다.

### 설치 및 실행

**요구 사항**: Python 3.11 이상 (Windows / macOS)

```bash
# 0. 저장소 받기
git clone https://github.com/liuzhiyuan011215-cmyk/CardMaker.git
cd CardMaker

# 1. 가상환경 생성 및 설치
python -m venv .venv

# macOS / Linux
.venv/bin/pip install -e ".[dev]"
.venv/bin/cardmaker-gui

# Windows (PowerShell)
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\cardmaker-gui
```

- **테스트 실행 (API Key 불필요)**:
  ```bash
  # macOS
  .venv/bin/pytest -m "not slow"   # 빠른 테스트
  .venv/bin/python -m pytest       # 전체 테스트
  # Windows
  .venv\Scripts\pytest -m "not slow"
  ```
- **로컬 사전 파일 위치**: `ecdict.sqlite`, `kowiktionary.sqlite`, `panlex_ko.sqlite`를 아래 폴더에 넣으면 자동으로 인식합니다.
  - Windows: `%LOCALAPPDATA%\CardMaker\`
  - macOS: `~/Library/Application Support/CardMaker/`
- 설정 파일(`config.yaml`, API Key 포함)은 위 데이터 폴더에 저장되며 Git 저장소에 포함되지 않습니다.
- **처음 설정**: 앱의 「설정」 창에서 LLM 제공자와 API Key를 입력하면 `config.yaml`이 자동으로 만들어집니다. Anki로 바로 보내려면 Anki에 [AnkiConnect](https://ankiweb.net/shared/info/2055492159) 애드온을 설치하고 Anki를 켜 두세요(없으면 `.apkg` 파일로 내보내기).
- **오프라인 사전 만들기** (선택, 원본 데이터를 받은 뒤 변환):
  ```bash
  # ECDICT: github.com/skywind3000/ECDICT 의 ecdict.csv
  python scripts/build_ecdict.py ecdict.csv
  # 한국어 위키낱말사전: kaikki.org 의 raw-wiktextract-data.jsonl.gz (한국어판)
  python scripts/build_kowiktionary.py raw-wiktextract-data.jsonl.gz kowiktionary.sqlite
  # PanLex: panlex.org 덤프의 kor/eng/cmn TSV
  python scripts/build_panlex_ko.py kor.tsv eng.tsv cmn.tsv panlex_ko.sqlite
  ```
  만든 파일을 위 데이터 폴더에 넣으면 됩니다.

### 사전 데이터 출처 및 라이선스
- **ECDICT**: MIT License (`skywind3000/ECDICT`)
- **한국어 위키낱말사전 (kaikki.org)**: CC BY-SA
- **PanLex**: CC BY-NC-SA 4.0 (비상업적·학술 목적 사용, https://panlex.org/license)

---

<a id="中文"></a>
## 中文

### 项目简介
**CardMaker** 是一个用 Python + PySide6 开发的桌面应用，可以把 PDF（文字版或扫描件单词书、阅读材料）自动整理成 **Anki 学习卡片**，并在导入前通过**词典核对**拦下幻觉和 OCR 错字。  
（本科毕业设计 · 软件专业 刘志远 / LIU ZHIYUAN）

> **面谈后修改记录（`ai-baseline` 之后）**  
> 11 月 12 日面谈后，在 `liu/after-review` 分支完成了 Windows 适配（`os.getuid`、权限测试、Windows 系统发音）、三本本地离线词典客户端（韩语维基词典、ECDICT、PanLex）、以及实测发现的释义比对与手写材料 bug 修复。AI 协助编写的测试、建库脚本和配置改动均在提交说明中标明了 `(AI)` 或 `(AI 협업)`。

### 核心功能

**0.3.1 自用版**

- 多义词只要释义与词典任一义项相符就保留。原句用来核对单词是否出现，不决定你要背哪个意思。释义为空或教材释义语言与目标不同，默认从词典补充。韩译中内置 37 个同形词的义项排序，依据韩国国立国语院 [2003 年学习词表](https://www.korean.go.kr/front/etcData/etcDataView.do?etc_seq=70&mn_id=216&pageIndex=1) 中的 2002 年调查排名。其余按词典原顺序选取。
- 无法确认的释义、可疑拼写、修改过的卡片、AI 补写的例句或翻译需要逐张核对。全选会跳过待确认项。关闭词典核对后所有单词卡都需要手动确认。默认关闭另造例句和原句翻译。旧任务缺少核对依据时需要重新确认。
- [Gemini Decision 2](https://aistudio.google.com/docs/decisions-api) 默认关闭。开启需使用 Google Gemini 官方接口并开启词典核对。仅在补充释义且有多个候选时发送单词与候选义项，不发送原句。低于 90%、没有匹配项或请求失败均交由用户确认。该阈值不能保证实际正确率。Decision 用量单列，请查看 [价格与数据使用说明](https://aistudio.google.com/docs/pricing#gemini-decision-2)。
- Apple 芯片独立版解压后可单独移动。首次使用本地 OCR 需要联网下载模型，随后复用缓存。要从源码打包，可在已安装本项目和 PyInstaller 的环境中运行 `python -m PyInstaller scripts/CardMaker.spec`。
- 新任务续传会保留已经保存的修改、勾选、删除和导入状态。旧任务没有原始标识时按原单词匹配，无法还原以前已被覆盖的修改。API OCR 用量随成功创建的任务保存。
- 更换平台或接口地址后须重填密钥。未配置独立百炼语音 Key 时，只有官方百炼预设能共用模型 Key，其他平台改用系统发音。
- 本机开发启动器与本目录的 `.venv`、`src` 配套使用，移动时请保留整个目录。运行会沿用原 CardMaker 的配置、词典和历史数据库。首次使用时会自动补充用量字段。测试环境通过 `CARDMAKER_HOME` 独立存放。

- **文字提取与 OCR**：PDF 有文字层时直接读取；扫描件支持本地 OCR（Qota-OCR / RapidOCR），也可在设置中切换大模型 API OCR。
- **按语言方向分流的词典核对**：支持中、韩、英三语互学共 6 个方向——韩语词查韩国语基础词典（krdict），英→中查本地 **ECDICT**，英/中→韩先查本地**韩语版维基词典**、查不到再查 **PanLex** 兜底，中→英查英语版维基词典。未通过词典核对的卡片自动取消勾选。
- **跨平台支持（Windows & macOS）**：支持 Windows PowerShell 系统语音与 macOS `say` 发音、云端 TTS，提供韩语 / 中文 / 英语三语界面。
- **一键导入 Anki**：支持通过 AnkiConnect 直接导入（自动配发音与缓存）或导出 `.apkg` 文件。

### 安装与运行

**环境要求**：Python 3.11+（Windows / macOS）

```bash
git clone https://github.com/liuzhiyuan011215-cmyk/CardMaker.git
cd CardMaker
python -m venv .venv

# macOS / Linux
.venv/bin/pip install -e ".[dev]"
.venv/bin/cardmaker-gui

# Windows (PowerShell)
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\cardmaker-gui
```

- **运行测试（无需 API Key）**：
  ```bash
  # macOS
  .venv/bin/pytest -m "not slow"   # 快速测试
  .venv/bin/python -m pytest       # 全部测试
  # Windows
  .venv\Scripts\pytest -m "not slow"
  ```
- **本地词典文件目录**：将 `ecdict.sqlite`、`kowiktionary.sqlite`、`panlex_ko.sqlite` 放入以下路径即可自动生效：
  - Windows：`%LOCALAPPDATA%\CardMaker\`
  - macOS：`~/Library/Application Support/CardMaker/`
- 配置文件（`config.yaml`，含 API Key）保存在上述用户数据目录中，不会进入 Git 仓库。
- **首次设置**：在应用的「设置」窗口里填写大模型提供方和 API Key，会自动生成 `config.yaml`。要直接导入 Anki，请在 Anki 安装 [AnkiConnect](https://ankiweb.net/shared/info/2055492159) 插件并保持 Anki 打开（否则可导出 `.apkg`）。
- **离线词典生成**（可选）：下载原始数据后运行 `scripts/build_ecdict.py`、`scripts/build_kowiktionary.py`、`scripts/build_panlex_ko.py`（用法同上），把生成的文件放进上述数据目录即可。
- 也支持命令行（`cardmaker generate / extract / tasks / resume`）及标准库实现的 MCP 服务（`python -m cardmaker.mcp_server`）。
