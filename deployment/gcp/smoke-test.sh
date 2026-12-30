#!/usr/bin/env bash
# 이미지를 일회용 MySQL·Redis와 함께 prod 프로필로 띄워, 기동 상태와 빌드 번호를 확인한다. 아래 값은 모두 시험용이다.
# 사용법: deployment/gcp/smoke-test.sh <이미지> <40자리 커밋>
set -euo pipefail

image=$1
revision=$2
name=homepage-api-smoke-$$
trap 'docker rm -fv "$name" "$name-mysql" "$name-redis" >/dev/null 2>&1 || true; docker network rm "$name" >/dev/null 2>&1 || true' EXIT

test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = "$revision"
build_id=$(docker image inspect -f '{{index .Config.Labels "cotato.homepage.build-id"}}' "$image")
test -n "$build_id"

# 자동 배포는 기존 컨테이너의 시작 명령을 유지하므로 기본 실행 경로 외에 운영 경로도 검증한다.
docker run --rm --network none --read-only --entrypoint sh "$image" -ec '
  test -x /__cacert_entrypoint.sh
  command -v java >/dev/null
  test -r /app.jar
  test /app.jar -ef /app/app.jar
'

docker network create "$name" >/dev/null
docker run -d --name "$name-redis" --network "$name" redis:7-alpine >/dev/null
docker run -d --name "$name-mysql" --network "$name" \
  -e MYSQL_DATABASE=smoke -e MYSQL_USER=smoke -e MYSQL_PASSWORD=smoke -e MYSQL_RANDOM_ROOT_PASSWORD=yes mysql:8.4 >/dev/null
for _ in $(seq 60); do
  # 초기화용 임시 서버는 TCP를 열지 않으므로 TCP로 접속해야 준비가 끝난 것이다.
  docker exec "$name-mysql" mysql -h127.0.0.1 -usmoke -psmoke -e 'select 1' smoke >/dev/null 2>&1 && break
  sleep 1
done

db="jdbc:mysql://$name-mysql:3306/smoke?allowPublicKeyRetrieval=true&useSSL=false"
docker run -d --name "$name" --network "$name" -p 127.0.0.1::8080 \
  -e SPRING_PROFILES_ACTIVE=prod -e DDL_AUTO=create -e COTATO_SCHEDULING_ENABLED=false \
  -e DB_URL="$db" -e DB_USERNAME=smoke -e DB_PASSWORD=smoke \
  -e RECRUIT_DB_URL="$db" -e RECRUIT_DB_USERNAME=smoke -e RECRUIT_DB_PASSWORD=smoke \
  -e REDIS_HOST="$name-redis" -e MAIL_USERNAME=smoke -e MAIL_PASSWORD=smoke \
  -e JWT_SECRET=smoke-test-only-smoke-test-only-smoke-test-only \
  -e AES_SECRET_KEY=smoke-test-only -e AES_SECRET_SALT=0123456789abcdef \
  -e GCS_PUBLIC_BUCKET=smoke "$image" >/dev/null
base=http://$(docker port "$name" 8080/tcp | head -1)

# 운영 배포 도구는 빈 WorkingDir과 명시적인 루트 경로도 구분한다. Docker가 병합한 실제 설정을 검사한다.
working_dir=$(docker inspect -f '{{if .Config.WorkingDir}}{{.Config.WorkingDir}}{{end}}' "$name")
if [[ -n "$working_dir" ]]; then
  echo '기존 운영 컨테이너의 빈 작업 디렉터리를 유지할 수 없다.' >&2
  exit 1
fi

if ! curl -fsS --retry 90 --retry-delay 1 --retry-all-errors --max-time 10 -o /dev/null "$base/actuator/health" 2>/dev/null; then
  echo '앱이 정상 상태가 되지 않는다.' >&2
  docker logs --tail 80 "$name" >&2
  exit 1
fi
info=$(curl -fsS --max-time 10 "$base/actuator/info")
# VM이 확인할 필드와 같은 위치에 실제 빌드 번호가 있어야 게시한다.
python3 -c 'import json, sys
if json.load(sys.stdin).get("build", {}).get("id") != sys.argv[1]:
    sys.exit("실행 중인 앱의 빌드 번호가 다르다.")' "$build_id" <<<"$info"
echo "확인 완료: $build_id"
