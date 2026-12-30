# GCP 홈페이지 API 배포

`api.prod.cotato.kr`은 GCP 서버의 컨테이너로 운영합니다. 자동 배포는 `main`에 머지한 이미지의 실제 빌드 번호를 확인합니다. 전용 경로에 설치한 `homepage_api_deploy.py`가 수동 배포와 같은 환경값·시간대 정책과 실패 복구 절차를 사용합니다.

## 자동 배포

```text
main 머지 → 테스트 → 이미지 빌드·실행 확인 → GHCR의 production 태그 갱신
                                                  ↑ 1분마다 확인
                                      서버 타이머 → 컨테이너 교체 → 실패하면 이전 버전 복구
```

- GitHub은 서버에 접속하지 않으며 서버 접속 키나 DB 비밀번호를 쓰지 않습니다. 환경값은 지금 실행 중인 컨테이너에서 이어받습니다.
- **DB 변경은 자동으로 적용하지 않습니다.** `src/main/resources/db/manual`에 새 SQL이 있으면 `main`에 머지하기 전에 운영 DB에 먼저 적용합니다.
- **새 환경변수도 자동으로 추가되지 않습니다.** 필수 환경변수를 추가한 버전은 머지하기 전에 그 값을 넣은 컨테이너로 바꿔 두어야 합니다. 없으면 앱이 뜨지 않아 이전 버전으로 복구됩니다.
- 배포할 때마다 앱이 켜지는 동안 API가 끊깁니다. 로컬 시험에서는 약 14초였고 서버에서는 더 길 수 있습니다. 새 버전이 뜨지 않으면 이전 버전으로 돌아갈 때까지 2분 이상 끊기므로, 올리기 전에 GitHub Actions에서 `smoke-test.sh`로 먼저 띄워 봅니다.
- 실패한 이미지는 다시 시도하지 않습니다. 사전 검사에서 거부된 경우는 API를 건드리지 않고 1분 뒤 다시 시도합니다.
- 프론트 자동 배포와 같은 잠금을 써서 두 배포가 동시에 진행되지 않습니다.
- 자동 배포가 만든 이전 버전은 1개만 남깁니다. 수동으로 배포한 것은 지우지 않습니다.
- 마지막 `Verify api.prod.cotato.kr` 작업이 `/actuator/info`의 빌드 번호를 10분 동안 확인합니다. 빨간색은 실패 확정이 아니라 **배포 미확인**입니다. 이미지는 이미 게시되어 있으므로 나중에 배포될 수 있습니다. `journalctl`로 상태를 확인하고, 배포되면 안 되는 버전이면 타이머를 멈추거나 이전 버전으로 되돌립니다.
- 배포 관련 파일을 바꾼 PR에서는 `Production Deploy Check`가 이미지 빌드, 실행 확인, 단위 테스트를 미리 실행합니다. 이미지를 게시하지 않습니다.

### 처음 한 번만 하는 설정

1. 서버에 수동 배포 도구가 설치돼 있는지 확인합니다. 없으면 아래 "설치·사용"을 먼저 합니다.

```bash
command -v cotato-homepage-api-deploy
```

2. 이 저장소를 받은 폴더에서 자동 배포를 설치합니다. 자동 배포 전용 실행 파일을 먼저 설치합니다. 기존 수동 배포 명령은 그대로 유지합니다. 이미지가 게시되고 공개되기 전까지는 1분마다 받기 실패 기록만 남고 API는 그대로입니다.

```bash
sudo install -m 755 deployment/gcp/homepage_api_deploy.py /usr/local/libexec/cotato-homepage-api-image-deploy.py
sudo install -m 755 deployment/gcp/auto_deploy.py /usr/local/libexec/cotato-homepage-api-auto-deploy.py
sudo install -m 644 deployment/gcp/systemd/cotato-homepage-api-auto-deploy.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cotato-homepage-api-auto-deploy.timer
```

3. `main`에 머지해 이미지가 처음 올라간 뒤, GitHub 조직의 Packages → `cotato-homepage-backend` → Package settings에서 공개(Public)로 바꿉니다. 저장소가 이미 공개이고 이미지에 비밀값은 없습니다.

이 폴더의 스크립트를 고쳐도 서버에는 자동으로 반영되지 않습니다. 고친 뒤 2번을 다시 실행합니다.

자동 배포의 `--automatic` 모드에서는 이전 호스트의 읽기 전용 `/app.jar` 파일 연결만 새 후보에서 제외합니다.
원본 파일과 이전 컨테이너는 보존합니다. 앱 경로에 예상과 다른 마운트가 있으면 교체 전에 중단합니다.
기동 후 상태와 `/actuator/info`의 빌드 번호까지 확인합니다. 불일치 시 기존 컨테이너를 복구합니다.
서버에서 `--rollback`을 실행할 때 대상 백업이 기존 JAR을 사용했다면 그 파일 연결도 복원합니다.

### 첫 자동 배포 전후 확인

`main`에 처음 머지하기 전에 지금 버전을 기록해 둡니다. 배포 후 같은 명령으로 이미지와 시작 시각이 바뀌었는지 비교합니다.

```bash
sudo docker inspect -f '{{.Name}} {{.Image}} {{.State.StartedAt}}' $(sudo docker ps -q --filter publish=13702)
```

### 배포 후 문제를 발견했을 때

앱이 뜨지 않으면 자동으로 복구되지만, 정상으로 뜬 뒤 발견한 기능 오류는 직접 되돌려야 합니다. 서버에서 다음 명령을 실행합니다.

```bash
sudo python3 /usr/local/libexec/cotato-homepage-api-auto-deploy.py --rollback
```

- 서버에 백업으로 남은 직전 API 이미지로 교체합니다. 첫 자동 배포 전에 수동으로 배포한 버전도 포함됩니다.
- 문제 버전을 기록해 두므로 타이머를 끄지 않아도 다시 배포되지 않습니다. 고친 버전을 `main`에 머지하면 자동 배포가 이어집니다.
- 되돌리는 동안에도 API가 잠깐 끊깁니다. **DB와 저장된 데이터는 되돌아가지 않습니다.**
- 그 전에는 중지된 `-backup-` 컨테이너와 이미지를 지우지 않습니다. 지우면 돌아갈 버전이 없습니다.

### 운영

| 할 일 | 방법 |
|---|---|
| 배포 기록 보기 | `journalctl -u cotato-homepage-api-auto-deploy --since today` |
| 직전 버전으로 바로 복귀 | 아래 "배포 후 문제를 발견했을 때"를 따릅니다. 첫 자동 배포에서도 쓸 수 있습니다. |
| 특정 버전으로 복귀 | GitHub Actions의 `Deploy to Production`을 직접 실행하고 되돌릴 커밋 40자리를 입력합니다. 자동 배포로 만든 이미지가 있는 커밋만 가능합니다. DB 변경은 되돌아가지 않습니다. |
| 자동 배포 멈추기 | `sudo systemctl disable --now cotato-homepage-api-auto-deploy.timer` |
| 수동으로 배포하기 | 타이머를 먼저 멈춥니다. 켜 두면 1분 안에 `production` 버전으로 다시 바뀝니다. |
| 실패한 버전 재시도 | 원인을 고친 뒤 `/var/lib/cotato/homepage-api-auto-deploy/failed-image`를 삭제합니다. |

# 수동 배포 도구

출석 시간 비교에 사용하는 백엔드의 기본 시간대를 `Asia/Seoul`로 유지하면서 API를 교체하는 도구입니다.

## 설정과 경계

- 루트 `Dockerfile`은 컨테이너 `TZ`와 Java 기동 인자에 한국 시간대를 명시합니다.
- `homepage_api_deploy.py`는 새 이미지 기본 환경 아래에 기존 운영 환경을 병합하고, `TZ`와 `JAVA_TOOL_OPTIONS`의 시간대 설정을 적용합니다. 기존 JVM 옵션·인증·DB 연결 값은 유지하며 별도 파일이나 로그로 내보내지 않습니다.
- `JDK_JAVA_OPTIONS`, `JAVA_OPTS`, `_JAVA_OPTIONS`, Java 기동 인자에 다른 시간대가 명시돼 있으면 기존 API를 중지하기 전에 거부합니다. 이미지 기본 환경과 기존 실행 환경 모두 검사하며, 시간대와 관계없는 기존 JVM 옵션은 유지합니다.
- Linux AMD64, Python 3.9 이상, 로컬 Docker 소켓과 API 호스트 포트 `13702`를 사용합니다. 기존 JAR 실행 구조·자원·보안·네트워크 설정을 계승하므로 새 이미지도 기존 JAR 경로와 호환되어야 합니다.
- 이 명령을 사용하는 배포에서 검사합니다. 다른 수동 `docker run`이나 기존 Compose 배포에 정책을 자동 주입하는 기능은 아닙니다.

## 설치·사용

스크립트를 관리자가 소유하는 `/usr/local/libexec/cotato-homepage-api-deploy.py`에 설치하고 `/usr/local/sbin/cotato-homepage-api-deploy`로 연결합니다. 새 이미지는 사전에 적재한 불변 `sha256` ID로 지정합니다.

```bash
sudo cotato-homepage-api-deploy --image sha256:<64자리_ID> --release <릴리즈명> --check
sudo cotato-homepage-api-deploy --image sha256:<64자리_ID> --release <릴리즈명> --verify-candidate
sudo cotato-homepage-api-deploy --image sha256:<64자리_ID> --release <릴리즈명> --apply
```

| 모드 | 동작 |
|---|---|
| 생략·`--check` | 기존 API와 이미지·준비할 시간대 설정만 읽습니다. 컨테이너를 만들지 않습니다. |
| `--verify-candidate` | 시작하지 않는 후보를 만들어 실제 Docker 설정을 검사하고 제거합니다. 앱·DB에 접속하는 후보 JVM은 실행하지 않습니다. |
| `--apply` | 명시적으로 API를 교체합니다. 상태 확인 실패·응답 유실 시 실제 상태를 조회해 이전 API를 복구하고, 복구 확인 실패 시 두 컨테이너를 보존합니다. |

후보 생성 응답이 유실돼 ID를 받지 못한 경우에도 고유 이름으로 실제 상태를 조회합니다. 이번 시도의 임의 라벨·이미지 ID가 모두 일치하고 중지된 후보만 정리합니다. 다른 시도의 후보, 실행 중인 후보, 이미지가 달라진 후보 또는 Docker 조회 실패는 자동 삭제하지 않고 관리자 확인 필요 상태로 보고합니다.

운영에 도구만 설치하는 작업과 실제 앱 배포는 별도입니다. `--apply`는 기존 앱의 정상적인 시작 동작을 실행하므로, 새 버전의 DB 마이그레이션·기동 작업 검토를 대신하지 않습니다. 이 도구 자체는 SQL·마이그레이션 명령을 실행하지 않습니다.

## 검증

```bash
python3 -m unittest discover -s deployment/gcp/tests -p 'test_*.py' -v
```

단위 검사는 합성 환경값과 Docker 응답을 사용합니다. 실제 JVM 시간대는 운영 DB와 연결하지 않는 별도 Java 17 컨테이너로 검증합니다. 운영에서는 현재 컨테이너를 유지한 채 읽기 검사만 수행할 수 있습니다. 실행 결과 로그는 저장소 밖에 보관하고 커밋하지 않습니다.
